"""Camera selection from config.yaml (no hardware needed)."""

from __future__ import annotations

from aoi.config import load_config
from aoi.devices.camera import SimCamera, make_camera

YAML = """
cameras:
  - {id: CAM1, side: top, type: ids, serial: '4110053901', user_set: UserSet0, timeout_ms: 2500}
  - {id: CAM2, side: BOTTOM, type: ids}
"""


def test_ids_camera_fields_are_read(tmp_path):
    p = tmp_path / "config.yaml"
    p.write_text(YAML, encoding="utf-8")
    cfg = load_config(p)
    top, bottom = cfg.cameras
    assert (top.side, top.type, top.serial, top.user_set, top.timeout_ms) == ("TOP", "ids", "4110053901", "UserSet0", 2500)
    assert (bottom.serial, bottom.user_set, bottom.timeout_ms) == ("", "", 3000)


def test_sim_forces_sim_cameras_unless_real_cameras(tmp_path):
    p = tmp_path / "config.yaml"
    p.write_text(YAML, encoding="utf-8")
    assert all(c.type == "sim" for c in load_config(p, sim=True).cameras)
    assert all(c.type == "ids" for c in load_config(p, sim=True, real_cameras=True).cameras)
    assert isinstance(make_camera(load_config(p, sim=True).cameras[0]), SimCamera)


def test_settings_file_is_relative_to_config(tmp_path):
    p = tmp_path / "config.yaml"
    p.write_text("cameras:\n  - {id: CAM1, side: TOP, type: ids, settings_file: camera_settings/TOP.cset}\n",
                 encoding="utf-8")
    cam = load_config(p).cameras[0]
    assert cam.settings_file == str((tmp_path / "camera_settings" / "TOP.cset").resolve())
