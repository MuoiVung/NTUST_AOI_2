"""Read-only HTTP API served by the same app, for other PCs.

  GET /api/status                       machine state ("running": a board is in work)
  GET /api/runs                         list (search=, limit=)
  GET /api/runs/{run_id}                run + images + AI result
  GET /api/runs/{run_id}/result/{key}   AI file: json, T_original, T_binary_overlay, B_original, B_binary_overlay
  GET /api/images/{id}/file             download one camera image

The AI PC does not use this API: the app calls the AI PC (integrations/ai_pc.py).
"""

from __future__ import annotations

import json

from fastapi import HTTPException
from fastapi.responses import FileResponse

from .config import AppConfig
from .core.workflow import Workflow
from .db import Image, Run, Store
from .storage import RESULT_JSON, ImageStore


def run_to_dict(run: Run) -> dict:
    return {
        "run_id": run.id, "run_code": run.run_code, "sn": run.sn, "m_no": run.m_no, "p_no": run.p_no,
        "model": run.model, "pcb_length_mm": run.pcb_length_mm, "pcb_width_mm": run.pcb_width_mm,
        "fov_x_mm": run.fov_x_mm, "fov_y_mm": run.fov_y_mm, "manual": run.manual, "status": run.status,
        "inspection_id": run.inspection_id, "barcode_mode": run.barcode_mode, "mock_ai": run.mock_ai, "simulated": run.simulated,
        "grid_x": run.grid_x, "grid_y": run.grid_y,
        "result": run.result, "points_total": run.points_total, "folder": run.folder, "error": run.error,
        "created_at": run.created_at.isoformat(timespec="seconds"),
        "finished_at": run.finished_at.isoformat(timespec="seconds") if run.finished_at else None,
    }


def image_to_dict(img: Image) -> dict:
    parts = img.rel_path.split("/")
    return {
        "image_id": img.id, "path": "/".join(parts[1:]), "file": parts[-1],
        "side": ImageStore.side_suffix(img.side),  # T | B, also for repeats (folder ..._T_2)
        "row": img.row + 1, "col": img.col + 1,  # 1-based like the file names
        "width": img.width, "height": img.height, "result": img.result,
        "download_url": f"/api/images/{img.id}/file",
    }


def register_api(app, cfg: AppConfig, store: Store, images: ImageStore, workflow: Workflow) -> None:  # noqa: ANN001
    @app.get("/api/status")
    def status():
        s = workflow.snapshot()
        return {
            "machine_id": cfg.machine_id, "state": s.state.value, "message": s.message,
            "plc_connected": s.plc_connected, "cameras_ready": s.cameras_ready,
            "run_id": s.run_id, "points_done": s.points_done, "points_total": s.points_total,
            "running": s.running, "ai_online": s.ai_online,
        }

    @app.get("/api/runs")
    def runs(search: str = "", limit: int = 100):
        return [run_to_dict(r) for r in store.list_runs(limit=min(limit, 1000), search=search)]

    @app.get("/api/runs/{run_id}")
    def run_detail(run_id: int):
        run = store.get_run(run_id)
        if run is None:
            raise HTTPException(404, "run not found")
        files = images.mosaics_rel(run.result_dir or "")
        keys = [*files, "json"] if files else []
        return run_to_dict(run) | {
            # photos replaced by a later inspection of the same board are left out
            "images": [image_to_dict(i) for i in store.current_images(run_id)],
            "ai_result": json.loads(run.result_json) if run.result_json else None,
            "result_files": {k: f"/api/runs/{run_id}/result/{k}" for k in keys},
        }

    @app.get("/api/runs/{run_id}/result/{key}")
    def run_result_file(run_id: int, key: str):
        run = store.get_run(run_id)
        if run is None or not run.result_dir:
            raise HTTPException(404, "no AI result")
        files = images.mosaics_rel(run.result_dir) | {"json": f"{run.result_dir}/{RESULT_JSON}"}
        if key not in files or not images.abs_result(files[key]).is_file():
            raise HTTPException(404, "not found")
        path = images.abs_result(files[key])
        return FileResponse(path, filename=path.name)

    @app.get("/api/images/{image_id}/file")
    def image_file(image_id: int):
        img = store.get_image(image_id)
        if img is None:
            raise HTTPException(404, "image not found")
        if image_id not in {i.id for i in store.current_images(img.run_id)}:
            raise HTTPException(410, "photo replaced by a later inspection of this board")
        path = images.abs_image(img.rel_path)
        if not path.exists():
            raise HTTPException(410, "original photo deleted (older board, or by hand)")
        return FileResponse(path, filename=path.name)
