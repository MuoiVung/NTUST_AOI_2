"""Auto / Manual: real and simulated devices are swapped while the app runs. No real device is touched here."""

from __future__ import annotations

import time
from pathlib import Path

import pytest

from aoi import simulation
from aoi.app import build
from aoi.config import AppConfig, CameraConfig, load_config
from aoi.core.workflow import StartRequest, State
from aoi.db import Store
from aoi.devices.camera import CameraError
from aoi.integrations.shopfloor import ShopfloorError


class DeadCamera:
    def __init__(self, cam):
        self.id, self.side, self.closed = cam.id, cam.side, 0

    def open(self): raise CameraError("not plugged in")
    def close(self): self.closed += 1
    def ready(self): return False


@pytest.fixture
def make(tmp_path):
    """The real app, but its "real" devices answer nothing (closed local port, dead cameras)."""
    made = []

    def _make(sim=False, **kw):
        cfg = AppConfig(data_dir=tmp_path, sim=sim)
        cfg.cameras = [CameraConfig("CAM1", "TOP"), CameraConfig("CAM2", "BOTTOM")]
        cfg.plc.host, cfg.plc.port, cfg.plc.timeout_sec = "127.0.0.1", 9, 0.3
        cfg.ai.base_url, cfg.ai.request_timeout_sec = "http://127.0.0.1:9", 0.3
        cfg.shopfloor.url = ""
        cfg.thumbnail_px = 64
        ctx = build(cfg, **kw)
        if not sim:
            dead = [DeadCamera(c) for c in cfg.cameras]
            if ctx.workflow.cameras is ctx.devices["camera"][0]:
                ctx.workflow.cameras = dead
            ctx.devices["camera"] = (dead, ctx.devices["camera"][1])
        ctx.devices["ai"][1].delay_sec = 0.05
        ctx.sim_plc.move_time_sec = 0.01
        ctx.sim_plc.start()
        ctx.workflow.start()
        made.append(ctx)
        return ctx
    yield _make
    for ctx in made:
        ctx.workflow.shutdown()
        ctx.sim_plc.stop()


def wait(predicate, ctx, timeout=10):
    end = time.time() + timeout
    while time.time() < end:
        if predicate():
            return
        time.sleep(0.02)
    raise AssertionError(ctx.workflow.snapshot().events[-8:])


ALL = frozenset(simulation.PARTS)


def test_auto_is_all_real_and_manual_swaps_without_a_restart(make):
    ctx = make()
    wf = ctx.workflow
    assert ctx.mode == "auto" and wf.simulated == frozenset()
    assert not wf.snapshot().plc_connected
    assert ctx.set_mode("manual", ALL)
    wait(lambda: wf.snapshot().state == State.IDLE, ctx)
    assert all(c.closed for c in ctx.devices["camera"][0])

    with pytest.raises(ShopfloorError):                              # nothing is invented for a real S/N
        wf.shopfloor.lookup("250052892")
    wf.request_start(StartRequest("250052892", 84, 60, manual_pn="P001"))
    wait(lambda: ctx.store.list_runs(1) and ctx.store.list_runs(1)[0].status in ("DONE", "ERROR"), ctx)
    run = ctx.store.list_runs(1)[0]
    assert (run.status, run.simulated, run.p_no) == ("DONE", "AI PC, shopfloor, PLC, camera", "P001")
    assert run.folder.startswith("~mock/")

    wait(lambda: not wf.snapshot().running, ctx)
    assert ctx.set_mode("auto", ALL)                                 # Auto: at most the shopfloor
    wait(lambda: wf.simulated == {"shopfloor"}, ctx)
    assert simulation.load(ctx.store) == ("auto", frozenset({"shopfloor"}))
    assert wf.shopfloor is ctx.devices["shopfloor"][1] and wf.ai is ctx.devices["ai"][0]
    assert ctx.set_mode("auto", frozenset())
    wait(lambda: wf.simulated == frozenset(), ctx)
    wait(lambda: wf.snapshot().state == State.CONNECTING, ctx)
    assert simulation.load(ctx.store) == ("auto", frozenset())
    assert wf.plc is ctx.devices["plc"][0] and not ctx.devices["plc"][1].connected


def test_only_the_chosen_parts_are_swapped(make):
    ctx = make()
    assert ctx.set_mode("manual", frozenset({"plc", "camera"}))
    wait(lambda: ctx.workflow.snapshot().state == State.IDLE, ctx)
    assert ctx.workflow.ai is ctx.devices["ai"][0] and ctx.workflow.shopfloor is ctx.devices["shopfloor"][0]
    ctx.set_mode("manual", frozenset({"plc", "camera", "ai"}))
    wait(lambda: ctx.workflow.ai is ctx.devices["ai"][1], ctx)
    assert ctx.workflow.snapshot().state == State.IDLE               # the PLC was not disconnected for this


