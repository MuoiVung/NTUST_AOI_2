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
    capture_request: str = "M1000"  # protocol excel: PLC -> PC, ON = at the point, take the pictures
    done_count: str = "D922"   # protocol excel: number of the current / last point
    grid_x: str = "D906"       # protocol excel: points per row (X) = columns
    grid_y: str = "D914"       # protocol excel: points per column (Y) = rows
    link_status: str = ""      # protocol excel: D1800, PLC's view of the link: 1 OK, 2 heartbeat timeout


@dataclass
class PlcConfig:
    host: str = "192.168.125.55"
    port: int = 5000
    timeout_sec: float = 3.0
    heartbeat_interval_sec: float = 0.5
    registers: PlcRegisters = field(default_factory=PlcRegisters)
    move_timeout_sec: float = 30.0
    start_timeout_sec: float = 15.0
    protocol: str = "app"      # app (simulator / original design) | excel (real PLC, PLC_Register_Map.xlsx)
    write_sizes: bool = False  # protocol excel: also write board size / FOV (else set on the HMI)


@dataclass
class CameraConfig:
    id: str
    side: str
    type: str = "sim"         # sim | ids
    serial: str = ""          # ids: serial number or camera name (DeviceUserID); empty = use `side`
    user_set: str = ""        # ids: UserSet to load at open (e.g. UserSet0); empty = keep camera settings
    settings_file: str = ""   # ids: camera settings file (.cset) loaded at every open; empty = none
    timeout_ms: int = 3000    # ids: max wait for one frame
    # On the SCREEN only (how the camera is mounted against the machine's X axis); files are never changed
    view_rotate: int = 0      # 0 | 90 | 180 | 270 degrees clockwise
    view_flip_rows: bool = False  # row 1 at the bottom of the grid


def _camera(c: dict[str, Any], base: Path = Path(".")) -> CameraConfig:
    settings = str(c.get("settings_file") or "")
    if settings and not Path(settings).is_absolute():
        settings = str((base / settings).resolve())  # relative to config.yaml
    return CameraConfig(
        id=c["id"], side=c["side"].upper(), type=c.get("type", "sim"),
        serial=str(c.get("serial") or ""), user_set=str(c.get("user_set") or ""),
        timeout_ms=int(c.get("timeout_ms", 3000)), settings_file=settings,
        view_rotate=int(c.get("view_rotate", 0)) % 360,
        view_flip_rows=bool(c.get("view_flip_rows", False)),
    )


@dataclass
class ShopfloorConfig:
    url: str = ""
    timeout_sec: float = 5.0
    simulated_boards: dict[str, tuple[str, float, float]] = field(default_factory=dict)  # S/N -> P/N, length, width


@dataclass
class AiConfig:
    base_url: str = "http://192.168.50.2:8765"
    token_env: str = "AOI_API_TOKEN"     # NAME of the environment variable that holds the token
    barcode_mode: str = "scan"           # test = no S/N sent, only for commissioning with the AI team
    request_timeout_sec: float = 10.0
    ready_timeout_sec: float = 120.0     # each of: stopped, started, S/N received
    result_timeout_sec: float = 120.0    # after the last photo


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
    min_free_gb: float = 50.0            # red disk warning on the screen below this
    keep_photos_boards: Optional[int] = None  # original photos of the newest n boards; None = never delete
    shopfloor: ShopfloorConfig = field(default_factory=ShopfloorConfig)
    ai: AiConfig = field(default_factory=AiConfig)
    default_fov_x_mm: float = 40.0
    default_fov_y_mm: float = 40.0
    sim: bool = False
    images_root: Optional[Path] = None  # config `images_dir`; None = <data_dir>/images
    results_root: Optional[Path] = None  # config `results_dir`; None = <data_dir>/done

    @property
    def images_dir(self) -> Path:
        return self.images_root or self.data_dir / "images"

    @property
    def results_dir(self) -> Path:
        return self.results_root or self.data_dir / "done"

    @property
    def db_path(self) -> Path:
        return self.data_dir / "aoi.db"


