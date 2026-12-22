"""PLC communication.

Layers:
  RegisterBus  - read/write D words and M bits (SlmpBus = real FX5U over SLMP 3E
                 binary TCP, MemoryBus = in-process registers for simulation)
  PlcLink      - the PC <-> PLC handshake of the inspection pipeline, written
                 once against RegisterBus so simulation and real hardware run
                 the same code.

The register addresses come from config.yaml (plc.registers).
"""

from __future__ import annotations

import logging
import math
import socket
import struct
import threading
import time
from dataclasses import dataclass
from typing import Iterable, Protocol

from ..config import PlcConfig, PlcRegisters

DEVICE_CODES = {"D": 0xA8, "M": 0x90}
SLOW_REQUEST_SEC = 0.2   # normally a few ms; slower ones go to the log: network trouble

log = logging.getLogger("aoi.plc")


class PlcError(RuntimeError):
    pass


def parse_device(address: str) -> tuple[str, int]:
    address = address.strip().upper()
    prefix, number = address[:1], address[1:]
    if prefix not in DEVICE_CODES or not number.isdigit():
        raise ValueError(f"Unsupported PLC address: {address!r} (use D<n> or M<n>)")
    return prefix, int(number)


def dword_to_words(value: int) -> list[int]:
    value = int(value) & 0xFFFFFFFF
    return [value & 0xFFFF, (value >> 16) & 0xFFFF]


def words_to_dword(low: int, high: int) -> int:
    return ((high & 0xFFFF) << 16) | (low & 0xFFFF)


class RegisterBus(Protocol):
    def connect(self) -> None: ...
    def close(self) -> None: ...
    def read_words(self, head: str, count: int) -> list[int]: ...
    def write_words(self, head: str, values: Iterable[int]) -> None: ...
    def read_bits(self, head: str, count: int) -> list[int]: ...
    def write_bits(self, head: str, values: Iterable[int]) -> None: ...


# ---------------------------------------------------------------------------
# Real PLC: SLMP 3E binary over TCP
# ---------------------------------------------------------------------------
class SlmpBus:
    """Minimal SLMP (MC protocol) 3E binary client for D words and M bits."""

    def __init__(self, host: str, port: int, timeout_sec: float = 3.0):
        self.host, self.port, self.timeout_sec = host, port, timeout_sec
        self._sock: socket.socket | None = None
        # One request at a time on the socket: the workflow thread and the heartbeat thread share it.
        self._lock = threading.RLock()

    def connect(self) -> None:
        with self._lock:
            self.close()
            self._sock = socket.create_connection((self.host, self.port), timeout=self.timeout_sec)
            self._sock.settimeout(self.timeout_sec)

    def close(self) -> None:
        with self._lock:
            if self._sock is not None:
                try:
                    self._sock.close()
                finally:
                    self._sock = None

    def _recv_exact(self, count: int) -> bytes:
        assert self._sock is not None
        buf = bytearray()
        while len(buf) < count:
            chunk = self._sock.recv(count - len(buf))
            if not chunk:
                raise PlcError("PLC closed the connection")
            buf += chunk
        return bytes(buf)

    def _request(self, command: int, subcommand: int, payload: bytes) -> bytes:
        t0 = time.perf_counter()
        try:
            with self._lock:
                return self._request_locked(command, subcommand, payload)
        finally:
            sec = time.perf_counter() - t0
            if sec > SLOW_REQUEST_SEC:
                device = {v: k for k, v in DEVICE_CODES.items()}.get(payload[3], "?")
                log.warning("slow PLC %s %s%d: %.0f ms", "write" if command == 0x1401 else "read", device,
                            int.from_bytes(payload[:3], "little"), sec * 1000)

    def _request_locked(self, command: int, subcommand: int, payload: bytes) -> bytes:
        if self._sock is None:
            raise PlcError("PLC not connected")
        body = struct.pack("<HHH", 0x0010, command, subcommand) + payload
        header = b"\x50\x00\x00\xFF\xFF\x03\x00" + struct.pack("<H", len(body))
        try:
            self._sock.sendall(header + body)
            resp_header = self._recv_exact(9)
            if resp_header[:2] != b"\xD0\x00":
                raise PlcError(f"Unexpected SLMP response header {resp_header.hex(' ')}")
            data = self._recv_exact(struct.unpack("<H", resp_header[7:9])[0])
        except OSError as exc:
            self.close()
            raise PlcError(f"PLC communication failed: {exc}") from exc
        end_code = struct.unpack("<H", data[:2])[0]
        if end_code != 0:
            raise PlcError(f"PLC returned end code 0x{end_code:04X}")
        return data[2:]

    @staticmethod
    def _head(head: str, count: int) -> bytes:
        prefix, number = parse_device(head)
        return number.to_bytes(3, "little") + bytes([DEVICE_CODES[prefix]]) + struct.pack("<H", count)

    def read_words(self, head: str, count: int) -> list[int]:
        data = self._request(0x0401, 0x0000, self._head(head, count))
        return list(struct.unpack("<" + "H" * count, data[: count * 2]))

    def write_words(self, head: str, values: Iterable[int]) -> None:
        words = [int(v) & 0xFFFF for v in values]
        payload = self._head(head, len(words)) + struct.pack("<" + "H" * len(words), *words)
        self._request(0x1401, 0x0000, payload)

    def read_bits(self, head: str, count: int) -> list[int]:
        data = self._request(0x0401, 0x0001, self._head(head, count))
        bits: list[int] = []
        for byte in data:
            bits += [(byte >> 4) & 1, byte & 1]
        return bits[:count]

    def write_bits(self, head: str, values: Iterable[int]) -> None:
        bits = [int(v) & 1 for v in values]
        packed = bytes(
            ((bits[i] << 4) | (bits[i + 1] if i + 1 < len(bits) else 0)) for i in range(0, len(bits), 2)
        )
        self._request(0x1401, 0x0001, self._head(head, len(bits)) + packed)


