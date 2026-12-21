from __future__ import annotations

import threading

from fastapi import FastAPI
from fastapi.testclient import TestClient

from aoi.api import register_api
from aoi.core.workflow import SETTING_FOV_X, SETTING_FOV_Y, StartRequest, State
from aoi.devices.plc import words_to_dword


def last_run(rig):
    return rig.store.list_runs(limit=1)[0]


def test_full_run_creates_images(rig):
    rig.store.set_setting(SETTING_FOV_X, 40)
    rig.store.set_setting(SETTING_FOV_Y, 40)
    rig.workflow.request_start(StartRequest("SN24_TEST"))  # 160 x 120 mm -> 4 x 3 points
    rig.wait_for(lambda: rig.store.list_runs(limit=1) and last_run(rig).status == "DONE")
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
    # agreed layout: {P/N}_{S/N}_T|B/{S/N}_r{row}c{col}.png, row/col from 1
    assert run.folder == "PO-DEMO-24_SN24_TEST"
    paths = {i.rel_path for i in imgs}
    assert "PO-DEMO-24_SN24_TEST_T/SN24_TEST_r1c1.png" in paths
    assert "PO-DEMO-24_SN24_TEST_B/SN24_TEST_r3c4.png" in paths

    # PLC received size and FOV in 0.01 mm
    regs = rig.cfg.plc.registers
    assert words_to_dword(*rig.bus.peek_words(regs.pcb_length, 2)) == 16000
    assert words_to_dword(*rig.bus.peek_words(regs.fov_x, 2)) == 4000
    # start bit dropped at the end
    assert rig.bus.peek_words(regs.start, 1) == [0]


def test_numeric_sn_is_written_to_plc(rig):
    rig.workflow.request_start(StartRequest("123456789"))
    rig.wait_for(lambda: rig.store.list_runs(limit=1) and last_run(rig).status == "DONE")
    assert words_to_dword(*rig.bus.peek_words(rig.cfg.plc.registers.sn, 2)) == 123456789


def test_manual_mode_skips_shopfloor(rig):
    rig.workflow.request_start(StartRequest("NOT-IN-MES", 50, 30))
    rig.wait_for(lambda: rig.store.list_runs(limit=1) and last_run(rig).status == "DONE")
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
    register_api(app, rig.cfg, rig.store, rig.images, rig.workflow)
    return TestClient(app)


def _captured_board(rig, sn="C26602074"):
    rig.workflow.request_start(StartRequest(sn))
    rig.wait_for(lambda: rig.store.list_runs(limit=1) and last_run(rig).status == "DONE")
    rig.wait_state(State.IDLE)
    return last_run(rig)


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


def test_running_from_start_and_stop_works_during_the_lookup(rig):
    """RUNNING / the Stop button follow snapshot().running: also before the run record exists."""
    real, go = rig.workflow.shopfloor.lookup, threading.Event()
    rig.workflow.shopfloor.lookup = lambda sn: (go.wait(5), real(sn))[1]
    assert not rig.workflow.snapshot().running
    rig.workflow.request_start(StartRequest("SN24_TEST"))
    rig.wait_state(State.LOOKUP)
    snap = rig.workflow.snapshot()
    assert snap.running and snap.run_id is None
    rig.workflow.request_abort()
    go.set()
    rig.wait_for(lambda: rig.store.list_runs(1) and rig.store.list_runs(1)[0].status == "ABORTED")
    rig.wait_state(State.IDLE)
    assert not rig.workflow.snapshot().running
