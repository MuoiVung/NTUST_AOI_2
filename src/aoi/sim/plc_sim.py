"""Simulated PLC running on a MemoryBus, implementing the agreed handshake:

  PC writes S/N, PCB size, FOV, sets START
  PLC computes the capture grid itself (step 6 of the pipeline)
  for each point: STATUS=MOVING -> (move) -> write index/row/col/total, STATUS=CAPTURE_REQUEST
                  wait CAPTURE_DONE=1 from PC -> clear it -> next point
  after the last point: return home -> STATUS=ALL_DONE
"""

from __future__ import annotations

import math
import threading
import time

from ..config import PlcRegisters
from ..devices.plc import (
    STATUS_ALL_DONE,
    STATUS_CAPTURE_REQUEST,
    STATUS_IDLE,
    STATUS_MOVING,
    MemoryBus,
    words_to_dword,
)


def grid_for(length_mm: float, width_mm: float, fov_x_mm: float, fov_y_mm: float) -> tuple[int, int]:
    cols = max(1, math.ceil(length_mm / fov_x_mm))
    rows = max(1, math.ceil(width_mm / fov_y_mm))
    return rows, cols


class SimPlc:
    def __init__(self, bus: MemoryBus, regs: PlcRegisters, move_time_sec: float = 0.15):
        self.bus = bus
        self.r = regs
        self.move_time_sec = move_time_sec
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.last_heartbeat_write = 0.0

    def start(self) -> None:
        self.bus.poke_words(self.r.status, [STATUS_IDLE])
        self._thread = threading.Thread(target=self._run, name="sim-plc", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=2)

    def _dword(self, address: str) -> int:
        lo, hi = self.bus.peek_words(address, 2)
        return words_to_dword(lo, hi)

    def _bit(self, address: str) -> int:
        return self.bus.peek_words(address, 1)[0]

    def _set_status(self, value: int) -> None:
        self.bus.poke_words(self.r.status, [value])

    def _sleep(self, sec: float) -> bool:
        """Sleep; returns False if the run was cancelled (START cleared) or sim stopped."""
        end = time.time() + sec
        while time.time() < end:
            if self._stop.is_set() or not self._bit(self.r.start):
                return False
            time.sleep(0.01)
        return True

    def _run(self) -> None:
        while not self._stop.is_set():
            if not self._bit(self.r.start):
                time.sleep(0.01)
                continue
            self._do_run()

    def _do_run(self) -> None:
        length = self._dword(self.r.pcb_length) / 100
        width = self._dword(self.r.pcb_width) / 100
        fov_x = self._dword(self.r.fov_x) / 100 or 1
        fov_y = self._dword(self.r.fov_y) / 100 or 1
        rows, cols = grid_for(length, width, fov_x, fov_y)
        total = rows * cols
        index = 0
        while index < total:
            self._set_status(STATUS_MOVING)
            if not self._sleep(self.move_time_sec):
                break
            row, col = divmod(index, cols)
            self.bus.poke_words(self.r.point_index, [index])
            self.bus.poke_words(self.r.point_row, [row])
            self.bus.poke_words(self.r.point_col, [col])
            self.bus.poke_words(self.r.point_total, [total])
            self._set_status(STATUS_CAPTURE_REQUEST)
            # wait for the PC to report the capture is done
            while not self._bit(self.r.capture_done):
                if self._stop.is_set() or not self._bit(self.r.start):
                    self._set_status(STATUS_IDLE)
                    return
                time.sleep(0.01)
            self.bus.poke_words(self.r.capture_done, [0])
            index += 1
        else:
            self._set_status(STATUS_MOVING)  # going home
            if self._sleep(self.move_time_sec):
                self._set_status(STATUS_ALL_DONE)
                # stay ALL_DONE until the PC clears START
                while self._bit(self.r.start) and not self._stop.is_set():
                    time.sleep(0.01)
        self._set_status(STATUS_IDLE)
