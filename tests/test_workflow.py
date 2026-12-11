from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

from aoi.api import AiPresence, register_api
from aoi.core.workflow import SETTING_FOV_X, SETTING_FOV_Y, StartRequest, State
from aoi.devices.plc import words_to_dword
from aoi.sim.ai_sim import load_kit_worker

kit = load_kit_worker()  # ai_pc_kit/ai_worker.py, the code the AI PC runs


def last_run(rig):
    return rig.store.list_runs(limit=1)[0]


def test_full_run_creates_images_and_ai_job(rig):
    rig.store.set_setting(SETTING_FOV_X, 40)
    rig.store.set_setting(SETTING_FOV_Y, 40)
    rig.workflow.request_start(StartRequest("SN24_TEST"))  # 160 x 120 mm -> 4 x 3 points
    rig.wait_for(lambda: rig.store.list_runs(limit=1) and last_run(rig).status == "AI_PENDING")
    rig.wait_state(State.IDLE)

    run = last_run(rig)
    assert run.points_total == 12
    assert run.m_no == "MO-DEMO-24"
    imgs = rig.store.list_images(run.id)
    assert len(imgs) == 24
    assert {(i.row, i.col) for i in imgs if i.side == "TOP"} == {(r, c) for r in range(3) for c in range(4)}
    for i in imgs:
        assert rig.images.abs_image(i.rel_path).exists()
        assert rig.images.abs_thumb(i.thumb_rel_path).exists()
    # agreed layout: {P/N}_{S/N}/{P/N}_{S/N}_F|B/{S/N}_r{row}c{col}.png, row/col from 1
    assert run.folder == "PO-DEMO-24_SN24_TEST"
    paths = {i.rel_path for i in imgs}
    assert "PO-DEMO-24_SN24_TEST/PO-DEMO-24_SN24_TEST_F/SN24_TEST_r1c1.png" in paths
    assert "PO-DEMO-24_SN24_TEST/PO-DEMO-24_SN24_TEST_B/SN24_TEST_r3c4.png" in paths

    # PLC received size and FOV in 0.01 mm
    regs = rig.cfg.plc.registers
    assert words_to_dword(*rig.bus.peek_words(regs.pcb_length, 2)) == 16000
    assert words_to_dword(*rig.bus.peek_words(regs.fov_x, 2)) == 4000
    # start bit dropped at the end
    assert rig.bus.peek_words(regs.start, 1) == [0]

    job = rig.store.get_ai_job_for_run(run.id)
    assert job is not None and job.status == "PENDING"


def test_numeric_sn_is_written_to_plc(rig):
    rig.workflow.request_start(StartRequest("123456789"))
    rig.wait_for(lambda: rig.store.list_runs(limit=1) and last_run(rig).status == "AI_PENDING")
    assert words_to_dword(*rig.bus.peek_words(rig.cfg.plc.registers.sn, 2)) == 123456789


def test_manual_mode_skips_shopfloor(rig):
    rig.workflow.request_start(StartRequest("NOT-IN-MES", 50, 30))
    rig.wait_for(lambda: rig.store.list_runs(limit=1) and last_run(rig).status == "AI_PENDING")
    run = last_run(rig)
    assert run.manual and run.m_no == "MANUAL" and run.folder == "MANUAL_NOT-IN-MES"
    assert run.points_total == 2  # 50/40 -> 2 cols, 30/40 -> 1 row


def test_unknown_sn_goes_to_error_and_reset_recovers(rig):
    rig.workflow.request_start(StartRequest("UNKNOWN"))
    rig.wait_state(State.ERROR)
    assert "Shopfloor" in rig.workflow.snapshot().error
    rig.workflow.request_reset()
    rig.wait_state(State.IDLE)


def test_abort_stops_run(rig):
    rig.sim_plc.move_time_sec = 0.3
    rig.workflow.request_start(StartRequest("SN24_TEST"))
    rig.wait_state(State.CAPTURING)
    rig.workflow.request_abort()
    rig.wait_state(State.IDLE)
    assert last_run(rig).status == "ABORTED"
    assert rig.bus.peek_words(rig.cfg.plc.registers.start, 1) == [0]


def test_plc_connection_lost_reconnects(rig):
    rig.bus.close()  # cable pulled
    rig.wait_for(lambda: rig.workflow.snapshot().state == State.CONNECTING)
    rig.wait_state(State.IDLE, timeout=8)  # backoff 2 s, then reconnects


