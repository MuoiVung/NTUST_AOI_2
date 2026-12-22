"""FOV from Settings into the PLC, admin password, facts stored with each run."""

from __future__ import annotations

from pathlib import Path

from test_excel_plc import REGS

from aoi.admin import MAX_TRIES, Admin
from aoi.config import PlcConfig, load_config
from aoi.core.workflow import SETTING_FOV_X, SETTING_FOV_Y, StartRequest, State
from aoi.db import Image, Run
from aoi.devices.plc import ExcelPlcLink, MemoryBus
from aoi.ui import grid_cells


def set_fov(rig, mm):
    rig.store.set_setting(SETTING_FOV_X, float(mm))
    rig.store.set_setting(SETTING_FOV_Y, float(mm))


def test_fov_is_not_written_until_saved_in_settings(rig):
    assert rig.workflow.snapshot().plc_fov == 0                     # read at connect, not overwritten
    set_fov(rig, 30)
    rig.workflow.request_send_fov()                                 # what Save does
    rig.wait_for(lambda: rig.workflow.snapshot().plc_fov == 30)


def test_fov_is_sent_again_after_the_plc_lost_it(rig):
    set_fov(rig, 30)
    rig.workflow.request_send_fov()
    rig.wait_for(lambda: rig.workflow.snapshot().plc_fov == 30)
    rig.bus.poke_words(rig.cfg.plc.registers.fov_x, [5500, 0])      # power-on value of the ladder
    rig.bus.close()
    rig.wait_state(State.CONNECTING)
    rig.wait_state(State.IDLE, timeout=8)
    assert rig.workflow.plc.read_fov() == 30


def test_fov_is_not_written_while_the_plc_moves(rig):
    rig.bus.poke_words(rig.cfg.plc.registers.status, [2])
    set_fov(rig, 30)
    rig.workflow.request_send_fov()
    rig.wait_for(lambda: any("PLC is moving" in e for e in rig.workflow.snapshot().events))
    assert rig.workflow.plc.read_fov() == 0
    rig.workflow.request_start(StartRequest("250052824"))           # and no board with the wrong FOV
    rig.wait_state(State.ERROR)
    assert "FOV" in rig.workflow.snapshot().error


def test_real_plc_fov_register():
    bus = MemoryBus()
    bus.connect()
    link = ExcelPlcLink(bus, PlcConfig(protocol="excel", registers=REGS))
    link.START_PULSE_SEC = 0
    bus.poke_words("D990", [55, 7])
    assert link.read_fov() == 55
    link.write_fov(44, 44)
    assert bus.peek_words("D990", 2) == [44, 7]                     # one 16-bit word, the neighbour untouched


def test_run_remembers_how_it_was_inspected(rig):
    rig.ai.is_mock = True
    rig.workflow.request_start(StartRequest("250052824"))
    rig.wait_for(lambda: rig.store.list_runs(1) and rig.store.list_runs(1)[0].status == "DONE")
    run = rig.store.list_runs(1)[0]
    assert (run.barcode_mode, run.mock_ai, run.grid_x, run.grid_y) == ("test", True, 4, 3)


def test_mock_ai_pc_has_its_own_folders(rig):
    """A S/N tried with the Mock AI PC is still a first inspection for the real one."""
    def inspect(mock):
        rig.ai.stop()                    # else its thread can look at the mock folder and the real one in one go
        rig.ai.is_mock = mock
        n = len(rig.store.list_runs())
        rig.workflow.request_start(StartRequest("250052892"))
        rig.wait_for(lambda: len(rig.store.list_runs()) > n and rig.store.list_runs(1)[0].status in ("DONE", "ERROR"))
        rig.wait_state(State.IDLE)
        return rig.store.list_runs(1)[0]

    im = rig.images
    mock1, mock2 = inspect(True), inspect(True)
    assert (mock1.inspection_id, mock2.inspection_id) == ("250052892", "250052892_2")
    assert (im.mock_images_dir.name, im.mock_results_dir.name) == ("mock_images", "mock_done")
    assert not list(im.images_dir.iterdir()) and not list(im.results_dir.iterdir())
    real = inspect(False)
    assert real.inspection_id == "250052892" and real.result_dir == "PO-AUTO-GEN/250052892"
    assert len(list(im.images_dir.glob("*/*.png"))) == 12 and len(list(im.mock_images_dir.glob("*/*.png"))) == 24
    for run in (mock1, mock2, real):                                # each one still finds its own pictures
        assert len(im.mosaics_rel(run.result_dir)) == 4
        photos = rig.store.current_images(run.id)
        assert len(photos) == 12 and all(im.abs_image(p.rel_path).is_file() for p in photos)
        assert all(im.abs_thumb(p.thumb_rel_path).is_file() for p in photos)


def test_admin_password(rig):
    admin = Admin(rig.store)
    assert not admin.is_set() and not admin.check("")
    admin.set_password("secret1")
    assert admin.is_set() and admin.check("secret1") and not admin.check("secret2")
    assert "secret1" not in (rig.store.get_setting("admin_password_hash") or "")
    assert admin.check("secret1")
    for _ in range(MAX_TRIES):
        admin.check("wrong")
    assert admin.wait_sec() > 0 and not admin.check("secret1")      # blocked for a moment
    admin.reset()
    assert not admin.is_set()


def test_photos_are_shown_like_the_real_board():
    """Only the order on the screen; checked by eye on a real board (S/N 20261221002)."""
    cams = {c.side: c for c in load_config(Path(__file__).parents[1] / "config.yaml").cameras}
    assert {s: (c.view_rotate, c.view_flip_rows) for s, c in cams.items()} == {"TOP": (90, True), "BOTTOM": (90, False)}
    run, first = Run(grid_x=3, grid_y=2), [Image(side="TOP", row=0, col=0)]
    row1, row2 = [(0, 0), (0, 1), (0, 2)], [(1, 0), (1, 1), (1, 2)]
    assert grid_cells(first, run, flip_rows=True) == [row2, row1]      # full grid from the first photo on
    assert grid_cells(first, run, flip_rows=False) == [row1, row2]
    assert grid_cells(first, Run(), flip_rows=True) == [[(0, 0)]]      # old runs have no grid stored
