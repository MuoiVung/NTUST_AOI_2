"""Yes/No question when the desktop window is closed while a board is not finished.

NiceGUI runs the window in its own process and does not pass on the "closing" event, so this small
hook is started inside that process (app.native.start_args["func"], see __main__.py). It asks the app
over HTTP whether a board is running; no board, or no answer = close without a question.
"""

from __future__ import annotations

import json
from urllib.request import ProxyHandler, build_opener

TITLE = "NTUST AOI"
QUESTION = ("A board is still being inspected (no result from the AI PC yet).\n\n"
            "Close the app anyway? The AI PC is stopped, this board gets no result and its photos are deleted.")


def board_running(port: int) -> bool:
    try:
        with build_opener(ProxyHandler({})).open(f"http://127.0.0.1:{port}/api/status", timeout=2) as resp:
            return bool(json.load(resp).get("running"))
    except (OSError, ValueError):
        return False


def ask_yes_no(text: str) -> bool:
    import ctypes
    # MB_YESNO | MB_ICONWARNING | MB_DEFBUTTON2 (No) | MB_TOPMOST ; IDYES = 6
    return ctypes.windll.user32.MessageBoxW(None, text, TITLE, 0x4 | 0x30 | 0x100 | 0x40000) == 6


def may_close(port: int) -> bool:
    return not board_running(port) or ask_yes_no(QUESTION)


def install(port: int) -> None:
    """Runs in the window process."""
    import webview

    webview.windows[0].events.closing += lambda: may_close(port)  # False = keep the window open
