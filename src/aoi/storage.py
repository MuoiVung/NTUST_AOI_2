r"""Folder layout agreed with the AI team. ALL folder/file naming lives here.

    <images_dir>\                               shared to the AI PC, e.g. \\AOI-PC\AIPC_IPC_Testing\aoi_images
        {P/N}_{S/N}\                            one board = one AI job   (folder_path sent to the AI PC)
            {P/N}_{S/N}_F\{S/N}_r1c1.png ...    front side patches  (row/col start at 1)
            {P/N}_{S/N}_B\{S/N}_r1c1.png ...    back side patches
            {P/N}_{S/N}_RESULT\                 written by the AI PC, always these 5 files:
                {P/N}_{S/N}_result.json
                {P/N}_{S/N}_F_stitched.png      whole front side, patches stitched together
                {P/N}_{S/N}_B_stitched.png
                {P/N}_{S/N}_F_detected.png      stitched + defects marked
                {P/N}_{S/N}_B_detected.png
        {P/N}_{S/N}_2\                          same board inspected again (sub-folders keep {P/N}_{S/N}_F ...)

Example: board14_test0629_512_250052892\board14_test0629_512_250052892_F\250052892_r1c1.png

Thumbnails for the UI go to <data_dir>\thumbs so the AI PC only sees real images.
"""

from __future__ import annotations

import os
import re
from pathlib import Path, PurePosixPath
from typing import Callable

from PIL import Image

IMAGE_EXT = ".png"
SIDE_SUFFIX = {"TOP": "F", "BOTTOM": "B"}  # camera side (config.yaml) -> folder suffix
RESULT_SUFFIX = "RESULT"
# PROVISIONAL - the AI team will give the final result file names/format; change them here only.
# key -> file name pattern inside {base}_RESULT ({base} = {P/N}_{S/N})
RESULT_FILES = {
    "json": "{base}_result.json",
    "F_stitched": "{base}_F_stitched.png",
    "B_stitched": "{base}_B_stitched.png",
    "F_detected": "{base}_F_detected.png",
    "B_detected": "{base}_B_detected.png",
}

_SAFE = re.compile(r"[^A-Za-z0-9._-]+")


def safe(name: str, fallback: str = "UNKNOWN") -> str:
    cleaned = _SAFE.sub("_", name.strip()).strip("._")
    return cleaned or fallback


class ImageStore:
    def __init__(self, images_dir: Path, thumbs_dir: Path, shared_images_root: str = "", thumbnail_px: int = 360):
        self.images_dir = images_dir
        self.thumbs_dir = thumbs_dir
        self.images_dir.mkdir(parents=True, exist_ok=True)
        self.thumbs_dir.mkdir(parents=True, exist_ok=True)
        self.shared_root = os.path.expandvars(shared_images_root.strip())  # %COMPUTERNAME% allowed
        self.thumbnail_px = thumbnail_px

    # ------------------------------------------------------------------ names
    @staticmethod
    def board_base(p_no: str, sn: str) -> str:
        """{P/N}_{S/N}"""
        return f"{safe(p_no, 'NO_PN')}_{safe(sn)}"

    def run_folder(self, p_no: str, sn: str, is_taken: Callable[[str], bool] = lambda _name: False) -> str:
        """{P/N}_{S/N}; if already used (board inspected again): {P/N}_{S/N}_2, _3, ..."""
        base = self.board_base(p_no, sn)
        name, n = base, 1
        while (self.images_dir / name).exists() or is_taken(name):
            n += 1
            name = f"{base}_{n}"
        return name

    @staticmethod
    def side_suffix(side: str) -> str:
        return SIDE_SUFFIX.get(side.upper(), safe(side))

    def image_rel_path(self, run_folder: str, base: str, sn: str, side: str, row: int, col: int) -> str:
        """row/col are 0-based in the app; file names start at r1c1 like the AI team's data."""
        return f"{run_folder}/{base}_{self.side_suffix(side)}/{safe(sn)}_r{row + 1}c{col + 1}{IMAGE_EXT}"

    def result_dir_rel(self, run_folder: str, base: str) -> str:
        return f"{run_folder}/{base}_{RESULT_SUFFIX}"

    def result_files_rel(self, run_folder: str, base: str) -> dict[str, str]:
        d = self.result_dir_rel(run_folder, base)
        return {k: f"{d}/{pattern.format(base=base)}" for k, pattern in RESULT_FILES.items()}

    def missing_result_files(self, run_folder: str, base: str) -> list[str]:
        return [PurePosixPath(rel).name for rel in self.result_files_rel(run_folder, base).values()
                if not self.abs_image(rel).is_file()]

    # ------------------------------------------------------------------ paths
    def abs_image(self, rel: str) -> Path:
        return self.images_dir / rel

    def abs_thumb(self, rel: str) -> Path:
        return self.thumbs_dir / rel

    def make_thumbnail(self, rel: str) -> str:
        """Small JPEG for the UI; returns its path relative to thumbs/."""
        thumb_rel = str(PurePosixPath(rel).with_suffix(".jpg"))
        src, dst = self.abs_image(rel), self.abs_thumb(thumb_rel)
        dst.parent.mkdir(parents=True, exist_ok=True)
        with Image.open(src) as img:
            img.thumbnail((self.thumbnail_px, self.thumbnail_px))
            img.convert("RGB").save(dst, "JPEG", quality=80)
        return thumb_rel

    def ai_folder_path(self, rel: str) -> str:
        """A folder (relative to images_dir) as the AI PC must open it."""
        if not self.shared_root:
            return str((self.images_dir / rel).resolve())
        if self.shared_root.startswith("\\\\") or "\\" in self.shared_root:
            return self.shared_root.rstrip("\\") + "\\" + rel.replace("/", "\\")
        return self.shared_root.rstrip("/") + "/" + rel
