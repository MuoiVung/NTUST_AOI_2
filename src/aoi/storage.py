r"""Folder layout agreed with the AI team. ALL folder/file naming lives here.

    <images_dir>\                               "data" of the AI team, shared to the AI PC
        {P/N}_{S/N}_T\{S/N}_r1c1.png ...        TOP photos  (row/col start at 1)
        {P/N}_{S/N}_B\{S/N}_r1c1.png ...        BOTTOM photos, same file names
        {P/N}_{S/N}_T_2\  {P/N}_{S/N}_B_2\      same board inspected again (round 2), then _3 ...
    <results_dir>\                              "done" of the AI team, WRITTEN BY THE AI PC, the app only reads:
        {P/N}\{inspection ID}\                  {S/N}, then {S/N}_2, {S/N}_3 ...
            result.json                         verdict per photo and for the board
            board_T_original_mosaic.jpg         4 stitched images, named in result.json "mosaics"
            board_T_binary_overlay_mosaic.jpg   (binary_overlay = defects marked)
            board_B_original_mosaic.jpg
            board_B_binary_overlay_mosaic.jpg

Layout of the AI team's windows_ipc v3 (2026-12-21, their board_names.py). The AI PC gives out the inspection ID
in mode scan; the photos must go to the folders of that round.

Simulated AI PC: same names in two folders of its own, beside the real ones: mock_aoi_images and mock_done. The real
AI PC never sees them. In the DB their paths start with "~mock/".

Thumbnails for the UI go to <data_dir>\thumbs so the AI PC only sees real images.
"""

from __future__ import annotations

import json
import re
from pathlib import Path, PurePosixPath
from typing import Any

from PIL import Image

IMAGE_FORMATS = ("png", "bmp")  # both without loss; the AI PC reads both
SIDE_SUFFIX = {"TOP": "T", "BOTTOM": "B"}  # camera side (config.yaml) -> folder suffix
RESULT_JSON = "result.json"
MOCK = "~mock/"  # no P/N can start like this, see safe()
MOSAICS = ("T_original", "T_binary_overlay", "B_original", "B_binary_overlay")

# round 2 and up; "unknown_2" is a name the AI PC gives to an unreadable code, not a round
_ROUND = re.compile(r"(?!unknown_)(.+)_([2-9]|[1-9][0-9]+)")

_SAFE = re.compile(r"[^A-Za-z0-9._-]+")


def safe(name: str, fallback: str = "UNKNOWN") -> str:
    cleaned = _SAFE.sub("_", name.strip()).strip("._")
    return cleaned or fallback


