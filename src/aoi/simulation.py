"""Auto / Manual: which parts of the machine are real and which are simulated.

Auto   = production: a scan starts the board. Everything is real, only the shopfloor may be simulated (to try the
         whole line before the shopfloor is connected).
Manual = trying things out: an admin chooses in Settings which parts are simulated.
--sim  = PLC, shopfloor (and cameras, unless --real-cameras) are always simulated, own data folder.
"""

from __future__ import annotations

from collections.abc import Iterable

from .db import Store

PARTS = {"ai": "AI PC", "shopfloor": "shopfloor", "plc": "PLC", "camera": "camera"}
AUTO_PARTS = frozenset({"shopfloor"})  # may be simulated in Auto too; photos and verdicts are always real there
SETTING_RUN_MODE = "run_mode"      # auto | manual
SETTING_SIMULATED = "simulated"    # "ai,plc"


def allowed(mode: str, simulated: Iterable[str]) -> frozenset[str]:
    return frozenset(simulated) & (AUTO_PARTS if mode == "auto" else frozenset(PARTS))


def names(simulated: Iterable[str]) -> str:
    """For people: "AI PC, camera"."""
    return ", ".join(text for part, text in PARTS.items() if part in simulated)


def fov_goes_to_plc(before: Iterable[str], after: Iterable[str], changed: bool, plc_fov: float | None) -> bool:
    """Save was pressed: send the FOV? Only to a real PLC, and not just because the simulation was switched:
    the FOV was changed, or the operator could see on the screen that this real PLC has another one."""
    if "plc" in after:
        return False
    return changed or ("plc" not in before and plc_fov is not None)


def load(store: Store, default_mode: str = "auto", default: str = "") -> tuple[str, frozenset[str]]:
    mode = store.get_setting(SETTING_RUN_MODE)
    if mode is None and store.get_setting("mock_ai") == "1":  # switch of the version before
        return "manual", frozenset({"ai"})
    if mode is None:
        mode = default_mode
    chosen = (store.get_setting(SETTING_SIMULATED, default) or "").split(",")
    return mode, allowed(mode, chosen)


def save(store: Store, mode: str, simulated: Iterable[str]) -> None:
    store.set_setting(SETTING_RUN_MODE, mode)
    store.set_setting(SETTING_SIMULATED, ",".join(p for p in PARTS if p in allowed(mode, simulated)))
