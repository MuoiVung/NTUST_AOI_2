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

import socket
import struct
import threading
from dataclasses import dataclass
from typing import Iterable, Protocol

from ..config import PlcConfig, PlcRegisters

DEVICE_CODES = {"D": 0xA8, "M": 0x90}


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

    def connect(self) -> None:
        self.close()
        self._sock = socket.create_connection((self.host, self.port), timeout=self.timeout_sec)
        self._sock.settimeout(self.timeout_sec)

    def close(self) -> None:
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


class PlcLink:
    """PC side of the PC <-> PLC handshake. Use from ONE thread only."""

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

    def heartbeat(self) -> None:
        self.bus.write_bits(self.r.heartbeat, [0])

    def send_job(self, sn_numeric: int, length_mm: float, width_mm: float, fov_x_mm: float, fov_y_mm: float) -> None:
        """Step 5 of the pipeline: PCB size + FOV + S/N, then raise the start bit."""
        self.bus.write_bits(self.r.capture_done, [0])
        self._write_dword(self.r.sn, sn_numeric)
        self._write_dword(self.r.pcb_length, mm_to_counts(length_mm))
        self._write_dword(self.r.pcb_width, mm_to_counts(width_mm))
        self._write_dword(self.r.fov_x, mm_to_counts(fov_x_mm))
        self._write_dword(self.r.fov_y, mm_to_counts(fov_y_mm))
        self.bus.write_bits(self.r.start, [1])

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
