"""Machine configuration loaded from config.yaml (one file, one place)."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

import yaml


@dataclass
class UiConfig:
    title: str = "NTUST AOI"
    port: int = 8080
    host: str = "0.0.0.0"
    window_size: tuple[int, int] = (1440, 900)
    fullscreen: bool = False


@dataclass
class PlcRegisters:
    sn: str = "D4000"
    pcb_length: str = "D4002"
    pcb_width: str = "D4004"
    fov_x: str = "D4006"
    fov_y: str = "D4008"
    start: str = "M1100"
    status: str = "D1000"
    point_index: str = "D1001"
    point_row: str = "D1002"
    point_col: str = "D1003"
    point_total: str = "D1004"
    capture_done: str = "M1001"
    heartbeat: str = "M1500"


@dataclass
class PlcConfig:
    host: str = "192.168.125.55"
    port: int = 5000
    timeout_sec: float = 3.0
    heartbeat_interval_sec: float = 0.5
    registers: PlcRegisters = field(default_factory=PlcRegisters)
    move_timeout_sec: float = 30.0
    start_timeout_sec: float = 15.0


@dataclass
class CameraConfig:
    id: str
    side: str
    type: str = "sim"


@dataclass
class ShopfloorConfig:
    url: str = ""
    timeout_sec: float = 5.0


@dataclass
class AiConfig:
    shared_images_root: str = ""
    job_timeout_sec: float = 300.0


@dataclass
class AppConfig:
    machine_id: str = "AOI-01"
    data_dir: Path = Path("./data")
    ui: UiConfig = field(default_factory=UiConfig)
    plc: PlcConfig = field(default_factory=PlcConfig)
    cameras: list[CameraConfig] = field(
        default_factory=lambda: [CameraConfig("CAM1", "TOP"), CameraConfig("CAM2", "BOTTOM")]
    )
    thumbnail_px: int = 360
    shopfloor: ShopfloorConfig = field(default_factory=ShopfloorConfig)
    ai: AiConfig = field(default_factory=AiConfig)
    default_fov_x_mm: float = 40.0
    default_fov_y_mm: float = 40.0
    sim: bool = False
    images_root: Optional[Path] = None  # config `images_dir`; None = <data_dir>/images

    @property
    def images_dir(self) -> Path:
        return self.images_root or self.data_dir / "images"

    @property
    def db_path(self) -> Path:
        return self.data_dir / "aoi.db"


def load_config(path: str | Path | None, sim: bool = False) -> AppConfig:
    raw: dict[str, Any] = {}
    base = Path.cwd()
    if path is not None and Path(path).exists():
        raw = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
        base = Path(path).resolve().parent

    cfg = AppConfig(sim=sim)
    cfg.machine_id = raw.get("machine_id", cfg.machine_id)
    data_dir = Path(raw.get("data_dir", "./data"))
    cfg.data_dir = data_dir if data_dir.is_absolute() else (base / data_dir).resolve()
    if raw.get("images_dir"):
        images_dir = Path(os.path.expandvars(str(raw["images_dir"])))  # %USERPROFILE% etc.
        cfg.images_root = images_dir if images_dir.is_absolute() else (base / images_dir).resolve()

    ui = raw.get("ui", {})
    cfg.ui = UiConfig(
        title=ui.get("title", cfg.ui.title),
        port=int(ui.get("port", cfg.ui.port)),
        host=ui.get("host", cfg.ui.host),
        window_size=tuple(ui.get("window_size", cfg.ui.window_size)),  # type: ignore[arg-type]
        fullscreen=bool(ui.get("fullscreen", cfg.ui.fullscreen)),
    )

    plc = raw.get("plc", {})
    regs = PlcRegisters(**{**PlcRegisters().__dict__, **(plc.get("registers") or {})})
    cfg.plc = PlcConfig(
        host=plc.get("host", cfg.plc.host),
        port=int(plc.get("port", cfg.plc.port)),
        timeout_sec=float(plc.get("timeout_sec", cfg.plc.timeout_sec)),
        heartbeat_interval_sec=float(plc.get("heartbeat_interval_sec", cfg.plc.heartbeat_interval_sec)),
        registers=regs,
        move_timeout_sec=float(plc.get("move_timeout_sec", cfg.plc.move_timeout_sec)),
        start_timeout_sec=float(plc.get("start_timeout_sec", cfg.plc.start_timeout_sec)),
    )

    cams = raw.get("cameras")
    if isinstance(cams, list) and cams:
        cfg.cameras = [CameraConfig(c["id"], c["side"].upper(), c.get("type", "sim")) for c in cams]
    elif isinstance(cams, dict):  # tolerate {list: [...], thumbnail_px: ...}
        cfg.cameras = [CameraConfig(c["id"], c["side"].upper(), c.get("type", "sim")) for c in cams.get("list", [])]
    cfg.thumbnail_px = int(raw.get("thumbnail_px", cfg.thumbnail_px))

    sf = raw.get("shopfloor", {})
    cfg.shopfloor = ShopfloorConfig(url=sf.get("url", ""), timeout_sec=float(sf.get("timeout_sec", 5)))

    ai = raw.get("ai", {})
    cfg.ai = AiConfig(
        shared_images_root=ai.get("shared_images_root", ""),
        job_timeout_sec=float(ai.get("job_timeout_sec", 300)),
    )

    defaults = raw.get("defaults", {})
    cfg.default_fov_x_mm = float(defaults.get("fov_x_mm", cfg.default_fov_x_mm))
    cfg.default_fov_y_mm = float(defaults.get("fov_y_mm", cfg.default_fov_y_mm))

    if sim:
        # Simulation never touches real hardware, and keeps its data apart.
        for cam in cfg.cameras:
            cam.type = "sim"
        cfg.data_dir = cfg.data_dir.parent / (cfg.data_dir.name + "_sim")
    return cfg
