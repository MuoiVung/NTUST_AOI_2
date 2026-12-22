"""AI PC flow: stop / start / scan, repeat inspections, errors, abort, closing."""

from __future__ import annotations

import json
import shutil
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from aoi import window_guard
from aoi.api import register_api
from aoi.core.workflow import StartRequest, State
from aoi.integrations.ai_pc import AiPcError, HttpAiPc
from aoi.sim.ai_sim import SimAiPc

SN = "250052892"            # simulated shopfloor: P/N PO-AUTO-GEN, 84 x 60 mm -> 3 x 2
BOARD = f"PO-AUTO-GEN_{SN}"


@pytest.fixture
def scan_rig(rig):
    rig.cfg.ai.barcode_mode = "scan"
    return rig


def inspect(rig, sn=SN, **kw):
    before = len(rig.store.list_runs())
    rig.workflow.request_start(StartRequest(sn, **kw))
    rig.wait_for(lambda: len(rig.store.list_runs()) > before and rig.store.list_runs(1)[0].status in ("DONE", "ERROR"))
    rig.wait_for(lambda: not rig.workflow.snapshot().running)
    return rig.store.list_runs(1)[0]


def test_new_part_stops_and_starts_same_part_only_scans(scan_rig):
    rig = scan_rig
    assert inspect(rig).result == "OK"
    assert rig.ai.calls == [("stop",), ("start", "PO-AUTO-GEN", 3, 2, "scan"), ("scan", SN)]
    rig.ai.calls.clear()
    inspect(rig, "250052893")
    assert rig.ai.calls == [("scan", "250052893")]
    rig.ai.calls.clear()
    inspect(rig, "000777", manual_length_mm=50, manual_width_mm=30, manual_pn="OTHER")
    assert rig.ai.calls == [("stop",), ("start", "OTHER", 2, 1, "scan"), ("scan", "000777")]  # leading zeros kept


def test_mode_change_restarts_and_test_mode_does_not_scan(scan_rig):
    rig = scan_rig
    inspect(rig)
    rig.ai.calls.clear()
    rig.cfg.ai.barcode_mode = "test"
    assert inspect(rig, "250052893").status == "DONE"
    assert rig.ai.calls == [("stop",), ("start", "PO-AUTO-GEN", 3, 2, "test")]


def test_plc_starts_only_after_the_ai_pc_confirms_the_serial(scan_rig):
    rig = scan_rig
    real, confirmed = rig.ai.status, threading.Event()
    rig.ai.status = lambda: real() | ({} if confirmed.is_set() else {"serial": None})
    sent = []
    send = rig.workflow.plc.send_job
    rig.workflow.plc.send_job = lambda *a: (sent.append(confirmed.is_set()), send(*a))
    rig.workflow.request_start(StartRequest(SN))
    rig.wait_for(lambda: ("scan", SN) in rig.ai.calls)
    rig.wait_state(State.AI_PREPARE)
    threading.Event().wait(1.0)
    assert sent == [] and rig.workflow.snapshot().state == State.AI_PREPARE
    confirmed.set()
    rig.wait_for(lambda: rig.store.list_runs(1)[0].status == "DONE")
    assert sent == [True]


