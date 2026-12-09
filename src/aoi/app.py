"""Wires everything together: config -> devices -> workflow -> API -> UI."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from logging.handlers import RotatingFileHandler
from pathlib import Path

from nicegui import app

from .api import AiPresence, register_api
from .config import AppConfig
from .core.workflow import SETTING_FOV_X, SETTING_FOV_Y, Workflow
from .db import Store
from .devices.camera import make_camera
from .devices.plc import MemoryBus, PlcLink, SlmpBus
from .integrations.shopfloor import HttpShopfloor, SimShopfloor
from .sim.ai_sim import SimAiWorker
from .sim.plc_sim import SimPlc
from .storage import ImageStore

PROJECT_DIR = Path(__file__).resolve().parents[2]


@dataclass
class Context:
    cfg: AppConfig
    store: Store
    images: ImageStore
    workflow: Workflow
    presence: AiPresence
    sim_plc: SimPlc | None = None
    sim_ai: SimAiWorker | None = None


def setup_logging(cfg: AppConfig) -> None:
    log_dir = cfg.data_dir / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    handler = RotatingFileHandler(log_dir / "aoi.log", maxBytes=10 * 1024 * 1024, backupCount=5, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    root.addHandler(handler)


def build(cfg: AppConfig, with_sim_ai: bool = True) -> Context:
    """with_sim_ai=False (--no-sim-ai): simulated machine, real AI PC worker."""
    cfg.data_dir.mkdir(parents=True, exist_ok=True)
    setup_logging(cfg)
    store = Store(cfg.db_path)
    if store.get_setting(SETTING_FOV_X) is None:
        store.set_setting(SETTING_FOV_X, cfg.default_fov_x_mm)
        store.set_setting(SETTING_FOV_Y, cfg.default_fov_y_mm)
    images = ImageStore(cfg.images_dir, cfg.data_dir / "thumbs", cfg.ai.shared_images_root, cfg.thumbnail_px)

    sim_plc = sim_ai = None
    if cfg.sim:
        bus = MemoryBus()
        sim_plc = SimPlc(bus, cfg.plc.registers)
        shopfloor = SimShopfloor()
        if with_sim_ai:
            sim_ai = SimAiWorker(f"http://127.0.0.1:{cfg.ui.port}", images.shared_root, images.images_dir)
    else:
        bus = SlmpBus(cfg.plc.host, cfg.plc.port, cfg.plc.timeout_sec)
        shopfloor = HttpShopfloor(cfg.shopfloor.url, cfg.shopfloor.timeout_sec)

    mock_dir = PROJECT_DIR / "mock_images"
    cameras = [make_camera(c, mock_dir) for c in cfg.cameras]
    workflow = Workflow(cfg, store, PlcLink(bus, cfg.plc), cameras, shopfloor, images)
    return Context(cfg, store, images, workflow, AiPresence(), sim_plc, sim_ai)


def install(ctx: Context) -> None:
    """Register API, media folders, UI pages and lifecycle hooks on the NiceGUI app."""
    from .ui import register_ui  # local import: UI module needs NiceGUI page context

    register_api(app, ctx.cfg, ctx.store, ctx.images, ctx.workflow, ctx.presence)
    app.add_media_files("/media/images", ctx.images.images_dir)
    app.add_media_files("/media/thumbs", ctx.images.thumbs_dir)
    register_ui(ctx)

    def on_startup() -> None:
        if ctx.sim_plc:
            ctx.sim_plc.start()
        ctx.workflow.start()
        if ctx.sim_ai:
            ctx.sim_ai.start()

    def on_shutdown() -> None:
        if ctx.sim_ai:
            ctx.sim_ai.stop()
        ctx.workflow.shutdown()
        if ctx.sim_plc:
            ctx.sim_plc.stop()

    app.on_startup(on_startup)
    app.on_shutdown(on_shutdown)
