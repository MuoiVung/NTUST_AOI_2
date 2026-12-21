"""HTTP client of the AI PC (the AI team's "windows_ipc" v3 API). Standard library only.

The AI PC reads the photos from the shared folder by itself; HTTP only carries commands:
  stop                     end the session (also cancels a board that is still being inspected)
  start(P/N, x, y, mode)   once per P/N; x = columns, y = rows per side; mode = scan | test
  scan(S/N)                once per board, mode scan only; returns the inspection ID: {S/N}, for the same
                           board again {S/N}_2, _3 ...; accepted != active: wait until status() shows it
  status                   state (idle, starting, waiting, inspecting, training, error), ready, serial ...

sim/ai_sim.py implements the same four methods. Only core/workflow.py calls start / scan / stop.
The token comes from an environment variable. Never write it in code, config, logs or git.
"""

from __future__ import annotations

import json
import os
from typing import Any, Protocol
from urllib.error import HTTPError
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

BARCODE_MODES = ("scan", "test")

CODE_TEXT = {
    400: "wrong parameters",
    401: "wrong token",
    404: "P/N not known by the AI PC (or wrong API address)",
    409: "refused: wrong state, S/N still in work, or x/y differ from the AI PC",
    429: "scan queue full",
    503: "AI service not available",
}


class AiPcError(RuntimeError):
    """code = HTTP status, 0 = no answer from the AI PC."""

    def __init__(self, code: int, detail: str = ""):
        self.code = code
        text = f"error {code} - {CODE_TEXT.get(code, 'unexpected answer')}" if code else "not reachable"
        super().__init__(f"AI PC {text}" + (f" [{detail}]" if detail else ""))


class AiPc(Protocol):
    def status(self) -> dict[str, Any]: ...
    def start(self, part_number: str, x: int, y: int, barcode_mode: str) -> None: ...
    def scan(self, serial: str) -> dict[str, Any]: ...
    def stop(self, timeout_sec: float | None = None) -> None: ...


class _NoRedirect(HTTPRedirectHandler):
    """Never follow a redirect: it would send the token to another address."""

    def redirect_request(self, *args):  # noqa: ANN002, ANN201
        return None


class HttpAiPc:
    def __init__(self, base_url: str, token_env: str = "AOI_API_TOKEN", timeout_sec: float = 10.0):
        self.url = base_url.rstrip("/") + "/v1/"
        self.token_env = token_env
        self.timeout_sec = timeout_sec
        self._http = build_opener(ProxyHandler({}), _NoRedirect())

    def _request(self, action: str, body: dict | None = None, timeout_sec: float | None = None) -> dict[str, Any]:
        token = os.environ.get(self.token_env, "").strip()
        if not token:
            raise AiPcError(0, f"environment variable {self.token_env} is not set on this PC")
        req = Request(self.url + action, headers={"Authorization": f"Bearer {token}"})
        if body is not None:
            req.add_header("Content-Type", "application/json")
            req.data = json.dumps(body).encode("utf-8")
        try:
            with self._http.open(req, timeout=timeout_sec or self.timeout_sec) as resp:
                data = json.load(resp)
        except HTTPError as exc:
            with exc:
                detail = exc.read(500).decode("utf-8", errors="replace").strip()
            raise AiPcError(exc.code, detail) from exc
        except (OSError, ValueError) as exc:  # URLError and timeouts are OSError, bad JSON is ValueError
            raise AiPcError(0, str(exc)) from exc
        return data if isinstance(data, dict) else {}

    def status(self) -> dict[str, Any]:
        return self._request("status")

    def start(self, part_number: str, x: int, y: int, barcode_mode: str) -> None:
        self._request("start", {"part_number": part_number, "x": x, "y": y, "barcode_mode": barcode_mode})

    def scan(self, serial: str) -> dict[str, Any]:
        return self._request("scan", {"serial": serial})

    def stop(self, timeout_sec: float | None = None) -> None:
        self._request("stop", {}, timeout_sec)
