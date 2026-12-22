"""Old log files, and the original photos of finished boards."""

from __future__ import annotations

import logging
import time
from datetime import date, timedelta

import pytest

from aoi import logfiles
from aoi.config import load_config
from aoi.core.workflow import StartRequest, State
from aoi.db import Store


def inspect(rig, sn="250052892"):
    n = len(rig.store.list_runs())
    rig.workflow.request_start(StartRequest(sn))
    rig.wait_for(lambda: len(rig.store.list_runs()) > n and rig.store.list_runs(1)[0].status in ("DONE", "ERROR"))
    rig.wait_for(lambda: not rig.workflow.snapshot().running)
    return rig.store.list_runs(1)[0]


@pytest.fixture
def del_rig(rig, monkeypatch):
    rig.cfg.keep_photos_boards = 0
    monkeypatch.setattr("aoi.core.workflow.PHOTO_CLEANUP_SEC", 0.05)
    return rig


@pytest.mark.parametrize("ng_rate", [0, 1])
def test_only_the_original_photos_are_deleted(del_rig, ng_rate):
    rig, im = del_rig, del_rig.images
    rig.ai.ng_rate = ng_rate
    rig.cfg.ai.barcode_mode = "scan"                 # mode test would take the stray folder below for a board
    other = im.images_dir / "PO-AUTO-GEN_999_T" / "999_r1c1.png"
    other.parent.mkdir()
    other.write_bytes(b"training photo")
    run = inspect(rig)
    photos = rig.store.list_images(run.id)
    assert run.result == ("NG" if ng_rate else "OK") and run.photos_deleted is True and len(photos) == 12
    assert [p.name for p in im.images_dir.glob("*/*")] == ["999_r1c1.png"]          # empty folders are gone too
    assert not list(im.images_dir.glob("PO-AUTO-GEN_250052892*"))
    assert len(im.mosaics_rel(run.result_dir)) == 4 and im.has_result(run.result_dir)
    assert all(im.abs_thumb(p.thumb_rel_path).is_file() for p in photos)
    again = inspect(rig)                                                             # the rounds still count
    assert again.inspection_id == "250052892_2" and again.photos_deleted is True


def test_photos_of_the_newest_5_boards_are_kept(del_rig):
    rig, im = del_rig, del_rig.images
    rig.cfg.keep_photos_boards = 5
    sns = [f"25005290{n}" for n in range(7)]

    def with_photos():
        return [sn for sn in sns if len(list(im.images_dir.glob(f"*_{sn}_*/*.png"))) == 12]
    for sn in sns[:5]:
        assert inspect(rig, sn).status == "DONE"
    time.sleep(0.3)                                                  # the clean-up while idle must not take them
    assert with_photos() == sns[:5]
    done, before = rig.store.save_ai_result, []
    rig.store.save_ai_result = lambda *a, **k: (before.append(with_photos()), done(*a, **k))
    inspect(rig, sns[5])
    assert before == [sns[:6]] and with_photos() == sns[1:6]         # board 1 goes only when board 6 has its result
    inspect(rig, sns[6])
    assert with_photos() == sns[2:7]
    assert not list(im.images_dir.glob(f"*_{sns[0]}_*")) and all(len(im.mosaics_rel(r.result_dir)) == 4
                                                                 for r in rig.store.list_runs())


def test_number_of_boards_in_config(tmp_path):
    def load(text):
        (tmp_path / "c.yaml").write_text(text)
        return load_config(tmp_path / "c.yaml").keep_photos_boards
    assert [load(t) for t in ("keep_photos_boards: 5", "keep_photos_boards: all", "ui: {}")] == [5, None, None]
    for wrong in ("-1", "five", "true", "2.5", ""):
        with pytest.raises(ValueError):
            load(f"keep_photos_boards: {wrong}")