def load_config(path: str | Path | None, sim: bool = False, real_cameras: bool = False) -> AppConfig:
    """sim: simulate PLC / shopfloor / AI, and the cameras too unless real_cameras."""
    raw: dict[str, Any] = {}
    base = Path.cwd()
    if path is not None and Path(path).exists():
        raw = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
        base = Path(path).resolve().parent

    cfg = AppConfig(sim=sim)
    cfg.machine_id = raw.get("machine_id", cfg.machine_id)
    data_dir = Path(raw.get("data_dir", "./data"))
    cfg.data_dir = data_dir if data_dir.is_absolute() else (base / data_dir).resolve()

    def folder(key: str) -> Path | None:
        if not raw.get(key):
            return None
        path = Path(os.path.expandvars(str(raw[key])))  # %USERPROFILE% etc.
        return path if path.is_absolute() else (base / path).resolve()

    cfg.images_root, cfg.results_root = folder("images_dir"), folder("results_dir")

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
        protocol=str(plc.get("protocol", cfg.plc.protocol)),
        write_sizes=bool(plc.get("write_sizes", cfg.plc.write_sizes)),
    )

    cams = raw.get("cameras")
    if isinstance(cams, list) and cams:
        cfg.cameras = [_camera(c, base) for c in cams]
    elif isinstance(cams, dict):  # tolerate {list: [...], thumbnail_px: ...}
        cfg.cameras = [_camera(c, base) for c in cams.get("list", [])]
    cfg.min_free_gb = float(raw.get("min_free_gb", cfg.min_free_gb))
    keep = raw.get("keep_photos_boards", "all")
    if keep != "all":
        if type(keep) is not int or keep < 0:  # a typing error must not delete photos
            raise ValueError(f"config.yaml: keep_photos_boards must be 0, 1, 2 ... or all, not {keep!r}")
        cfg.keep_photos_boards = keep
    cfg.thumbnail_px = int(raw.get("thumbnail_px", cfg.thumbnail_px))

    sf = raw.get("shopfloor", {})
    cfg.shopfloor = ShopfloorConfig(url=sf.get("url", ""), timeout_sec=float(sf.get("timeout_sec", 5)))
    for sn, board in (sf.get("simulated_boards") or {}).items():
        if not isinstance(sn, str):  # YAML would change 0123 into 83
            raise ValueError(f"config.yaml: simulated_boards: put the S/N {sn} in quotes")
        try:
            cfg.shopfloor.simulated_boards[sn] = (str(board["pn"]), float(board["length"]), float(board["width"]))
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError(f"config.yaml: simulated_boards: {sn} needs pn, length and width") from exc

    ai = raw.get("ai", {})
    cfg.ai = AiConfig(
        base_url=str(ai.get("base_url", cfg.ai.base_url)),
        token_env=str(ai.get("token_env", cfg.ai.token_env)),
        barcode_mode=str(ai.get("barcode_mode", cfg.ai.barcode_mode)),
        request_timeout_sec=float(ai.get("request_timeout_sec", cfg.ai.request_timeout_sec)),
        ready_timeout_sec=float(ai.get("ready_timeout_sec", cfg.ai.ready_timeout_sec)),
        result_timeout_sec=float(ai.get("result_timeout_sec", cfg.ai.result_timeout_sec)),
    )

    defaults = raw.get("defaults", {})
    cfg.default_fov_x_mm = float(defaults.get("fov_x_mm", cfg.default_fov_x_mm))
    cfg.default_fov_y_mm = float(defaults.get("fov_y_mm", cfg.default_fov_y_mm))

    if sim:
        # Simulation keeps its data apart; cameras are simulated too unless --real-cameras.
        # The simulated PLC speaks the app protocol with the default addresses.
        cfg.plc.protocol = "app"
        cfg.plc.registers = PlcRegisters()
        if not real_cameras:
            for cam in cfg.cameras:
                cam.type = "sim"
        cfg.data_dir = cfg.data_dir.parent / (cfg.data_dir.name + "_sim")
    return cfg
