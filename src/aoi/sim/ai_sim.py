"""Simulated AI PC (--sim, or "Simulate AI PC" in Settings): same methods as integrations/ai_pc.HttpAiPc.

Like the real one it waits for the 2*x*y photos of a board, then writes 4 stitched images +
result.json (last) into mock_done/{P/N}/{S/N}; the same board again: {S/N}_2, _3 ... The verdicts are RANDOM.
  - a P/N containing UNKNOWN answers 404, like a P/N the AI PC was not trained for
  - the real API takes S/Ns of 1-64 digits only (400); as "Simulate AI PC" letters are allowed too, for trials
  - scan gives out the inspection ID (highest published round + 1) and only looks at the photos of that round
"""

from __future__ import annotations

import json
import random
import re
import threading
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw

from ..integrations.ai_pc import AiPcError
from ..storage import RESULT_JSON, ImageStore

TILE_PX = 384  # one photo inside the stitched image


class SimAiPc:
    is_mock = True  # photos and results in the mock folders; the tests also use it as the "real" one

    def __init__(self, images: ImageStore, delay_sec: float = 1.0, ng_rate: float = 0.1):
        self.images = images
        self.delay_sec = delay_sec
        self.ng_rate = ng_rate
        self.calls: list[tuple] = []  # start / scan / stop as received (used by the tests)
        self._lock = threading.Lock()
        self._cancel = threading.Event()  # one per session
        self._reset()

    def _reset(self) -> None:
        self.state, self.part, self.mode, self.serial = "idle", None, None, None
        self.x = self.y = self.done = 0

    # ------------------------------------------------------------------ API
    def status(self) -> dict[str, Any]:
        with self._lock:
            return {"state": self.state, "ready": self.state in ("waiting", "inspecting"), "serial": self.serial,
                    "part_number": self.part, "barcode_mode": self.mode, "last_error": None,
                    "completed_patches": self.done, "total_patches": 2 * self.x * self.y}

    def start(self, part_number: str, x: int, y: int, barcode_mode: str) -> None:
        with self._lock:
            self.calls.append(("start", part_number, x, y, barcode_mode))
            if self.state != "idle":
                raise AiPcError(409, "session already running")
            if "UNKNOWN" in part_number.upper():
                raise AiPcError(404, f"unknown part {part_number}")
            self.part, self.x, self.y, self.mode = part_number, x, y, barcode_mode
            self.state = "waiting"
            self._cancel = threading.Event()
            threading.Thread(target=self._run, args=(self._cancel,), name="sim-ai", daemon=True).start()

    def scan(self, serial: str) -> dict[str, Any]:
        with self._lock:
            self.calls.append(("scan", serial))
            if not re.fullmatch(r"[A-Za-z0-9.-]{1,64}" if self.is_mock else r"[0-9]{1,64}", serial):
                raise AiPcError(400, "serial must be 1-64 digits")
            if self.state != "waiting" or self.mode != "scan":
                raise AiPcError(409, f"state {self.state}, mode {self.mode}")
            self.serial = self.images.inspection_id(serial, self.images.next_round(self.part or "", serial, self.is_mock))
            self.state = "inspecting"
            return {"accepted_serial": serial, "accepted_inspection_id": self.serial}

    def stop(self, timeout_sec: float | None = None) -> None:
        with self._lock:
            self.calls.append(("stop",))
            self._cancel.set()
            self._reset()

    # ------------------------------------------------------------ inspection
    def _run(self, cancel: threading.Event) -> None:
        while not cancel.wait(0.05):
            serial = self.serial or (self._newest_board() if self.mode == "test" else None)
            if not serial:
                continue
            photos = self._photos(serial)
            with self._lock:
                if cancel.is_set():
                    return
                self.serial, self.state, self.done = serial, "inspecting", len(photos)
            if len(photos) < 2 * self.x * self.y or cancel.wait(self.delay_sec):
                continue
            try:
                self._write_result(serial, photos, cancel)
            except OSError:
                continue  # file busy: try again
            with self._lock:
                if cancel.is_set():
                    return
                self.serial, self.state, self.done = None, "waiting", 0

    def _newest_board(self) -> str | None:
        """Mode test: the inspection ID comes from the folder name; boards with a result are skipped.

        (The real one takes the OLDEST board, so photos of a stopped board can block it.)"""
        found = {}
        root = self.images.mock_images_dir if self.is_mock else self.images.images_dir
        for d in root.glob(f"{self.part}_*"):
            m = re.fullmatch(r"(.+)_T(?:_([0-9]+))?", d.name[len(self.part or "") + 1:])
            if m:
                board = self.images.inspection_id(m[1], int(m[2] or 1))
                photos = self._photos(board)
                if photos and not self._result_dir(board).exists():
                    found[board] = max(p.stat().st_mtime for p in photos.values())
        return max(found, key=found.__getitem__) if found else None

    def _result_dir(self, board: str) -> Path:
        return self.images.abs_result(self.images.result_dir(self.part or "", board, self.is_mock))

    def _photos(self, board: str) -> dict[tuple[str, int, int], Path]:
        """board = inspection ID"""
        sn, no = self.images.split_inspection(board)
        base = self.images.board_base(self.part or "", sn, self.is_mock)
        found = {}
        for side in ("TOP", "BOTTOM"):
            for r in range(self.y):
                for c in range(self.x):
                    p = self.images.abs_image(self.images.image_rel_path(base, sn, side, r, c, no))
                    if p.is_file():
                        found[(self.images.side_suffix(side), r, c)] = p
        return found

    def _write_result(self, sn: str, photos: dict[tuple[str, int, int], Path], cancel: threading.Event) -> None:
        labels = {k: "NG" if random.random() < self.ng_rate else "OK" for k in photos}
        boards = {s: Image.new("RGB", (self.x * TILE_PX, self.y * TILE_PX)) for s in ("T", "B")}
        for (side, r, c), path in photos.items():
            if cancel.is_set():
                return
            with Image.open(path) as im:
                im.thumbnail((TILE_PX, TILE_PX))
                boards[side].paste(im.convert("RGB"), (c * TILE_PX, r * TILE_PX))
        out = self._result_dir(sn)  # sn = inspection ID
        if (out / RESULT_JSON).exists():
            raise FileExistsError(out)  # a published result is never overwritten
        out.mkdir(parents=True, exist_ok=True)  # exists = the last try was interrupted by a locked file
        mosaics = {}
        for side, board in boards.items():
            mosaics[f"{side}_original"] = f"board_{side}_original_mosaic.jpg"
            board.save(out / mosaics[f"{side}_original"], quality=85)
            draw = ImageDraw.Draw(board)
            for (s, r, c), label in labels.items():
                if s == side and label == "NG":
                    x, y = c * TILE_PX, r * TILE_PX
                    draw.rectangle([x + 4, y + 4, x + TILE_PX - 5, y + TILE_PX - 5], outline=(255, 23, 68), width=8)
            mosaics[f"{side}_binary_overlay"] = f"board_{side}_binary_overlay_mosaic.jpg"
            board.save(out / mosaics[f"{side}_binary_overlay"], quality=85)
        sides = {s: "NG" if "NG" in [v for k, v in labels.items() if k[0] == s] else "OK" for s in ("T", "B")}
        (out / RESULT_JSON).write_text(json.dumps({
            "board_name": sn, "inspection_id": sn, "part_number": self.part, "mosaics": mosaics, "side_labels": sides,
            "patches": {f"r{r + 1}c{c + 1}_{s}": v for (s, r, c), v in labels.items()},
            "barcode": {"label": "SIMULATED"}, "board_label": "NG" if "NG" in sides.values() else "OK",
        }, indent=2), encoding="utf-8")