# ---------------------------------------------------------------------------
# Simulation: registers in memory
# ---------------------------------------------------------------------------
class MemoryBus:
    """In-process register memory shared by PlcLink and the PLC simulator."""

    def __init__(self) -> None:
        self._d: dict[int, int] = {}
        self._m: dict[int, int] = {}
        self._lock = threading.Lock()
        self.connected = False
        self.fail_next_connect = False  # tests can simulate an unreachable PLC

    def connect(self) -> None:
        if self.fail_next_connect:
            self.fail_next_connect = False
            raise PlcError("simulated connection failure")
        self.connected = True

    def close(self) -> None:
        self.connected = False

    def _check(self) -> None:
        if not self.connected:
            raise PlcError("PLC not connected")

    def _store(self, head: str) -> tuple[dict[int, int], int]:
        prefix, number = parse_device(head)
        return (self._d if prefix == "D" else self._m), number

    def read_words(self, head: str, count: int) -> list[int]:
        self._check()
        return self.peek_words(head, count)

    def write_words(self, head: str, values: Iterable[int]) -> None:
        self._check()
        self.poke_words(head, values)

    def read_bits(self, head: str, count: int) -> list[int]:
        self._check()
        return self.peek_words(head, count)

    def write_bits(self, head: str, values: Iterable[int]) -> None:
        self._check()
        self.poke_words(head, [int(v) & 1 for v in values])

    # Direct access for the simulator (works even when "disconnected").
    def peek_words(self, head: str, count: int) -> list[int]:
        store, start = self._store(head)
        with self._lock:
            return [store.get(start + i, 0) for i in range(count)]

    def poke_words(self, head: str, values: Iterable[int]) -> None:
        store, start = self._store(head)
        with self._lock:
            for i, v in enumerate(values):
                store[start + i] = int(v) & 0xFFFF


# ---------------------------------------------------------------------------
# Pipeline handshake
# ---------------------------------------------------------------------------
STATUS_IDLE = 0
STATUS_CAPTURE_REQUEST = 1
STATUS_MOVING = 2
STATUS_ALL_DONE = 3


@dataclass(frozen=True)
class PlcStatus:
    status: int
    point_index: int
    row: int
    col: int
    total: int


def mm_to_counts(mm: float) -> int:
    """PLC receives lengths as integers in 0.01 mm."""
    return int(round(mm * 100))