def test_photos_are_kept_until_the_stitched_images_are_good(del_rig):
    rig, im = del_rig, del_rig.images
    write, good = rig.ai._write_result, {}

    def damaged(sn, photos, cancel):
        write(sn, photos, cancel)
        f = im.abs_result(f"PO-AUTO-GEN/{sn}") / "board_B_original_mosaic.jpg"
        good[f] = f.read_bytes()
        f.write_bytes(good[f][:len(good[f]) // 2])
    rig.ai._write_result = damaged
    run = inspect(rig)
    if not rig.store.get_run(run.id).photos_deleted:
        rig.wait_for(lambda: any("not deleted yet" in e for e in rig.workflow.snapshot().events))
    assert run.status == "DONE" and run.photos_deleted is False
    assert len(list(im.images_dir.glob("*/*.png"))) == 12
    for f, data in good.items():
        f.write_bytes(data)
    rig.wait_for(lambda: rig.store.get_run(run.id).photos_deleted is True)
    assert not list(im.images_dir.glob("*/*.png"))
    assert len([e for e in rig.workflow.snapshot().events if "not deleted yet" in e]) == 1


def test_photo_in_use_is_deleted_later(del_rig):
    rig, im = del_rig, del_rig.images
    real, busy = im.delete_photos, [1, 1]

    def delete(rels):
        if busy:
            busy.pop()
            raise PermissionError("in use")
        real(rels)
    im.delete_photos = delete
    run = inspect(rig)
    assert run.status == "DONE"
    rig.wait_for(lambda: rig.store.get_run(run.id).photos_deleted is True)
    assert not list(im.images_dir.glob("*/*.png"))


def test_photos_stay_without_a_result_or_when_switched_off(del_rig):
    rig, im = del_rig, del_rig.images
    write = rig.ai._write_result
    rig.ai._write_result = lambda *a: (_ for _ in ()).throw(OSError("AI PC broken"))
    rig.cfg.ai.result_timeout_sec = 0.5
    run = inspect(rig)
    assert run.status == "ERROR" and run.photos_deleted is None and len(list(im.images_dir.glob("*/*.png"))) == 12
    rig.workflow.request_reset()
    rig.wait_state(State.IDLE)
    rig.ai._write_result, rig.cfg.ai.result_timeout_sec, rig.cfg.keep_photos_boards = write, 5, None
    run = inspect(rig, "250052893")
    assert run.status == "DONE" and run.photos_deleted is None
    assert len(list(im.images_dir.glob("*250052893*/*.png"))) == 12


def test_both_photo_rows_or_none(tmp_path):
    store = Store(tmp_path / "x.db")
    run = store.create_run(run_code="a", sn="a", pcb_length_mm=1, pcb_width_mm=1, fov_x_mm=1, fov_y_mm=1)
    row = dict(run_id=run.id, side="TOP", point_index=1, row=0, col=0, rel_path="a")
    with pytest.raises(Exception):
        store.add_images([row, row | {"rel_path": None}])
    assert store.count_images(run.id) == 0


def test_log_files_one_per_day_old_ones_deleted(tmp_path, monkeypatch):
    def name(days):
        return tmp_path / f"aoi-{date.today() - timedelta(days=days)}.log"
    for days in (1, 89, 90, 91, 400):
        name(days).write_text("x" * 100)
    (tmp_path / "aoi.log").write_text("other file")
    (tmp_path / "notes-2020-01-01.log").write_text("other file")
    log = logfiles.DailyLog(tmp_path)
    logger = logging.Logger("t")
    logger.addHandler(log)
    logger.info("hello")
    assert "hello" in name(0).read_text(encoding="utf-8")
    assert [d for d in (1, 89, 90, 91, 400) if name(d).exists()] == [1, 89, 90]
    log.set_keep_days(30)
    assert [d for d in (1, 89, 90) if name(d).exists()] == [1]
    name(2).write_text("x" * 100)
    monkeypatch.setattr(logfiles, "MAX_TOTAL_BYTES", 150)
    log.clean()
    assert name(1).exists() and not name(2).exists() and name(0).exists()
    monkeypatch.setattr(logfiles, "MAX_DAY_BYTES", 300)
    for _ in range(50):
        logger.info("the same error again and again")
    assert name(0).stat().st_size < 600 and "full" in name(0).read_text(encoding="utf-8")
    assert (tmp_path / "aoi.log").exists() and (tmp_path / "notes-2020-01-01.log").exists()
    log.close()
