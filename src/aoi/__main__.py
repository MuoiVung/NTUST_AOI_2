"""Start the AOI app.

    python -m aoi                 real hardware, desktop window
    python -m aoi --sim           simulated PLC / cameras / shopfloor / AI PC
    python -m aoi --browser       no desktop window; open http://<pc>:8080 in a browser
    python -m aoi --sim --no-sim-ai   simulated machine, but a real AI PC / laptop does the AI part
    python -m aoi --sim --real-cameras   simulated PLC / shopfloor / AI, REAL cameras (no PLC needed)
    python -m aoi.camtest         one test picture per camera, saved in the agreed layout (no PLC, no UI)
"""

from __future__ import annotations

import argparse
from pathlib import Path

DEFAULT_CONFIG = Path(__file__).resolve().parents[2] / "config.yaml"


def already_running(port: int) -> bool:
    """True if something (normally another AOI app) already listens on the UI port."""
    import socket
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1", port)) == 0


def tell_user(text: str) -> None:
    """Message box on Windows (pythonw has no console), print elsewhere."""
    try:
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, text, "NTUST AOI", 0x40)  # MB_ICONINFORMATION
    except Exception:  # noqa: BLE001
        print(text)


def main() -> None:
    ap = argparse.ArgumentParser(prog="aoi", description="NTUST AOI inspection app")
    ap.add_argument("--config", default=str(DEFAULT_CONFIG), help="path to config.yaml")
    ap.add_argument("--sim", action="store_true", help="simulate PLC, cameras, shopfloor and AI PC")
    ap.add_argument("--no-sim-ai", action="store_true",
                    help="with --sim: do not start the built-in fake AI PC (use a real AI PC worker)")
    ap.add_argument("--real-cameras", action="store_true",
                    help="with --sim: use the real cameras from config.yaml (PLC, shopfloor, AI stay simulated)")
    ap.add_argument("--browser", action="store_true", help="serve the UI to browsers instead of a desktop window")
    args = ap.parse_args()

    from nicegui import ui

    from .app import build, install
    from .config import load_config

    cfg = load_config(args.config, sim=args.sim, real_cameras=args.real_cameras)
    if already_running(cfg.ui.port):
        # a second copy would fight over the cameras and the PLC's single connection
        tell_user(f"The AOI app is already running (port {cfg.ui.port} is in use).\n\n"
                  f"Use the open window, or open http://127.0.0.1:{cfg.ui.port} in a browser.")
        return
    ctx = build(cfg, with_sim_ai=not args.no_sim_ai)
    install(ctx)

    title = cfg.ui.title + (" [SIMULATION]" if cfg.sim else "")
    if cfg.sim and args.no_sim_ai:
        title += " - waiting for real AI PC"
    common = dict(title=title, host=cfg.ui.host, port=cfg.ui.port, reload=False,
                  show_welcome_message=False, language="en-US")
    if args.browser:
        ui.run(show=False, **common)
    else:
        ui.run(native=True, window_size=tuple(cfg.ui.window_size), fullscreen=cfg.ui.fullscreen, **common)


if __name__ == "__main__":
    main()
