"""Real-PLC handshake (protocol: excel) against in-memory registers, following the ladder step by step."""

from __future__ import annotations

from aoi.config import PlcConfig, PlcRegisters
from aoi.devices.plc import (
    STATUS_ALL_DONE,
    STATUS_CAPTURE_REQUEST,
    STATUS_IDLE,
    STATUS_MOVING,
    ExcelPlcLink,
    MemoryBus,
    serpentine,
)

REGS = PlcRegisters(sn="D4000", pcb_length="D900", pcb_width="D908", fov_x="D990", start="M10",
                    status="D1000", capture_request="M1000", capture_done="M1005",
                    done_count="D922", point_total="D920", grid_x="D906", grid_y="D914", heartbeat="M1500")


def make_link():
    bus = MemoryBus()
    bus.connect()
    link = ExcelPlcLink(bus, PlcConfig(protocol="excel", registers=REGS))
    link.START_PULSE_SEC = 0
    return bus, link


def test_serpentine_rows_alternate_direction():
    assert [serpentine(i, 3) for i in range(1, 7)] == [(0, 0), (0, 1), (0, 2), (1, 2), (1, 1), (1, 0)]


def test_one_board_like_the_ladder():
    bus, link = make_link()
    # leftovers of a previous board must not look like a capture request
    bus.poke_words("D1000", [2]); bus.poke_words("D922", [1]); bus.poke_words("D920", [4]); bus.poke_words("D906", [2])
    link.send_job(250052892, 100, 80, 44, 44)
    assert bus.peek_words("M10", 1) == [0]                      # START was a pulse
    assert bus.peek_words("D4000", 2) == [250052892 & 0xFFFF, 250052892 >> 16]
    assert bus.peek_words("D900", 1) == [0]                     # sizes stay on the HMI (write_sizes false)
    assert link.read_status().status == STATUS_MOVING

    bus.poke_words("D922", [0])                                 # S502: RST D922, D1000 = 2
    bus.poke_words("D1000", [1])                                # S508: D1000 = 1 for 0.1 s
    assert link.read_status().status == STATUS_MOVING           # not yet: wait for M1000
    for point in range(1, 5):
        bus.poke_words("D922", [point]); bus.poke_words("D1000", [2]); bus.poke_words("M1000", [1])
        st = link.read_status()
        assert (st.status, st.point_index, st.total) == (STATUS_CAPTURE_REQUEST, point, 4)
        assert (st.row, st.col) == serpentine(point, 2)
        link.set_capture_done(True)
        assert bus.peek_words("M1005", 1) == [1]
        bus.poke_words("M1000", [0])                            # PLC moves on
        assert link.read_status().status == STATUS_MOVING
    bus.poke_words("D1000", [0])                                # S520: RST D1000
    assert link.read_status().status == STATUS_ALL_DONE
    link.clear_start()
    assert link.read_status().status == STATUS_IDLE


def test_grid_is_read_before_start():
    bus, link = make_link()
    bus.poke_words("D906", [3]); bus.poke_words("D914", [2])
    assert link.read_grid(100, 80, 44, 44) == (3, 2)            # x = columns, y = rows; shopfloor size not used
    assert bus.peek_words("D900", 1) == [0]                     # nothing written to the HMI values
