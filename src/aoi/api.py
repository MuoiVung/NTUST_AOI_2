r"""HTTP API served by the same app (no separate server).

AI PC contract - one board = one job (the AI PC always calls us; we never call the AI PC)
-----------------------------------------------------------------------------------------
  1. GET  /api/ai/jobs/next?worker=<name>      "any board to inspect?"  (ask every ~1 s)
        -> 204 nothing waiting
        -> 200 {job_id, folder_path, folders: {F, B}, result_folder, result_files: {...}, ...}
              folder_path   \\AOI-PC\AIPC_IPC_Testing\aoi_images\{P/N}_{S/N}
              folders.F     ...\{P/N}_{S/N}\{P/N}_{S/N}_F      run every image in it
              folders.B     ...\{P/N}_{S/N}\{P/N}_{S/N}_B
              result_folder ...\{P/N}_{S/N}\{P/N}_{S/N}_RESULT  (already created)
  2. the AI PC writes these 5 files into result_folder (OK or NG, always 5):
              {P/N}_{S/N}_result.json
              {P/N}_{S/N}_F_stitched.png   {P/N}_{S/N}_B_stitched.png
              {P/N}_{S/N}_F_detected.png   {P/N}_{S/N}_B_detected.png
  3. POST /api/ai/jobs/{job_id}/done           "finished" (no body). We check the 5 files,
        read the json and close the run.  409 = files missing (list in the reply), 422 = bad json.
     POST /api/ai/jobs/{job_id}/fail           {message}  when the AI PC cannot finish

  result.json (only "result" is required):
     {"result": "NG",                                  OK | NG   (GOOD/PASS = OK, FAIL = NG)
      "model_version": "v1.2",
      "F": {"result": "OK", "defects": []},
      "B": {"result": "NG", "defects": [{"image": "250052892_r2c3.png", "type": "missing",
                                         "score": 0.93, "bbox": [x, y, w, h]}]}}
     A defect with "image" marks that patch NG in the operator screen.

Read-only access for other PCs
------------------------------
  GET /api/status                       machine state
  GET /api/runs                         list (search=, limit=)
  GET /api/runs/{run_id}                run + images + AI result
  GET /api/runs/{run_id}/result/{key}   one of the 5 AI files (json, F_stitched, B_detected, ...)
  GET /api/images/{id}/file             download one camera image
"""

from __future__ import annotations

import json
import time
from typing import Any, Optional

from fastapi import HTTPException, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel

from .config import AppConfig
from .core.workflow import Workflow
from .db import Image, Run, Store
from .storage import RESULT_FILES, ImageStore

OK_WORDS = {"OK", "GOOD", "PASS"}
NG_WORDS = {"NG", "FAIL", "NOGOOD", "NO_GOOD"}


class JobFailure(BaseModel):
    message: str


class AiPresence:
    """Remembers when the AI PC last talked to us (shown on the Devices screen)."""

    def __init__(self) -> None:
        self.last_seen: Optional[float] = None
        self.worker: str = ""

    def touch(self, worker: str) -> None:
        self.last_seen = time.time()
        self.worker = worker

    def online(self, within_sec: float = 30) -> bool:
        return self.last_seen is not None and time.time() - self.last_seen < within_sec


def verdict(value: Any) -> Optional[str]:
    word = str(value or "").strip().upper().replace(" ", "_")
    return "OK" if word in OK_WORDS else "NG" if word in NG_WORDS else None


