"""Simulated AI PC (used by --sim, and by the "Mock AI PC" switch in the UI): runs the SAME code as the real AI PC, ai_pc_kit/ai_worker.py,
with random defects. Takes jobs over HTTP like the real one, but reads/writes the folders through
this PC's own path instead of the network share.
"""

from __future__ import annotations

import importlib.util
import json
import threading
import urllib.error
import urllib.request
from pathlib import Path
from types import ModuleType

KIT_WORKER = Path(__file__).resolve().parents[3] / "ai_pc_kit" / "ai_worker.py"


def load_kit_worker() -> ModuleType:
    spec = importlib.util.spec_from_file_location("ai_worker", KIT_WORKER)
    assert spec and spec.loader, KIT_WORKER
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def to_local(job: dict, shared_root: str, images_dir: Path) -> dict:
    """Rewrite \\\\PC\\share\\... paths of a job to this PC's images_dir."""
    if not shared_root:
        return job

    def local(p: str) -> str:
        return str(images_dir / p[len(shared_root):].lstrip("\\/")) if p.startswith(shared_root) else p

    job = dict(job, result_folder=local(job["result_folder"]))
    job["folders"] = {k: local(v) for k, v in job["folders"].items()}
    return job


class SimAiWorker:
    def __init__(self, base_url: str, shared_root: str = "", images_dir: Path | None = None,
                 worker: str = "sim-ai", delay_sec: float = 1.0):
        self.base_url = base_url.rstrip("/")
        self.shared_root = shared_root
        self.images_dir = images_dir or Path(".")
        self.worker = worker
        self.delay_sec = delay_sec
        self.kit = load_kit_worker()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    @property
    def running(self) -> bool:
        return not self._stop.is_set() and self._thread is not None and self._thread.is_alive()

    def start(self) -> None:
        self._stop.clear()
        if self._thread is not None and self._thread.is_alive():
            return  # stopped a moment ago and still finishing: it simply goes on
        self._thread = threading.Thread(target=self._run, name="sim-ai", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                job = self.poll_once()
            except Exception:
                job = None
            if job is None:
                self._stop.wait(1.0)

    def poll_once(self) -> dict | None:
        try:
            with urllib.request.urlopen(f"{self.base_url}/api/ai/jobs/next?worker={self.worker}", timeout=5) as r:
                if r.status == 204:
                    return None
                job = json.loads(r.read().decode())
        except urllib.error.URLError:
            return None
        self._stop.wait(self.delay_sec)  # "inference"
        try:
            # small stitched images (1/8): ~1.2 GB of full-size PNG took > 1 min, and the UI does not show them
            self.kit.run_board(to_local(job, self.shared_root, self.images_dir), fake=True, model_version="sim",
                               stitch_scale=0.125)
            self.kit.post_json(f"{self.base_url}/api/ai/jobs/{job['job_id']}/done")
        except Exception as exc:  # noqa: BLE001
            self.kit.post_json(f"{self.base_url}/api/ai/jobs/{job['job_id']}/fail", {"message": str(exc)})
        return job