class ImageStore:
    def __init__(self, images_dir: Path, results_dir: Path, thumbs_dir: Path, thumbnail_px: int = 360):
        self.images_dir = images_dir
        self.results_dir = results_dir
        self.mock_images_dir = images_dir.with_name(f"mock_{images_dir.name}")
        self.mock_results_dir = results_dir.with_name(f"mock_{results_dir.name}")
        self.thumbs_dir = thumbs_dir
        self.images_dir.mkdir(parents=True, exist_ok=True)
        self.results_dir.mkdir(parents=True, exist_ok=True)
        self.thumbs_dir.mkdir(parents=True, exist_ok=True)
        self.thumbnail_px = thumbnail_px
        self.set_format(IMAGE_FORMATS[0])

    def set_format(self, image_format: str) -> None:
        """Format of the next photos (Settings screen); the ones already saved keep theirs."""
        if image_format not in IMAGE_FORMATS:
            raise ValueError(f"photo format must be one of {IMAGE_FORMATS}, not {image_format!r}")
        self.image_format = image_format
        self.image_ext = f".{image_format}"

    # ------------------------------------------------------------------ names
    @staticmethod
    def board_base(p_no: str, sn: str, mock: bool = False) -> str:
        """{P/N}_{S/N}"""
        return (MOCK if mock else "") + f"{safe(p_no, 'NO_PN')}_{safe(sn)}"

    @staticmethod
    def part_name(p_no: str) -> str:
        """P/N as used in the folder names; the AI PC gets the same text."""
        return safe(p_no, "NO_PN")

    @staticmethod
    def side_suffix(side: str) -> str:
        return SIDE_SUFFIX.get(side.upper(), safe(side))

    def image_rel_path(self, base: str, sn: str, side: str, row: int, col: int, round_no: int = 1) -> str:
        """row/col are 0-based in the app; file names start at r1c1 like the AI team's data."""
        return f"{self.photo_folder(base, self.side_suffix(side), round_no)}/{safe(sn)}_r{row + 1}c{col + 1}{self.image_ext}"

    @staticmethod
    def photo_folder(base: str, suffix: str, round_no: int) -> str:
        """{P/N}_{S/N}_T, then ..._T_2, _T_3 (same board inspected again)."""
        return f"{base}_{suffix}" + (f"_{round_no}" if round_no > 1 else "")

    @staticmethod
    def inspection_id(sn: str, round_no: int) -> str:
        return safe(sn) + (f"_{round_no}" if round_no > 1 else "")

    @staticmethod
    def split_inspection(inspection_id: str) -> tuple[str, int]:
        """"007_2" -> ("007", 2)"""
        m = _ROUND.fullmatch(inspection_id)
        return (m[1], int(m[2])) if m else (inspection_id, 1)

    def round_photos(self, base: str, round_no: int) -> list[Path]:
        """Every file in the two photo folders of one round."""
        folders = [self.abs_image(self.photo_folder(base, s, round_no)) for s in SIDE_SUFFIX.values()]
        return [f for d in folders if d.is_dir() for f in d.iterdir() if f.is_file()]

    def delete_round(self, base: str, round_no: int) -> int:
        """Delete the photos of one round for good; the caller makes sure that it has no result. OSError = file in use."""
        photos = self.round_photos(base, round_no)
        for f in photos:
            f.unlink()
        for d in {f.parent for f in photos}:
            try:
                d.rmdir()
            except OSError:  # not empty or open in Explorer: an empty folder does no harm
                pass
        return len(photos)

    def delete_photos(self, rels: list[str]) -> None:
        """Delete exactly these photos, then their folders if nothing else is in them. OSError = file in use."""
        files = [self.abs_image(r) for r in rels]
        for f in files:
            f.unlink(missing_ok=True)
        for d in {f.parent for f in files}:
            try:
                d.rmdir()
            except OSError:  # other files in it, already gone or open in Explorer
                pass

    def missing_mosaics(self, result_dir: str) -> list[str]:
        """Stitched images of the AI PC that are missing or cannot be read completely; [] = all 4 are good."""
        rels, bad = self.mosaics_rel(result_dir), []
        for key in MOSAICS:
            try:
                with Image.open(self.abs_result(rels[key])) as img:
                    img.load()
            except (KeyError, OSError, SyntaxError, ValueError):
                bad.append(key)
        return bad

    def has_result(self, result_dir: str) -> bool:
        return (self.abs_result(result_dir) / RESULT_JSON).exists()

    # --------------------------------------------------------------- AI results
    def result_dir(self, p_no: str, inspection_id: str, mock: bool = False) -> str:
        return (MOCK if mock else "") + f"{self.part_name(p_no)}/{inspection_id}"

    def next_round(self, p_no: str, sn: str, mock: bool = False) -> int:
        """Highest round with a published result + 1: the rule of the AI PC."""
        rounds = [0]
        for f in self.abs_result(self.result_dir(p_no, "", mock)).glob(f"*/{RESULT_JSON}"):
            name, no = self.split_inspection(f.parent.name)
            if name == safe(sn):
                rounds.append(no)
        return max(rounds) + 1

    def read_result(self, result_dir: str) -> dict[str, Any] | None:
        """result.json of one result folder; None while the AI PC is still writing (json or an image missing)."""
        folder = self.abs_result(result_dir)
        try:
            data = json.loads((folder / RESULT_JSON).read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            return None
        if not isinstance(data, dict):
            return None
        files = [folder / Path(str(f)).name for f in (data.get("mosaics") or {}).values()]
        return data if all(f.is_file() and f.stat().st_size for f in files) else None

    def mosaics_rel(self, result_dir: str) -> dict[str, str]:
        """{"T_original": path relative to results_dir, ...} of the stitched images that exist."""
        if not result_dir:
            return {}
        names = (self.read_result(result_dir) or {}).get("mosaics") or {}
        return {k: f"{result_dir}/{Path(str(names[k])).name}" for k in MOSAICS if k in names}

    # ------------------------------------------------------------------ paths
    def abs_image(self, rel: str) -> Path:
        return self.mock_images_dir / rel[len(MOCK):] if rel.startswith(MOCK) else self.images_dir / rel

    def abs_result(self, rel: str) -> Path:
        return self.mock_results_dir / rel[len(MOCK):] if rel.startswith(MOCK) else self.results_dir / rel

    def abs_thumb(self, rel: str) -> Path:
        return self.thumbs_dir / rel

    def make_thumbnail(self, rel: str, photo: Image.Image | None = None) -> str:
        """Small JPEG for the UI; returns its path relative to thumbs/. photo = the picture if still in memory."""
        thumb_rel = str(PurePosixPath(rel).with_suffix(".jpg"))
        src, dst = self.abs_image(rel), self.abs_thumb(thumb_rel)
        dst.parent.mkdir(parents=True, exist_ok=True)
        with (photo if photo is not None else Image.open(src)) as img:
            step = max(1, min(img.size) // (2 * self.thumbnail_px))
            if step > 1:  # fast and smooth first step for the big photos
                img = img.convert("RGB").reduce(step)
            img.thumbnail((self.thumbnail_px, self.thumbnail_px))
            img.convert("RGB").save(dst, "JPEG", quality=80)
        return thumb_rel
