"""Shopfloor (MES) lookup: S/N -> M_NO, P_NO, model, PCB size.

Real API: GET <url>?sn=<S/N>, JSON with HasData, Msg, SN, M_NO, P_NO,
SemiModel, PCB_Length, PCB_Width (all strings).
"""

from __future__ import annotations

import json
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any, Protocol


class ShopfloorError(RuntimeError):
    pass


@dataclass(frozen=True)
class ProductInfo:
    sn: str
    m_no: str
    p_no: str  # P/N = product code; names the board folder {P/N}_{S/N}
    model: str
    length_mm: float
    width_mm: float


def parse_response(sn: str, raw: dict[str, Any]) -> ProductInfo:
    if str(raw.get("HasData", "0")) != "1":
        raise ShopfloorError(raw.get("Msg") or f"S/N {sn} not found in shopfloor")
    try:
        length = float(raw.get("PCB_Length", ""))
        width = float(raw.get("PCB_Width", ""))
    except ValueError as exc:
        raise ShopfloorError(f"Invalid PCB size from shopfloor: {raw}") from exc
    return ProductInfo(
        sn=str(raw.get("SN") or sn),
        m_no=str(raw.get("M_NO", "")),
        p_no=str(raw.get("P_NO", "")),  # TODO confirm: the shopfloor field holding the product code
        model=str(raw.get("SemiModel", "")),
        length_mm=length,
        width_mm=width,
    )


class Shopfloor(Protocol):
    def lookup(self, sn: str) -> ProductInfo: ...
    def ping(self) -> bool: ...


class HttpShopfloor:
    def __init__(self, url: str, timeout_sec: float = 5.0):
        self.url, self.timeout_sec = url, timeout_sec

    def lookup(self, sn: str) -> ProductInfo:
        if not self.url:
            raise ShopfloorError("Shopfloor URL is not configured")
        full = f"{self.url}?{urllib.parse.urlencode({'sn': sn})}"
        try:
            with urllib.request.urlopen(full, timeout=self.timeout_sec) as resp:
                raw = json.loads(resp.read().decode("utf-8"))
        except Exception as exc:  # network, HTTP, JSON
            raise ShopfloorError(f"Shopfloor request failed: {exc}") from exc
        return parse_response(sn, raw)

    def ping(self) -> bool:
        if not self.url:
            return False
        try:
            parts = urllib.parse.urlsplit(self.url)
            with urllib.request.urlopen(f"{parts.scheme}://{parts.netloc}/", timeout=1.5):
                return True
        except urllib.error.HTTPError:
            return True  # server answered
        except Exception:
            return False


class TypedShopfloor:
    """Simulated shopfloor of the real app (Manual or Auto): the operator types P/N and board size, nothing is invented.
    boards (config.yaml, simulated_boards): S/Ns it knows, S/N -> P/N, length, width."""

    def __init__(self, boards: dict[str, tuple[str, float, float]] | None = None):
        self.boards = boards or {}

    def lookup(self, sn: str) -> ProductInfo:
        if sn in self.boards:
            p_no, length, width = self.boards[sn]
            return ProductInfo(sn=sn, m_no="SIMULATED", p_no=p_no, model="", length_mm=length, width_mm=width)
        raise ShopfloorError("simulated: type P/N, length and width")

    def ping(self) -> bool:
        return True


class SimShopfloor:
    """Same rules as the old shopfloor simulator."""

    FIXTURE = {
        "26602074": ("MO-DEMO-001", "PO-DEMO-001", "DUO-AOI-DEMO-BOARD", 84, 55),
        "26602080": ("MO-DEMO-002", "PO-DEMO-002", "DEMO-BOARD-A", 120, 80),
        "250052824": ("MO-DEMO-24", "PO-DEMO-24", "LARGE-BOARD-24-IMAGES", 160, 120),
    }

    def lookup(self, sn: str) -> ProductInfo:
        sn = sn.strip()
        if sn in self.FIXTURE:
            m_no, p_no, model, length, width = self.FIXTURE[sn]
            raw = {"HasData": "1", "SN": sn, "M_NO": m_no, "P_NO": p_no, "SemiModel": model,
                   "PCB_Length": str(length), "PCB_Width": str(width)}
        elif len(sn) == 9 and sn.isdigit():
            raw = {"HasData": "1", "SN": sn, "M_NO": f"MO-TEST-00{int(sn) % 3 + 1}", "P_NO": "PO-AUTO-GEN",
                   "SemiModel": "AUTO_BOARD", "PCB_Length": "84", "PCB_Width": "60"}
        else:
            raw = {"HasData": "0", "Msg": "查無此序號資料"}
        return parse_response(sn, raw)

    def ping(self) -> bool:
        return True
