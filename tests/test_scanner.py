"""S/N check for scanned and typed numbers. The detection of a scan runs in the browser (SCAN_JS)."""

from __future__ import annotations

import pytest

from aoi.integrations.shopfloor import SimShopfloor
from aoi.scanner import SCAN_JS, SN_AREA, sn_error


@pytest.mark.parametrize("sn", ["1", "20261222001", "0123456789", "9" * 64])
def test_digits_are_a_serial_number(sn):
    assert sn_error(sn) == ""


@pytest.mark.parametrize("sn", ["", "M20261221", "2026-1222", "123 456", "9" * 65, "\u0661\u0662\u0663", "\uff11\uff12", "12_2"])
def test_anything_else_is_refused(sn):
    assert sn_error(sn)


def test_page_and_script_use_the_same_class():
    assert f".{SN_AREA}'" in SCAN_JS


def test_demo_boards_can_be_scanned():
    assert not [sn for sn in SimShopfloor.FIXTURE if sn_error(sn)]