def test_same_board_again_gets_its_own_photo_and_result_folders(scan_rig):
    rig = scan_rig
    first = inspect(rig)
    photos = sorted(rig.images.images_dir.glob("*/*.png"))
    old = {p: p.stat().st_mtime_ns for p in photos}
    rig.ai.ng_rate = 1.0
    second = inspect(rig)

    assert (first.run_code, second.run_code) == (BOARD, BOARD + "_2")
    assert (first.result, first.inspection_id, first.result_dir) == ("OK", SN, f"PO-AUTO-GEN/{SN}")
    assert (second.result, second.inspection_id, second.result_dir) == ("NG", f"{SN}_2", f"PO-AUTO-GEN/{SN}_2")
    assert {p.parent.name for p in photos} == {f"{BOARD}_T", f"{BOARD}_B"} and len(photos) == 12
    assert {p: p.stat().st_mtime_ns for p in photos} == old          # first photos untouched
    for side in "TB":
        assert len(list((rig.images.images_dir / f"{BOARD}_{side}_2").glob(f"{SN}_r*c*.png"))) == 6
    assert not list(rig.images.images_dir.glob("~*"))                # no temporary files left
    assert inspect(rig).status == "DONE" and (rig.images.images_dir / f"{BOARD}_B_3").is_dir()

    app = FastAPI()
    register_api(app, rig.cfg, rig.store, rig.images, rig.workflow)
    client = TestClient(app)
    for run in (first, second):                                      # every inspection keeps its own pictures
        d = client.get(f"/api/runs/{run.id}").json()
        assert sorted(i["side"] for i in d["images"]) == ["B"] * 6 + ["T"] * 6   # not the round number
        assert len(d["images"]) == 12 and set(d["result_files"]) == {
            "T_original", "T_binary_overlay", "B_original", "B_binary_overlay", "json"}
        assert client.get(d["result_files"]["T_original"]).content[:2] == b"\xff\xd8"
        assert client.get(f"/api/images/{rig.store.list_images(run.id)[0].id}/file").status_code == 200


def test_repeat_in_mode_test_counts_the_rounds_itself(rig):
    assert [inspect(rig).inspection_id for _ in range(3)] == [SN, f"{SN}_2", f"{SN}_3"]
    assert not [c for c in rig.ai.calls if c[0] == "scan"]


@pytest.mark.parametrize("mode", ["scan", "test"])
def test_photos_of_a_stopped_inspection_are_deleted_before_the_board_runs_again(rig, mode):
    """The AI PC counts published results only: it gives the same round again and must not see the old photos."""
    rig.cfg.ai.barcode_mode = mode
    assert inspect(rig).status == "DONE"
    kept = {p: p.stat().st_mtime_ns for p in rig.images.images_dir.glob("*/*.png")}
    rig.ai.delay_sec = 30
    rig.workflow.request_start(StartRequest(SN))
    rig.wait_state(State.WAIT_AI)
    rig.workflow.request_abort()
    rig.wait_state(State.IDLE)
    assert not rig.images.round_photos(BOARD, 2)                     # Stop deletes them at once
    extra = rig.images.images_dir / f"{BOARD}_T_2" / f"{SN}_r9c9.png"
    extra.parent.mkdir(exist_ok=True)
    extra.write_bytes(b"x")                                          # left by a power failure
    rig.ai.delay_sec = 0.05
    prepare, left = rig.workflow._prepare_round, []

    def spy(p_no, sn, folder):
        ok = prepare(p_no, sn, folder)
        left.extend(rig.images.round_photos(folder, 2))
        return ok
    rig.workflow._prepare_round = spy
    run = inspect(rig)
    assert (run.status, run.inspection_id) == ("DONE", f"{SN}_2") and left == [] and not extra.exists()
    assert {p: p.stat().st_mtime_ns for p in kept} == kept           # round 1 has a result: untouched


def test_photos_of_unknown_origin_are_never_deleted(scan_rig):
    rig = scan_rig
    photo = rig.images.images_dir / f"{BOARD}_T" / f"{SN}_r1c1.png"
    photo.parent.mkdir()
    photo.write_bytes(b"training photo")
    run = inspect(rig)
    assert run.status == "ERROR" and "already has photos" in run.error
    assert photo.read_bytes() == b"training photo" and rig.ai.calls == [("stop",)]


def test_ai_pc_may_give_a_higher_round(scan_rig):
    rig = scan_rig
    scan = rig.ai.scan

    def round_5(sn):
        scan(sn)
        rig.ai.serial = f"{sn}_5"
        return {"accepted_inspection_id": rig.ai.serial}
    rig.ai.scan = round_5
    run = inspect(rig)
    assert (run.status, run.inspection_id) == ("DONE", f"{SN}_5")
    assert (rig.images.images_dir / f"{BOARD}_B_5" / f"{SN}_r1c1.png").is_file()