def grid_for(length_mm: float, width_mm: float, fov_x_mm: float, fov_y_mm: float) -> tuple[int, int]:
    """(columns, rows) of the capture grid."""
    return max(1, math.ceil(length_mm / fov_x_mm)), max(1, math.ceil(width_mm / fov_y_mm))


class PlcLink:
    """PC side of the PC <-> PLC handshake. Use from ONE thread only."""

    first_point = 0  # point_index of the first point of a board

    def __init__(self, bus: RegisterBus, cfg: PlcConfig):
        self.bus = bus
        self.cfg = cfg
        self.r: PlcRegisters = cfg.registers
        self.connected = False

    def connect(self) -> None:
        self.bus.connect()
        self.connected = True

    def close(self) -> None:
        self.connected = False
        try:
            self.bus.close()
        except Exception:
            pass

    def _write_dword(self, address: str, value: int) -> None:
        self.bus.write_words(address, dword_to_words(value))

    def heartbeat(self) -> int | None:
        """Clear the heartbeat bit; return the PLC's link status (D1800) if configured."""
        self.bus.write_bits(self.r.heartbeat, [0])
        if self.r.link_status:
            return self.bus.read_words(self.r.link_status, 1)[0]
        return None

    def send_job(self, sn_numeric: int, length_mm: float, width_mm: float, fov_x_mm: float, fov_y_mm: float) -> None:
        """Step 5 of the pipeline: PCB size + FOV + S/N, then raise the start bit."""
        self.bus.write_bits(self.r.capture_done, [0])
        self._write_dword(self.r.sn, sn_numeric)
        self._write_dword(self.r.pcb_length, mm_to_counts(length_mm))
        self._write_dword(self.r.pcb_width, mm_to_counts(width_mm))
        self._write_dword(self.r.fov_x, mm_to_counts(fov_x_mm))
        self._write_dword(self.r.fov_y, mm_to_counts(fov_y_mm))
        self.bus.write_bits(self.r.start, [1])

    def read_grid(self, length_mm: float, width_mm: float, fov_x_mm: float, fov_y_mm: float) -> tuple[int, int]:
        """(x = columns, y = rows) per side, known before START."""
        return grid_for(length_mm, width_mm, fov_x_mm, fov_y_mm)

    def read_fov(self) -> float:
        """FOV X the PLC works with now, mm."""
        return words_to_dword(*self.bus.read_words(self.r.fov_x, 2)) / 100

    def write_fov(self, fov_x_mm: float, fov_y_mm: float) -> None:
        self._write_dword(self.r.fov_x, mm_to_counts(fov_x_mm))
        self._write_dword(self.r.fov_y, mm_to_counts(fov_y_mm))

    def clear_start(self) -> None:
        self.bus.write_bits(self.r.start, [0])

    def read_status(self) -> PlcStatus:
        addrs = [self.r.status, self.r.point_index, self.r.point_row, self.r.point_col, self.r.point_total]
        parsed = [parse_device(a) for a in addrs]
        consecutive = all(p[0] == "D" for p in parsed) and all(
            parsed[i][1] == parsed[0][1] + i for i in range(len(parsed))
        )
        if consecutive:
            values = self.bus.read_words(addrs[0], len(addrs))
        else:
            values = [self.bus.read_words(a, 1)[0] for a in addrs]
        return PlcStatus(*values)

    def set_capture_done(self, value: bool) -> None:
        self.bus.write_bits(self.r.capture_done, [1 if value else 0])

    def get_capture_done(self) -> bool:
        return bool(self.bus.read_bits(self.r.capture_done, 1)[0])


