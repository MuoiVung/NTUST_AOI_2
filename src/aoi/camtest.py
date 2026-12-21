"""Camera test without PLC and without the UI.

    python -m aoi.camtest                 list cameras, take 1 picture with each camera in config.yaml
    python -m aoi.camtest --list          only list the cameras IDS peak sees
    python -m aoi.camtest --rows 2 --cols 3   take a small grid (r1c1..r2c3) with each camera
    python -m aoi.camtest --sn 123 --pn TESTPN
    python -m aoi.camtest --save-settings  save each camera's CURRENT settings (made in Cockpit)
                                           to its settings_file in config.yaml (camera_settings/*.cset)

Pictures are saved exactly like a real inspection (storage.py):
    <images_dir>\\{P/N}_{S/N}_T\\{S/N}_r1c1.png   (TOP)
    <images_dir>\\{P/N}_{S/N}_B\\{S/N}_r1c1.png   (BOTTOM)
The same P/N + S/N again goes to _T_2 / _B_2, _3 ... Nothing goes into the database.
Close IDS peak Cockpit first.
"""

from __future__ import annotations

import argparse
import time

from .__main__ import DEFAULT_CONFIG
from .config import load_config
from .devices.camera import CameraError, make_camera
from .storage import ImageStore


def main() -> int:
    ap = argparse.ArgumentParser(prog="aoi.camtest", description="take test pictures with the real cameras")
    ap.add_argument("--config", default=str(DEFAULT_CONFIG))
    ap.add_argument("--list", action="store_true", help="only list connected IDS cameras")
    ap.add_argument("--save-settings", action="store_true",
                    help="store the cameras' current settings to their settings_file (close Cockpit first)")
    ap.add_argument("--sn", default="CAMTEST")
    ap.add_argument("--pn", default="CAMTEST")
    ap.add_argument("--rows", type=int, default=1)
    ap.add_argument("--cols", type=int, default=1)
    args = ap.parse_args()

    cfg = load_config(args.config)
    if any(c.type == "ids" for c in cfg.cameras) or args.list:
        from .devices.ids_camera import list_ids_cameras
        cams = list_ids_cameras()
        print(f"IDS cameras connected: {len(cams)}")
        for c in cams:
            print(f"  {c['model']}  serial {c['serial']}  name {c['name'] or '-'}  "
                  + ("free" if c["free"] else "IN USE (close IDS peak Cockpit)"))
        if args.list:
            return 0

    if args.save_settings:
        from .devices.ids_camera import save_settings
        failed = 0
        for c in cfg.cameras:
            if c.type != "ids" or not c.settings_file:
                print(f"{c.id} {c.side}: no settings_file in config.yaml - skipped")
                continue
            try:
                summary = save_settings(c.serial or c.side, c.settings_file)
                print(f"{c.id} {c.side}: saved {summary}")
                print(f"    -> {c.settings_file}")
            except Exception as exc:  # noqa: BLE001
                failed += 1
                print(f"{c.id} {c.side}: ERROR {exc}")
        return 1 if failed else 0

    images = ImageStore(cfg.images_dir, cfg.results_dir, cfg.data_dir / "thumbs", cfg.thumbnail_px)
    base = images.board_base(args.pn, args.sn)
    no = 1
    while images.round_photos(base, no):
        no += 1
    failed = 0
    for cam_cfg in cfg.cameras:
        cam = make_camera(cam_cfg)
        print(f"\n{cam_cfg.id} {cam_cfg.side} ({cam_cfg.type} {cam_cfg.serial})")
        try:
            t = time.perf_counter()
            cam.open()
            print(f"  open      {time.perf_counter() - t:5.2f} s")
            for r in range(args.rows):
                for c in range(args.cols):
                    path = images.abs_image(images.image_rel_path(base, args.sn, cam_cfg.side, r, c, no))
                    t = time.perf_counter()
                    w, h = cam.capture(path)
                    mb = path.stat().st_size / 1e6
                    print(f"  r{r + 1}c{c + 1}  {time.perf_counter() - t:5.2f} s  {w}x{h}  {mb:.1f} MB  {path}")
        except CameraError as exc:
            failed += 1
            print(f"  ERROR: {exc}")
        finally:
            cam.close()
    print(f"\nFolders: {images.images_dir / images.photo_folder(base, 'T', no)} and _B" if failed < len(cfg.cameras) else "")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