def test_mode_is_kept_and_not_changed_while_a_board_runs(make):
    ctx = make()
    ctx.set_mode("manual", ALL)
    wait(lambda: ctx.workflow.snapshot().state == State.IDLE, ctx)
    ctx.devices["ai"][1].delay_sec = 30
    ctx.workflow.request_start(StartRequest("250052892", 84, 60, manual_pn="P001"))
    wait(lambda: ctx.workflow.snapshot().state == State.WAIT_AI, ctx)
    assert not ctx.set_mode("auto", frozenset())
    assert ctx.mode == "manual" and simulation.load(ctx.store) == ("manual", ALL)
    again = make()                                                   # next program start
    assert again.mode == "manual" and again.workflow.simulated == ALL


def test_auto_with_simulated_shopfloor_is_kept_after_a_restart(make):
    ctx = make()
    assert ctx.set_mode("auto", frozenset({"shopfloor"}))
    again = make()
    assert (again.mode, again.workflow.simulated) == ("auto", {"shopfloor"})
    ctx.store.set_setting(simulation.SETTING_SIMULATED, "ai,plc,shopfloor")   # not even from an old database
    assert simulation.load(ctx.store) == ("auto", frozenset({"shopfloor"}))


def test_simulated_shopfloor_knows_the_boards_of_the_config(make):
    ctx = make()
    ctx.devices["shopfloor"][1].boards = {"240062839": ("board14_01", 84.0, 60.0)}
    ctx.set_mode("manual", ALL)
    wait(lambda: ctx.workflow.snapshot().state == State.IDLE, ctx)
    ctx.workflow.request_start(StartRequest("240062839"))             # only the S/N, like a scan in Auto
    wait(lambda: ctx.store.list_runs(1) and ctx.store.list_runs(1)[0].status in ("DONE", "ERROR"), ctx)
    run = ctx.store.list_runs(1)[0]
    assert (run.status, run.p_no, run.pcb_length_mm, run.pcb_width_mm) == ("DONE", "board14_01", 84, 60)


def test_simulated_boards_in_config(tmp_path):
    def load(line):
        (tmp_path / "c.yaml").write_text("shopfloor:\n  simulated_boards:\n    " + line)
        return load_config(tmp_path / "c.yaml").shopfloor.simulated_boards
    assert load("'0123': {pn: P1, length: 125, width: 85}") == {"0123": ("P1", 125.0, 85.0)}
    for wrong in ("0123: {pn: P1, length: 125, width: 85}", "'0123': {pn: P1, length: 125}", "'0123': P1"):
        with pytest.raises(ValueError):
            load(wrong)


def test_sim_option_never_reaches_the_real_machine(make):
    ctx = make(sim=True)
    assert ctx.workflow.simulated == ALL
    assert ctx.set_mode("auto", frozenset())                         # only the AI PC can be real with --sim
    wait(lambda: ctx.workflow.simulated == ALL - {"ai"}, ctx)
    assert ctx.workflow.plc is ctx.devices["plc"][1] and ctx.mode == "manual"
    assert make(sim=True, with_sim_ai=False).workflow.simulated == ALL - {"ai"}


def test_switching_the_simulation_does_not_write_the_fov():
    send = simulation.fov_goes_to_plc
    assert send((), (), False, 55)                                   # real PLC with another value on the screen
    assert send({"plc"}, (), True, 40)                               # new value typed
    assert not send({"plc"}, (), False, 40)                          # 40 was the value of the simulated PLC
    assert not send((), {"plc"}, True, 55) and not send((), (), False, None)


def test_old_mock_ai_setting_becomes_manual(tmp_path):
    store = Store(tmp_path / "old.db")
    store.set_setting("mock_ai", "1")
    assert simulation.load(store) == ("manual", frozenset({"ai"}))


def test_simulated_ai_pc_recovers_from_a_locked_file(rig, monkeypatch):
    """Windows (virus scanner ...) may lock a file for a moment while the result is written."""
    real, failed = Path.write_text, []

    def locked_once(self, *a, **kw):
        if self.name == "result.json" and not failed:
            failed.append(self)
            raise PermissionError("in use")
        return real(self, *a, **kw)
    monkeypatch.setattr(Path, "write_text", locked_once)
    rig.workflow.request_start(StartRequest("250052892"))
    rig.wait_for(lambda: rig.store.list_runs(1) and rig.store.list_runs(1)[0].status in ("DONE", "ERROR"))
    assert failed and rig.store.list_runs(1)[0].status == "DONE"


def test_sn_with_letters_only_works_with_the_simulated_ai_pc(rig):
    rig.cfg.ai.barcode_mode = "scan"
    for mock, status in ((True, "DONE"), (False, "ERROR")):
        rig.ai.is_mock = mock
        rig.workflow.ai_session = None
        n = len(rig.store.list_runs())
        rig.workflow.request_start(StartRequest("M2026202101", 125, 85, manual_pn="board14_test0629_512"))
        rig.wait_for(lambda: len(rig.store.list_runs()) > n and rig.store.list_runs(1)[0].status in ("DONE", "ERROR"))
        run = rig.store.list_runs(1)[0]
        assert (run.status, run.p_no) == (status, "board14_test0629_512")
        rig.wait_for(lambda: not rig.workflow.snapshot().running)
    assert "digits only" in run.error