class ExcelPlcLink(PlcLink):
    """Handshake of the real PLC: PLC_Register_Map.xlsx (PLC team) + their ladder of 2026-12-11 16:40.

    One point, as the PLC runs it (SFC step S508):
      D1000 = 1 for 0.1 s  ->  M1000 ON (capture permission), D922 += 1, D1000 = 2
      PLC waits for M1005  ->  0.2 s later it moves to the next point, M1000 goes OFF.
    So "capture now" = M1000 ON; the point number is D922 (already raised).
    The PLC does NOT clear M1005: the app clears it when M1000 goes OFF (workflow does this),
    otherwise the next point would not wait.

    Also hidden here so the workflow does not change:
      - START is a pulse on `start` (M10 in the ladder; not in the Excel yet).
      - Board size is set on the HMI (D900 / D908); written only if plc.write_sizes.
        FOV (D990) comes from the Settings screen, see write_fov() and Workflow._sync_fov().
      - No row / col from the PLC: it walks the grid row by row in a zig-zag along X,
        `grid_x` (D906) points per row -> serpentine().
      - No ALL DONE code: done = D1000 back to 0 with D922 == D920 after at least one point.
    """

    START_PULSE_SEC = 0.3
    first_point = 1

    def __init__(self, bus: RegisterBus, cfg: PlcConfig):
        super().__init__(bus, cfg)
        self.started = False
        self.seen_point = False

    def read_fov(self) -> float:
        return float(self.bus.read_words(self.r.fov_x, 1)[0])

    def write_fov(self, fov_x_mm: float, fov_y_mm: float) -> None:
        """D990: one value for X and Y, 16-bit, whole mm. The ladder sets it to 55 at every PLC power-on."""
        self.bus.write_words(self.r.fov_x, [int(round(fov_x_mm))])
        time.sleep(self.START_PULSE_SEC)  # let the ladder compute the new grid

    def read_grid(self, length_mm: float, width_mm: float, fov_x_mm: float, fov_y_mm: float) -> tuple[int, int]:
        """D906 / D914: the ladder computes them all the time from the board size (HMI) and the FOV."""
        if self.cfg.write_sizes:  # 16-bit, whole mm (ladder uses DIV on D900/D908)
            self.bus.write_words(self.r.pcb_length, [int(round(length_mm))])
            self.bus.write_words(self.r.pcb_width, [int(round(width_mm))])
            time.sleep(self.START_PULSE_SEC)  # let the ladder compute the new grid
        return self.bus.read_words(self.r.grid_x, 1)[0], self.bus.read_words(self.r.grid_y, 1)[0]

    def send_job(self, sn_numeric: int, length_mm: float, width_mm: float, fov_x_mm: float, fov_y_mm: float) -> None:
        self.bus.write_bits(self.r.capture_done, [0])
        self._write_dword(self.r.sn, sn_numeric)
        # START pulse: SLMP writes are served at the end of a PLC scan, so the program sees 1 for >= 1 scan
        self.bus.write_bits(self.r.start, [1])
        time.sleep(self.START_PULSE_SEC)
        self.bus.write_bits(self.r.start, [0])
        self.started = True
        self.seen_point = False

    def clear_start(self) -> None:
        self.bus.write_bits(self.r.start, [0])
        self.started = False

    def read_status(self) -> PlcStatus:
        status = self.bus.read_words(self.r.status, 1)[0]
        request = self.bus.read_bits(self.r.capture_request, 1)[0]
        total = self.bus.read_words(self.r.point_total, 1)[0]
        done = self.bus.read_words(self.r.done_count, 1)[0]
        if self.started and request and done > 0:
            self.seen_point = True
            grid_x = self.bus.read_words(self.r.grid_x, 1)[0]
            row, col = serpentine(done, grid_x)
            return PlcStatus(STATUS_CAPTURE_REQUEST, done, row, col, total)
        if self.started and self.seen_point and status == STATUS_IDLE and total and done >= total:
            return PlcStatus(STATUS_ALL_DONE, done, 0, 0, total)
        # PLC busy (moving / between points): never report 1 here, the workflow waits for M1000
        return PlcStatus(STATUS_MOVING if status == STATUS_CAPTURE_REQUEST else status, done, 0, 0, total)


def serpentine(index: int, per_row: int) -> tuple[int, int]:
    """1-based point index -> 0-based (row, col) for a zig-zag walk: row 0 left->right, row 1 right->left ..."""
    per_row = max(1, per_row)
    row, pos = divmod(max(1, index) - 1, per_row)
    return row, (pos if row % 2 == 0 else per_row - 1 - pos)


def make_plc_link(bus: RegisterBus, cfg: PlcConfig) -> PlcLink:
    return ExcelPlcLink(bus, cfg) if cfg.protocol == "excel" else PlcLink(bus, cfg)