def _client(rig):
    app = FastAPI()
    register_api(app, rig.cfg, rig.store, rig.images, rig.workflow, AiPresence())
    return TestClient(app)


def _captured_board(rig, sn="C26602074"):
    rig.workflow.request_start(StartRequest(sn))
    rig.wait_for(lambda: rig.store.list_runs(limit=1) and last_run(rig).status == "AI_PENDING")
    rig.wait_state(State.IDLE)
    return last_run(rig)


def test_ai_pc_round_trip_writes_5_files(rig):
    run = _captured_board(rig)
    client = _client(rig)

    job = client.get("/api/ai/jobs/next", params={"worker": "test-ai"}).json()
    assert client.get("/api/ai/jobs/next").status_code == 204  # nothing else waiting
    base = "PO-DEMO-001_C26602074"
    assert job["folder_path"].endswith(base)
    assert job["folders"]["F"].endswith(f"{base}\\{base}_F") or job["folders"]["F"].endswith(f"{base}/{base}_F")
    assert job["result_folder"].endswith(f"{base}_RESULT") and Path(job["result_folder"]).is_dir()
    assert job["result_files"] == {
        "json": f"{base}_result.json", "F_stitched": f"{base}_F_stitched.png",
        "B_stitched": f"{base}_B_stitched.png", "F_detected": f"{base}_F_detected.png",
        "B_detected": f"{base}_B_detected.png"}
    assert job["image_count"] == 12 and job["board"]["rows"] == 2 and job["board"]["cols"] == 3

    # "done" before the files exist: refused, job stays with the AI PC
    r = client.post(f"/api/ai/jobs/{job['job_id']}/done")
    assert r.status_code == 409 and len(r.json()["detail"]["missing"]) == 5
    assert rig.store.get_ai_job(job["job_id"]).status == "IN_PROGRESS"

    # what the AI PC does: run every image of F and B, write the 5 files, say done
    assert kit.run_board(job) == "OK"
    out = Path(job["result_folder"])
    assert sorted(f.name for f in out.iterdir()) == sorted(job["result_files"].values())
    r = client.post(f"/api/ai/jobs/{job['job_id']}/done")
    assert r.status_code == 200 and r.json()["result"] == "OK"
    assert client.post(f"/api/ai/jobs/{job['job_id']}/done").status_code == 409  # already done

    detail = client.get(f"/api/runs/{run.id}").json()
    assert detail["status"] == "DONE" and detail["result"] == "OK"
    assert set(detail["result_files"]) == set(job["result_files"])
    assert client.get(detail["result_files"]["F_detected"]).content[:4] == b"\x89PNG"
    dl = client.get(detail["images"][0]["download_url"])
    assert dl.status_code == 200 and dl.content[:4] == b"\x89PNG"


def test_result_json_ng_marks_the_patch(rig):
    import json
    _captured_board(rig)
    client = _client(rig)
    job = client.get("/api/ai/jobs/next").json()
    kit.run_board(job)
    json_path = Path(job["result_folder"]) / job["result_files"]["json"]

    json_path.write_text("{not json", encoding="utf-8")
    assert client.post(f"/api/ai/jobs/{job['job_id']}/done").status_code == 422
    json_path.write_text(json.dumps({"result": "MAYBE"}), encoding="utf-8")
    assert client.post(f"/api/ai/jobs/{job['job_id']}/done").status_code == 422

    json_path.write_text(json.dumps({
        "result": "NG", "model_version": "v9",
        "F": {"result": "GOOD", "defects": []},
        "B": {"result": "NG", "defects": [{"image": "C26602074_r2c3.png", "type": "scratch",
                                           "score": 0.9, "bbox": [10, 10, 50, 40]}]}}), encoding="utf-8")
    assert client.post(f"/api/ai/jobs/{job['job_id']}/done").json()["result"] == "NG"
    imgs = {(i.rel_path.split("/")[-2][-1], i.rel_path.split("/")[-1]): i
            for i in rig.store.list_images(job["run_id"])}
    assert imgs[("B", "C26602074_r2c3.png")].result == "NG"
    assert imgs[("B", "C26602074_r2c3.png")].defects[0]["bbox"] == [10, 10, 50, 40]
    assert imgs[("F", "C26602074_r2c3.png")].result == "OK"  # same file name, other side
    assert rig.store.get_ai_job(job["job_id"]).model_version == "v9"