def parse_result_json(text: str) -> dict[str, Any]:
    """Check the AI PC's result.json; returns {result, model_version, patch_defects{(side, file): [...]}}."""
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValueError(f"result.json is not valid JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise ValueError("result.json must be a JSON object")
    result = verdict(data.get("result"))
    if result is None:
        raise ValueError(f'result.json: "result" must be OK or NG, got {data.get("result")!r}')
    patch_defects: dict[tuple[str, str], list] = {}
    for side in ("F", "B"):
        block = data.get(side)
        if not isinstance(block, dict):
            continue
        for d in block.get("defects") or []:
            if isinstance(d, dict) and d.get("image"):
                name = str(d["image"]).replace("\\", "/").split("/")[-1]
                patch_defects.setdefault((side, name), []).append(d)
    return {"result": result, "model_version": str(data.get("model_version", "")), "patch_defects": patch_defects,
            "data": data}


def run_base(run: Run) -> str:
    return ImageStore.board_base(run.p_no, run.sn)


def run_to_dict(run: Run) -> dict:
    return {
        "run_id": run.id, "run_code": run.run_code, "sn": run.sn, "m_no": run.m_no, "p_no": run.p_no,
        "model": run.model, "pcb_length_mm": run.pcb_length_mm, "pcb_width_mm": run.pcb_width_mm,
        "fov_x_mm": run.fov_x_mm, "fov_y_mm": run.fov_y_mm, "manual": run.manual, "status": run.status,
        "result": run.result, "points_total": run.points_total, "folder": run.folder, "error": run.error,
        "created_at": run.created_at.isoformat(timespec="seconds"),
        "finished_at": run.finished_at.isoformat(timespec="seconds") if run.finished_at else None,
    }


def image_to_dict(img: Image) -> dict:
    parts = img.rel_path.split("/")
    return {
        "image_id": img.id, "path": "/".join(parts[1:]), "file": parts[-1],
        "side": parts[-2].rsplit("_", 1)[-1],  # F | B
        "row": img.row + 1, "col": img.col + 1,  # 1-based like the file names
        "width": img.width, "height": img.height, "result": img.result, "defects": img.defects,
        "download_url": f"/api/images/{img.id}/file",
    }


def register_api(app, cfg: AppConfig, store: Store, images: ImageStore, workflow: Workflow,  # noqa: ANN001
                 presence: AiPresence) -> None:
    # ------------------------------------------------------------ AI jobs
    @app.get("/api/ai/jobs/next")
    def next_job(worker: str = "ai-pc"):
        presence.touch(worker)
        job = store.take_next_ai_job(worker, cfg.ai.job_timeout_sec)
        if job is None:
            return Response(status_code=204)
        run = store.get_run(job.run_id)
        assert run is not None
        base = run_base(run)
        result_dir = images.result_dir_rel(run.folder, base)
        images.abs_image(result_dir).mkdir(parents=True, exist_ok=True)
        imgs = store.list_images(run.id)
        store.log(f"AI job #{job.id} taken by {worker}", source="AI", run_id=run.id)
        return {
            "job_id": job.id, "attempt": job.attempts, "deadline_sec": cfg.ai.job_timeout_sec,
            "machine_id": cfg.machine_id, "run_id": run.id,
            "sn": run.sn, "p_no": run.p_no, "m_no": run.m_no, "model": run.model,
            "captured_at": run.created_at.isoformat(timespec="seconds"),
            # where to read, where to write
            "folder_path": job.folder_path,
            "folders": {s: images.ai_folder_path(f"{run.folder}/{base}_{s}") for s in ("F", "B")},
            "result_folder": images.ai_folder_path(result_dir),
            "result_files": {k: p.format(base=base) for k, p in RESULT_FILES.items()},
            # board geometry (optional for the AI): rows/cols 1-based like the file names
            "board": {
                "length_mm": run.pcb_length_mm, "width_mm": run.pcb_width_mm,
                "fov_x_mm": run.fov_x_mm, "fov_y_mm": run.fov_y_mm,
                "rows": max((i.row for i in imgs), default=-1) + 1,
                "cols": max((i.col for i in imgs), default=-1) + 1,
            },
            "image_count": len(imgs),
            "images": [image_to_dict(i) for i in imgs],
        }

    @app.post("/api/ai/jobs/{job_id}/done")
    def job_done(job_id: int):
        job = store.get_ai_job(job_id)
        if job is None:
            raise HTTPException(404, "job not found")
        if job.status == "DONE":
            raise HTTPException(409, "job already finished")
        if job.status == "CANCELLED":
            raise HTTPException(409, "job cancelled by the operator")
        run = store.get_run(job.run_id)
        assert run is not None
        presence.touch(job.worker or "ai-pc")
        base = run_base(run)
        missing = images.missing_result_files(run.folder, base)
        if missing:
            raise HTTPException(409, {"message": "result files missing", "missing": missing,
                                      "result_folder": images.ai_folder_path(images.result_dir_rel(run.folder, base))})
        json_path = images.abs_image(images.result_files_rel(run.folder, base)["json"])
        try:
            parsed = parse_result_json(json_path.read_text(encoding="utf-8-sig"))
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        store.finish_ai_job(job_id, parsed["result"], parsed["model_version"], parsed["data"],
                            parsed["patch_defects"])
        store.log(f"AI job #{job_id}: {parsed['result']}", source="AI", run_id=run.id)
        return {"ok": True, "run_id": run.id, "result": parsed["result"]}

    @app.post("/api/ai/jobs/{job_id}/fail")
    def post_fail(job_id: int, body: JobFailure):
        if store.get_ai_job(job_id) is None:
            raise HTTPException(404, "job not found")
        store.fail_ai_job(job_id, body.message)
        store.log(f"AI job #{job_id} failed: {body.message}", level="ERROR", source="AI")
        return {"ok": True}

    # ------------------------------------------------------- read-only API
    @app.get("/api/status")
    def status():
        s = workflow.snapshot()
        return {
            "machine_id": cfg.machine_id, "state": s.state.value, "message": s.message,
            "plc_connected": s.plc_connected, "cameras_ready": s.cameras_ready,
            "run_id": s.run_id, "points_done": s.points_done, "points_total": s.points_total,
            "ai_queue": store.ai_queue_counts(), "ai_online": presence.online(),
        }

    @app.get("/api/runs")
    def runs(search: str = "", limit: int = 100):
        return [run_to_dict(r) for r in store.list_runs(limit=min(limit, 1000), search=search)]

    @app.get("/api/runs/{run_id}")
    def run_detail(run_id: int):
        run = store.get_run(run_id)
        if run is None:
            raise HTTPException(404, "run not found")
        job = store.get_ai_job_for_run(run_id)
        files = images.result_files_rel(run.folder, run_base(run))
        return run_to_dict(run) | {
            "images": [image_to_dict(i) for i in store.list_images(run_id)],
            "ai": None if job is None else {
                "job_id": job.id, "status": job.status, "model_version": job.model_version,
                "result": json.loads(job.result_json) if job.result_json else None,
            },
            "result_files": {k: f"/api/runs/{run_id}/result/{k}" for k, rel in files.items()
                             if images.abs_image(rel).is_file()},
        }

    @app.get("/api/runs/{run_id}/result/{key}")
    def run_result_file(run_id: int, key: str):
        run = store.get_run(run_id)
        if run is None or key not in RESULT_FILES:
            raise HTTPException(404, "not found")
        path = images.abs_image(images.result_files_rel(run.folder, run_base(run))[key])
        if not path.is_file():
            raise HTTPException(404, "file not written by the AI PC")
        return FileResponse(path, filename=path.name)

    @app.get("/api/images/{image_id}/file")
    def image_file(image_id: int):
        img = store.get_image(image_id)
        if img is None:
            raise HTTPException(404, "image not found")
        path = images.abs_image(img.rel_path)
        if not path.exists():
            raise HTTPException(410, "image file missing on disk")
        return FileResponse(path, filename=path.name)
