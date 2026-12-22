"""Cameras.

Every camera implements the same small interface, so the workflow never knows
whether it talks to a real camera or the simulator. Real IDS cameras: ids_camera.py.
Another brand: write one class with open/close/ready/capture and register it in make_camera().
"""

from __future__ import annotations

import random
import time
from pathlib import Path
from typing import Protocol

from PIL import Image, ImageDraw, ImageFilter

from ..config import CameraConfig


class CameraError(RuntimeError):
    pass


def temp_path(path: Path) -> Path:
    """Where a photo is written first: beside the _T / _B folders, not in the one the AI PC watches."""
    return path.parent.parent / f"~{path.parent.name}_{path.name}"


def publish(tmp: Path, path: Path, wait_sec: float = 3.0) -> None:
    """Move a finished photo to its final name, over the old photo if the board is inspected again.

    Windows refuses while somebody (the AI PC, a viewer) has the old photo open: try again for a moment."""
    path.parent.mkdir(parents=True, exist_ok=True)
    end = time.monotonic() + wait_sec
    while True:
        try:
            tmp.replace(path)
            return
        except PermissionError as exc:
            if time.monotonic() > end:
                raise CameraError(f"cannot overwrite {path.name}: file in use") from exc
            time.sleep(0.1)


class Camera(Protocol):
    id: str
    side: str
    # optional, about the last capture:
    #   timing = {"shot": ms, "save": ms}, for the log
    #   photo = PIL image, so that the preview is made without reading the big file again (the workflow clears it)

    def open(self) -> None: ...
    def close(self) -> None: ...
    def ready(self) -> bool: ...
    def capture(self, path: Path) -> tuple[int, int]:
        """Grab one frame, save it to `path` (JPEG/PNG by suffix), return (width, height)."""
        ...


class SimCamera:
    """Synthetic PCB patches (or crops of images in mock_images/ if present)."""

    def __init__(self, cfg: CameraConfig, mock_dir: Path | None = None, size: tuple[int, int] = (1600, 1200)):
        self.id = cfg.id
        self.side = cfg.side
        self.size = size
        self.mock_images = sorted(
            p for p in (mock_dir.iterdir() if mock_dir and mock_dir.is_dir() else [])
            if p.suffix.lower() in (".jpg", ".jpeg", ".png", ".bmp")
        )
        self._open = False
        self.counter = 0

    def open(self) -> None:
        self._open = True

    def close(self) -> None:
        self._open = False

    def ready(self) -> bool:
        return self._open

    def capture(self, path: Path) -> tuple[int, int]:
        if not self._open:
            raise CameraError(f"{self.id} not open")
        self.counter += 1
        t0 = time.perf_counter()
        rng = random.Random(f"{self.id}-{path.name}")
        if self.mock_images:
            img = self._crop_mock(rng)
        else:
            img = self._synthetic(rng)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = temp_path(path)
        t1 = time.perf_counter()
        img.save(tmp, quality=90)
        publish(tmp, path)
        self.photo = img
        self.timing = {"shot": (t1 - t0) * 1000, "save": (time.perf_counter() - t1) * 1000}
        return img.size

    def _crop_mock(self, rng: random.Random) -> Image.Image:
        src = Image.open(rng.choice(self.mock_images)).convert("RGB")
        w, h = src.size
        cw, ch = max(1, int(w * 0.6)), max(1, int(h * 0.6))
        x, y = rng.randint(0, w - cw), rng.randint(0, h - ch)
        return src.crop((x, y, x + cw, y + ch)).resize(self.size)

    def _synthetic(self, rng: random.Random) -> Image.Image:
        w, h = self.size
        img = Image.new("RGB", (w, h), (24, 92, 52))
        d = ImageDraw.Draw(img)
        for _ in range(60):  # traces
            x, y = rng.randint(0, w), rng.randint(0, h)
            d.line([(x, y), (x + rng.randint(-400, 400), y)], fill=(40, 130, 70), width=6)
            d.line([(x, y), (x, y + rng.randint(-300, 300))], fill=(40, 130, 70), width=6)
        for _ in range(25):  # components
            cw, ch = rng.randint(40, 220), rng.randint(30, 160)
            x, y = rng.randint(0, w - cw), rng.randint(0, h - ch)
            d.rectangle([x, y, x + cw, y + ch], fill=(20, 20, 22), outline=(170, 170, 170), width=3)
        for _ in range(40):  # pads
            x, y = rng.randint(0, w - 20), rng.randint(0, h - 20)
            d.rectangle([x, y, x + 18, y + 12], fill=(200, 170, 90))
        return img.filter(ImageFilter.SMOOTH)


def make_camera(cfg: CameraConfig, mock_dir: Path | None = None) -> Camera:
    """Pick the driver by `type` in config.yaml. A new camera brand = one new file + one line here."""
    if cfg.type == "sim":
        return SimCamera(cfg, mock_dir)
    if cfg.type == "ids":
        from .ids_camera import IdsCamera  # IDS packages are only needed for real cameras
        return IdsCamera(cfg)
    raise CameraError(f"Camera type {cfg.type!r} for {cfg.id} is unknown (use sim or ids).")