def test_ai_pc_without_inspection_id_is_refused(scan_rig):
    rig = scan_rig
    scan = rig.ai.scan
    rig.ai.scan = lambda sn: (scan(sn), {})[1]                       # windows_ipc v2
    run = inspect(rig)
    assert run.status == "ERROR" and "v3" in run.error and rig.store.count_images(run.id) == 0


def test_training_ai_pc_is_not_disturbed(scan_rig):
    rig = scan_rig
    real = rig.ai.status
    rig.ai.status = lambda: real() | {"state": "training"}
    run = inspect(rig)
    assert run.status == "ERROR" and "training" in run.error and ("start",) not in [c[:1] for c in rig.ai.calls]


def test_round_names_like_the_ai_teams_board_names(rig):
    im = rig.images
    assert [im.split_inspection(s) for s in ("007", "007_2", "007_12", "007_1", "unknown_2")] == [
        ("007", 1), ("007", 2), ("007", 12), ("007_1", 1), ("unknown_2", 1)]
    assert [im.photo_folder("PCB_A_007", s, n) for s, n in (("T", 1), ("B", 2))] == ["PCB_A_007_T", "PCB_A_007_B_2"]
    for name in ("007", "007_2", "0071_7"):
        (im.results_dir / "PCB_A" / name).mkdir(parents=True)
        (im.results_dir / "PCB_A" / name / "result.json").write_text("{}")
    (im.results_dir / "PCB_A" / "007_3").mkdir()                     # no result.json: not published
    assert im.next_round("PCB_A", "007") == 3 and im.next_round("PCB_A", "008") == 1


def test_no_result_is_an_error(scan_rig):
    rig = scan_rig
    rig.cfg.ai.result_timeout_sec = 1
    rig.ai._write_result = lambda *a: None
    run = inspect(rig)
    assert run.status == "ERROR" and run.result is None and "No result from" in run.error


def test_unknown_part_shows_the_error_code(scan_rig):
    run = inspect(scan_rig, "123", manual_length_mm=50, manual_width_mm=30, manual_pn="UNKNOWN-PN")
    assert run.status == "ERROR" and "404" in run.error and "P/N" in run.error
    assert scan_rig.workflow.snapshot().state == State.ERROR
    assert scan_rig.store.count_images(run.id) == 0                  # machine never started


def test_incomplete_result_is_an_error(scan_rig):
    rig = scan_rig
    read = rig.images.read_result

    def broken(name):
        data = read(name)
        if data:
            data["patches"].pop("r1c1_T")
        return data
    rig.images.read_result = broken
    run = inspect(rig)
    assert run.status == "ERROR" and run.result is None and "incomplete" in run.error


def test_running_until_the_result_and_abort_stops_the_ai_pc(scan_rig):
    rig = scan_rig
    rig.ai.delay_sec = 30
    rig.workflow.request_start(StartRequest(SN))
    rig.wait_state(State.WAIT_AI)
    snap = rig.workflow.snapshot()
    assert snap.running and rig.store.list_runs(1)[0].status == "AI_PENDING"
    assert rig.workflow.set_devices(frozenset({"ai"}), {"ai": SimAiPc(rig.images)}) is False      # locked like the settings
    rig.ai.calls.clear()
    rig.workflow.request_abort()
    rig.wait_state(State.IDLE)
    assert rig.store.list_runs(1)[0].status == "ABORTED"
    assert rig.ai.calls == [("stop",)] and rig.ai.status()["state"] == "idle"
    rig.ai.delay_sec = 0.05
    assert inspect(rig).status == "DONE"                             # next board works again


def test_stop_or_closing_deletes_only_the_photos_of_this_board(scan_rig):
    rig, im = scan_rig, scan_rig.images
    assert inspect(rig).status == "DONE"
    kept = sorted(im.images_dir.glob("*/*.png"))
    rig.ai.delay_sec = 30
    for stop in (rig.workflow.request_abort, rig.workflow.shutdown):
        rig.workflow.request_start(StartRequest(SN))
        rig.wait_state(State.WAIT_AI)
        run = rig.store.list_runs(1)[0]
        thumbs = [im.abs_thumb(i.thumb_rel_path) for i in rig.store.list_images(run.id)]
        assert len(im.round_photos(BOARD, 2)) == 12 and all(t.is_file() for t in thumbs)
        stop()
        rig.wait_for(lambda: rig.workflow.snapshot().run_id is None)
        assert rig.store.get_run(run.id).status == "ABORTED" and rig.store.list_images(run.id) == []
        assert sorted(im.images_dir.glob("*/*")) == kept and not any(t.exists() for t in thumbs)


