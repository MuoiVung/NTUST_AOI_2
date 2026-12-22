"""Skipped points, photos of a moving machine, timing log. The PLC here behaves like the real ladder (S508)."""

from __future__ import annotations

import logging
import threading
import time

import pytest

from aoi.config import AppConfig, CameraConfig, PlcConfig
from aoi.core.workflow import StartRequest, State, Workflow
from aoi.db import Store
from aoi.devices.camera import SimCamera
from aoi.devices.plc import ExcelPlcLink, MemoryBus
from aoi.integrations.shopfloor import SimShopfloor
from aoi.sim.ai_sim import SimAiPc
from aoi.storage import ImageStore
from test_excel_plc import REGS


class Ladder:
    """Does NOT reset M1005 and only looks at its level: an old M1005 lets the next point pass, like the real one."""

    def __init__(self, bus):
        self.bus, self.stop = bus, threading.Event()
        self.leave_at = 0          # leaves this point without waiting for M1005
        self.finished = threading.Event()
        self.thread = threading.Thread(target=self.run, daemon=True)
        self.thread.start()

    def bit(self, name):
        return self.bus.peek_words(name, 1)[0]

    def run(self):
        for reg, v in (("D906", 3), ("D914", 2), ("D920", 6), ("D990", 55)):
            self.bus.poke_words(reg, [v])
        while not self.stop.wait(0.002):
            if not self.bit("M10"):
                continue
            self.finished.clear()
            self.bus.poke_words("D1000", [2])
            self.bus.poke_words("D922", [0])
            for point in range(1, 7):
                if self.stop.wait(0.15):
                    return
                self.bus.poke_words("D922", [point])
                self.bus.poke_words("M1000", [1])
                if point == self.leave_at:
                    self.stop.wait(0.05)
                else:
                    while not self.bit("M1005"):
                        if self.stop.wait(0.002):
                            return
                    self.stop.wait(0.02)
                self.bus.poke_words("M1000", [0])
            self.bus.poke_words("D1000", [0])
            self.finished.set()


@pytest.fixture
def board(tmp_path):
    cfg = AppConfig(data_dir=tmp_path, cameras=[CameraConfig("CAM1", "TOP"), CameraConfig("CAM2", "BOTTOM")],
                    plc=PlcConfig(protocol="excel", registers=REGS), thumbnail_px=64)
    cfg.plc.move_timeout_sec = cfg.plc.start_timeout_sec = 3
    store = Store(cfg.db_path)
    images = ImageStore(cfg.images_dir, cfg.results_dir, tmp_path / "thumbs", 64)
    bus = MemoryBus()
    link = ExcelPlcLink(bus, cfg.plc)
    link.START_PULSE_SEC = 0.05
    ai = SimAiPc(images, delay_sec=0.05, ng_rate=0)
    ai.is_mock = False
    ladder = Ladder(bus)
    wf = Workflow(cfg, store, link, [SimCamera(c, None, size=(320, 240)) for c in cfg.cameras], SimShopfloor(), images, ai)
    wf.start()

    def wait(check, sec=8.0):
        end = time.time() + sec
        while not check():
            assert time.time() < end, wf.snapshot().events[-8:]
            time.sleep(0.005)

    def run(sn="250052892"):
        wait(lambda: wf.snapshot().state == State.IDLE)
        n = len(store.list_runs())
        wf.request_start(StartRequest(sn))
        wait(lambda: len(store.list_runs()) > n and store.list_runs(1)[0].status in ("DONE", "ERROR"))
        wait(lambda: not wf.snapshot().running)
        return store.list_runs(1)[0]

    yield type("Board", (), dict(cfg=cfg, store=store, bus=bus, link=link, ladder=ladder, wf=wf, wait=staticmethod(wait),
                                 run=staticmethod(run), images=images))
    wf.shutdown()
    ladder.stop.set()


def test_normal_boards_raise_no_false_alarm(board, caplog):
    caplog.set_level(logging.INFO)
    for sn in ("250052892", "250052893"):       # the second one starts with D922 = 6 left from the first
        run = board.run(sn)
        assert (run.status, run.result) == ("DONE", "OK")
        assert [i.point_index for i in board.store.list_images(run.id) if i.side == "TOP"] == [1, 2, 3, 4, 5, 6]
    lines = [r.getMessage() for r in caplog.records if "TIMING" in r.getMessage()]
    assert len([x for x in lines if " point " in x]) == 12 and len([x for x in lines if " board," in x]) == 2
    for key in ("move=", "poll_max=", "done_off=", "TOP_shot=", "TOP_save=", "BOTTOM_thumb=", "db=", "check=", "done_on="):
        assert key in lines[1]
    assert not [r for r in caplog.records if "heartbeat" in r.getMessage()]


def test_old_m1005_skips_points_like_on_2026_12_21(board):
    """Clearing M1005 reaches the PLC late: error at once, no more photos, but the machine still goes home."""
    write, slow = board.link.set_capture_done, []

    def late(value):
        if not value and board.wf.last_point_index == 1 and not slow:
            slow.append(1)
            time.sleep(0.4)                      # M1005 still ON when the PLC reaches point 2
        write(value)
    board.link.set_capture_done = late
    board.wf.request_start(StartRequest("250052892"))
    board.wait(lambda: "expected point 2" in board.wf.snapshot().error)
    assert board.wf.snapshot().running and not board.ladder.finished.is_set()       # told before the machine is home
    board.wait(lambda: not board.wf.snapshot().running)
    run = board.store.list_runs(1)[0]
    assert run.status == "ERROR" and "PLC is at point" in run.error and run.result is None
    assert board.store.count_images(run.id) == 2 and board.ladder.finished.is_set()
    board.link.set_capture_done = write
    board.wf.request_reset()
    assert board.run().status == "DONE"          # same board again: photos of the bad try are replaced


def test_plc_moves_while_the_photos_are_taken(board):
    """All photos would be there, but one was taken while the machine moved: must not get an AI verdict."""
    cam = board.wf.cameras[0]
    real = cam.capture

    def slow(path):
        if "r1c3" in path.name:
            time.sleep(0.12)
        return real(path)
    cam.capture, board.ladder.leave_at = slow, 3
    run = board.run()
    assert run.status == "ERROR" and run.error == "PLC left point 3 while the photos were taken"
    assert board.ladder.finished.is_set() and run.result is None


def test_wrong_number_read_once_is_ignored(board):
    real, wrong = board.link.read_status, []

    def read():
        st = real()
        if st.status == 1 and st.point_index == 3 and board.wf.last_point_index == 2 and not wrong:
            wrong.append(1)
            return type(st)(st.status, 5, 1, 1, st.total)
        return st
    board.link.read_status = read
    run = board.run()
    assert wrong and run.status == "DONE"


def test_camera_failure_does_not_leave_the_machine_waiting(board):
    """The PLC waits for M1005 at every point: it gets it also after the failure, and goes home."""
    cam = board.wf.cameras[1]
    real, opened = cam.capture, []

    def broken(path):
        if "r1c2" in path.name:
            cam.close()                          # like ids_camera.py: must be opened again
            raise RuntimeError("no image")
        return real(path)
    cam.capture = broken
    run = board.run()
    assert run.status == "ERROR" and run.error == "Camera BOTTOM failed at r1c2: no image"
    assert board.ladder.finished.is_set() and board.store.count_images(run.id) == 2 and run.result is None
    cam.capture, open_ = real, cam.open
    cam.open = lambda: (opened.append(1), open_())
    board.wf.request_reset()
    assert board.run().status == "DONE" and opened == [1]
