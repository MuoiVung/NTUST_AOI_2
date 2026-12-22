"""Log files: <data_dir>/logs/aoi-2026-12-22.log, one per day, old ones deleted by themselves.

Everything of one day in one text file: workflow steps, errors, slow PLC requests, and one line per point and per board
with "TIMING" (milliseconds of every step), to find out later why a board failed or was slow.
"""

from __future__ import annotations

import logging
import re
from datetime import date, datetime, timedelta
from pathlib import Path

DEFAULT_KEEP_DAYS = 90             # changed in Settings
MAX_DAY_BYTES = 200 * 1024 ** 2    # an error that repeats without end must not fill the disk
MAX_TOTAL_BYTES = 1024 ** 3
_NAME = re.compile(r"aoi-(\d{4}-\d{2}-\d{2})\.log")


class DailyLog(logging.Handler):
    def __init__(self, folder: Path, keep_days: int = DEFAULT_KEEP_DAYS):
        super().__init__()
        self.folder, self.keep_days = folder, keep_days
        self.folder.mkdir(parents=True, exist_ok=True)
        self._day: date | None = None
        self._file = None
        self._full = False
        self.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))

    def emit(self, record: logging.LogRecord) -> None:
        try:
            today = date.today()
            if self._file is None or today != self._day:
                self._close_file()
                self._file = open(self.folder / f"aoi-{today}.log", "a", encoding="utf-8")
                self._day, self._full = today, False
                self.clean()
            if self._full:
                return
            self._file.write(self.format(record) + "\n")
            if self._file.tell() > MAX_DAY_BYTES:
                self._full = True
                self._file.write("log of this day is full, nothing more is written until tomorrow\n")
            self._file.flush()
        except Exception:  # never disturb the machine because of a log
            self.handleError(record)

    def set_keep_days(self, days: float) -> None:
        self.keep_days = int(days)
        self.clean()

    def clean(self) -> None:
        """Delete the files that are too old (by the date in the name), then the oldest ones above MAX_TOTAL_BYTES.
        Other files in the folder, and the one of today, are never touched."""
        today = date.today()
        files = []
        for f in self.folder.iterdir():
            m = _NAME.fullmatch(f.name)
            try:
                day = datetime.strptime(m[1], "%Y-%m-%d").date() if m else today
                if day < today:
                    files.append((day, f, f.stat().st_size))
            except (OSError, ValueError):
                continue
        total = 0
        for day, f, size in sorted(files, reverse=True):
            total += size
            if day < today - timedelta(days=self.keep_days) or total > MAX_TOTAL_BYTES:
                try:
                    f.unlink()
                except OSError:  # open in another program: next time
                    pass

    def _close_file(self) -> None:
        if self._file is not None:
            self._file.close()
            self._file = None

    def close(self) -> None:
        with self.lock:
            self._close_file()
        super().close()


def setup(folder: Path) -> DailyLog:
    """Attach the log files to Python logging (once)."""
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    for old in [h for h in root.handlers if isinstance(h, DailyLog)]:
        root.removeHandler(old)
        old.close()
    handler = DailyLog(folder)
    root.addHandler(handler)
    return handler