def test_good_is_accepted_as_ok(rig):
    import json
    _captured_board(rig)
    client = _client(rig)
    job = client.get("/api/ai/jobs/next").json()
    kit.run_board(job)
    (Path(job["result_folder"]) / job["result_files"]["json"]).write_text(json.dumps({"result": "good"}))
    assert client.post(f"/api/ai/jobs/{job['job_id']}/done").json()["result"] == "OK"


def test_old_database_gets_new_columns(tmp_path):
    import sqlite3

    from aoi.db import Store
    db = tmp_path / "old.db"
    con = sqlite3.connect(db)  # images table from an older version (no thumb_rel_path column)
    con.execute("CREATE TABLE images (id INTEGER PRIMARY KEY, run_id INTEGER, side VARCHAR(10), point_index INTEGER,"
                " row INTEGER, col INTEGER, rel_path VARCHAR(512), width INTEGER,"
                " height INTEGER, captured_at DATETIME, result VARCHAR(10), defects_json TEXT)")
    con.execute("INSERT INTO images (id, run_id, side, point_index, row, col, rel_path) VALUES (1, 1, 'TOP', 0, 0, 0, 'a/b/x.png')")
    con.commit()
    con.close()
    store = Store(db)
    assert store.get_image(1).rel_path == "a/b/x.png"
    assert store.get_image(1).thumb_rel_path is None  # column added


def test_same_board_again_gets_new_folder(rig):
    folders = []
    for _ in range(2):
        rig.workflow.request_start(StartRequest("C26602074"))
        rig.wait_for(lambda: rig.store.list_runs(limit=1) and last_run(rig).status == "AI_PENDING"
                     and last_run(rig).folder not in folders)
        rig.wait_state(State.IDLE)
        folders.append(last_run(rig).folder)
    assert folders == ["PO-DEMO-001_C26602074", "PO-DEMO-001_C26602074_2"]


def test_heartbeat_keeps_running_while_cameras_are_busy(rig):
    """The PLC flags a link timeout if M1500 stays 1 for 3 s; a slow capture must not block the heartbeat."""
    import threading
    import time as _time

    from aoi.core.workflow import StartRequest

    release = threading.Event()
    cam = rig.workflow.cameras[0]
    real_capture = cam.capture

    def slow_capture(path):  # noqa: ANN001
        release.wait(5)
        return real_capture(path)

    cam.capture = slow_capture
    hb = rig.cfg.plc.registers.heartbeat
    rig.workflow.request_start(StartRequest(sn="250052892"))
    rig.wait_state(State.CAPTURING)
    for _ in range(3):  # worker thread is stuck in capture; heartbeat must still clear the bit
        rig.bus.poke_words(hb, [1])
        rig.wait_for(lambda: rig.bus.peek_words(hb, 1) == [0], timeout=2)
        _time.sleep(0.2)
    release.set()
    rig.wait_state(State.IDLE, timeout=15)


def test_abort_while_waiting_for_ai_cancels_the_job(rig):
    run = _captured_board(rig)                        # capture done, AI job PENDING
    rig.workflow.request_abort()
    rig.wait_for(lambda: last_run(rig).status == "ABORTED")
    job = rig.store.get_ai_job_for_run(run.id)
    assert job.status == "CANCELLED"
    assert rig.store.take_next_ai_job("ai-pc", 300) is None   # nothing left for the AI PC
    r = _client(rig).post(f"/api/ai/jobs/{job.id}/done")      # a late answer is refused
    assert r.status_code == 409


def test_cameras_shoot_in_parallel_and_db_before_capture_done(rig):
    import threading
    import time as _time

    lock, active, seen = threading.Lock(), [0], {"max": 0, "db_rows_at_done": []}
    for cam in rig.workflow.cameras:
        real = cam.capture

        def slow(path, real=real):  # noqa: ANN001
            with lock:
                active[0] += 1
                seen["max"] = max(seen["max"], active[0])
            _time.sleep(0.2)
            try:
                return real(path)
            finally:
                with lock:
                    active[0] -= 1
        cam.capture = slow

    plc = rig.workflow.plc
    real_done = plc.set_capture_done

    def done(value):  # noqa: ANN001
        if value and rig.workflow.run_id is not None:
            seen["db_rows_at_done"].append(rig.store.count_images(rig.workflow.run_id))
        real_done(value)
    plc.set_capture_done = done

    run = _captured_board(rig)
    assert seen["max"] == 2                                   # TOP and BOTTOM at the same time
    n = len(rig.workflow.cameras)
    assert seen["db_rows_at_done"] == [n * (i + 1) for i in range(run.points_total)]  # DB first, then M1005
