"""Wires everything together: config -> devices -> workflow -> API -> UI."""

from __future__ import annotations

import logging
from dataclasses import dataclass, replace
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any

from nicegui import app

from . import simulation
from .admin import Admin
from .api import register_api
from .config import AppConfig, PlcRegisters
from .core.workflow import SETTING_FOV_X, SETTING_FOV_Y, Workflow
from .db import Store
from .devices.camera import make_camera
from .devices.plc import MemoryBus, SlmpBus, make_plc_link
from .integrations.ai_pc import HttpAiPc
from .integrations.shopfloor import HttpShopfloor, SimShopfloor, TypedShopfloor
from .sim.ai_sim import SimAiPc
from .sim.plc_sim import SimPlc
from .storage import ImageStore

PLC_SHOPFLOOR_CAMERA = ("plc", "shopfloor", "camera")
PROJECT_DIR = Path(__file__).resolve().parents[2]


@dataclass
class Context:
    cfg: AppConfig
    store: Store
    images: ImageStore
    workflow: Workflow
    admin: Admin
    sim_plc: SimPlc
    devices: dict[str, tuple[Any, Any]]   # part -> (real, simulated)
    mode: str = "auto"                    # auto | manual
    fixed: frozenset[str] = frozenset()   # --sim: these parts cannot be made real
    fixed_mode: bool = False

    def set_mode(self, mode: str, simulated: frozenset[str]) -> bool:
        """Settings: Auto, or Manual with some parts simulated. False = a board is in work, nothing changed."""
        if self.fixed_mode:
            mode, simulated = "manual", (simulated | self.fixed) - (frozenset(PLC_SHOPFLOOR_CAMERA) - self.fixed)
        wanted = simulated if mode == "manual" else frozenset()
        now = self.workflow.simulated
        changed = {part: self.devices[part][part in wanted] for part in wanted ^ now}
        if not self.workflow.set_devices(wanted, changed) if changed else self.workflow.snapshot().running:
            return False
        self.mode = mode
        simulation.save(self.store, mode, wanted)
        return True


def setup_logging(cfg: AppConfig) -> None:
    log_dir = cfg.data_dir / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    handler = RotatingFileHandler(log_dir / "aoi.log", maxBytes=10 * 1024 * 1024, backupCount=5, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    root.addHandler(handler)


def build(cfg: AppConfig, with_sim_ai: bool = True) -> Context:
    """with_sim_ai=False (--no-sim-ai): simulated machine, real AI PC."""
    cfg.data_dir.mkdir(parents=True, exist_ok=True)
    setup_logging(cfg)
    store = Store(cfg.db_path)
    if store.get_setting(SETTING_FOV_X) is None:
        store.set_setting(SETTING_FOV_X, cfg.default_fov_x_mm)
        store.set_setting(SETTING_FOV_Y, cfg.default_fov_y_mm)
    images = ImageStore(cfg.images_dir, cfg.results_dir, cfg.data_dir / "thumbs", cfg.thumbnail_px)

    # Both kinds of every device exist from the start (nothing connects yet); Settings switches between them.
    # The simulated PLC speaks the app protocol with the default addresses.
    bus = MemoryBus()
    sim_plc_cfg = replace(cfg.plc, protocol="app", registers=PlcRegisters())
    sim_plc = SimPlc(bus, sim_plc_cfg.registers)
    mock_dir = PROJECT_DIR / "mock_images"
    devices = {
        "ai": (HttpAiPc(cfg.ai.base_url, cfg.ai.token_env, cfg.ai.request_timeout_sec), SimAiPc(images)),
        "shopfloor": (HttpShopfloor(cfg.shopfloor.url, cfg.shopfloor.timeout_sec),
                      SimShopfloor() if cfg.sim else TypedShopfloor()),
        "plc": (make_plc_link(SlmpBus(cfg.plc.host, cfg.plc.port, cfg.plc.timeout_sec), cfg.plc),
                make_plc_link(bus, sim_plc_cfg)),
        "camera": ([make_camera(c, mock_dir) for c in cfg.cameras],
                   [make_camera(replace(c, type="sim"), mock_dir) for c in cfg.cameras]),
    }

    fixed: frozenset[str] = frozenset()
    if cfg.sim:
        fixed = frozenset({"plc", "shopfloor"})
        if all(c.type == "sim" for c in cfg.cameras):  # no --real-cameras
            fixed |= {"camera"}
        mode, simulated = simulation.load(store, "manual", "ai")
        simulated = fixed | (simulated & {"ai"} if with_sim_ai else frozenset())
    else:
        mode, simulated = simulation.load(store)

    def pick(part: str) -> Any:
        return devices[part][part in simulated]

    workflow = Workflow(cfg, store, pick("plc"), pick("camera"), pick("shopfloor"), images, pick("ai"),
                        simulated=simulated)
    return Context(cfg, store, images, workflow, Admin(store), sim_plc, devices, mode, fixed, cfg.sim)


def install(ctx: Context) -> None:
    """Register API, media folders, UI pages and lifecycle hooks on the NiceGUI app."""
    from .ui import register_ui  # local import: UI module needs NiceGUI page context

    register_api(app, ctx.cfg, ctx.store, ctx.images, ctx.workflow)
    app.add_media_files("/media/images", ctx.images.images_dir)
    app.add_media_files("/media/results", ctx.images.results_dir)
    for name, folder in (("images", ctx.images.mock_images_dir), ("results", ctx.images.mock_results_dir)):
        folder.mkdir(parents=True, exist_ok=True)
        app.add_media_files(f"/media/mock_{name}", folder)
    app.add_media_files("/media/thumbs", ctx.images.thumbs_dir)
    register_ui(ctx)

    def on_startup() -> None:
        ctx.sim_plc.start()  # idle unless the PLC is simulated
        ctx.workflow.start()

    def on_shutdown() -> None:
        ctx.workflow.shutdown()
        ctx.sim_plc.stop()

    app.on_startup(on_startup)
    app.on_shutdown(on_shutdown)