def test_photos_are_kept_after_an_error_or_if_a_result_exists(scan_rig):
    rig, im = scan_rig, scan_rig.images
    cam = rig.workflow.cameras[0]
    real, shots = cam.capture, []

    def fail_second(path):
        shots.append(path)
        if len(shots) == 2:
            raise RuntimeError("no picture")
        return real(path)
    cam.capture = fail_second
    assert inspect(rig).status == "ERROR"
    assert len(im.round_photos(BOARD, 1)) >= 2                       # to find the cause
    cam.capture = real
    rig.workflow.request_reset()
    rig.wait_state(State.IDLE)
    rig.ai.delay_sec = 30
    rig.workflow.request_start(StartRequest(SN))
    rig.wait_state(State.WAIT_AI)
    result = im.abs_result(im.result_dir("PO-AUTO-GEN", SN))         # published in the moment of the Stop
    result.mkdir(parents=True)
    (result / "result.json").write_text("{")
    rig.workflow.request_abort()
    rig.wait_state(State.IDLE)
    assert len(im.round_photos(BOARD, 1)) == 12


def test_closing_the_app_stops_the_ai_pc(scan_rig):
    inspect(scan_rig)
    scan_rig.ai.calls.clear()
    scan_rig.workflow.shutdown()
    assert ("stop",) in scan_rig.ai.calls


def test_window_guard_asks_only_while_a_board_is_running(monkeypatch):
    asked = []
    monkeypatch.setattr(window_guard, "ask_yes_no", lambda text: asked.append(text) or False)
    monkeypatch.setattr(window_guard, "board_running", lambda port: False)
    assert window_guard.may_close(1) and not asked
    monkeypatch.setattr(window_guard, "board_running", lambda port: True)
    assert not window_guard.may_close(1) and len(asked) == 1


def test_http_client_requests_and_error_codes(monkeypatch):
    seen = []

    class Handler(BaseHTTPRequestHandler):
        def _answer(self, code, body):
            self.send_response(code)
            self.end_headers()
            self.wfile.write(json.dumps(body).encode())

        def do_GET(self):
            seen.append(("GET", self.path, self.headers["Authorization"], None))
            self._answer(200, {"state": "idle"})

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            seen.append(("POST", self.path, self.headers["Authorization"], body))
            self._answer(404 if self.path == "/v1/start" else 200, {"error": "no such part"})

        def log_message(self, *a):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    ai = HttpAiPc(f"http://127.0.0.1:{server.server_port}", "AOI_TEST_TOKEN", 3)
    monkeypatch.delenv("AOI_TEST_TOKEN", raising=False)
    with pytest.raises(AiPcError, match="AOI_TEST_TOKEN is not set"):
        ai.status()
    monkeypatch.setenv("AOI_TEST_TOKEN", "abc")
    assert ai.status() == {"state": "idle"}
    ai.scan("000123")
    ai.stop()
    with pytest.raises(AiPcError, match="404.*P/N.*no such part") as err:
        ai.start("P1", 4, 3, "scan")
    server.shutdown()
    server.server_close()
    assert err.value.code == 404 and "abc" not in str(err.value)
    assert seen == [("GET", "/v1/status", "Bearer abc", None),
                    ("POST", "/v1/scan", "Bearer abc", {"serial": "000123"}),
                    ("POST", "/v1/stop", "Bearer abc", {}),
                    ("POST", "/v1/start", "Bearer abc", {"part_number": "P1", "x": 4, "y": 3, "barcode_mode": "scan"})]
    with pytest.raises(AiPcError, match="not reachable"):
        ai.status()
