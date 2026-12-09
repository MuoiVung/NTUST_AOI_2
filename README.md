# NTUST AOI – one desktop app

One program does everything: talks to the PLC, triggers both cameras, stores
images + results (SQLite, no database server), shows the operator UI in its own
window, and hands jobs to the AI PC over HTTP. No Docker, no PostgreSQL, no
separate web server, no Node.js.

## Start

| What | How |
|---|---|
| First time on a PC | double-click `setup.bat` (needs Python 3.10+) |
| Real machine | double-click `AOI.bat` |
| Simulation (no hardware) | double-click `AOI-simulation.bat` |
| Simulation + real AI PC / laptop | double-click `AOI-simulation-real-AI.bat`, then run `ai_pc_kit` on the AI PC |
| From a terminal | `.venv\Scripts\python -m aoi [--sim] [--no-sim-ai] [--browser]` |
| Tests | `.venv\Scripts\python -m pytest` |

`--browser` runs without the desktop window; open `http://<pc>:8080` instead.
Other PCs on the network can always view the app at `http://<aoi-pc>:8080`.

## Pipeline (what the app does)

1. Operator scans / types the S/N (or Manual mode: S/N + PCB size)
2. Shopfloor lookup → M_NO, P_NO, model, PCB length/width
3. Folder `<images_dir>/{P/N}_{S/N}/{P/N}_{S/N}_F|_B/` is created (layout agreed with the
   AI team; images `{S/N}_r1c1.png`, row/col from 1; same board again -> `{P/N}_{S/N}_2`)
4. PC → PLC: S/N, PCB size, FOV (from Settings), START
5. PLC computes the capture points and, for each point, asks for a capture
6. PC triggers both cameras, saves images + DB, sends CAPTURE DONE
7. PLC goes home, reports ALL DONE; PC checks the image count
8. An AI job is queued (one per board); the AI PC takes it, runs every image of
   `_F` and `_B` from the shared folder, writes 5 files into `{P/N}_{S/N}_RESULT/`
   (result.json + stitched and detected image per side) and says "done"
9. Result appears in the Run screen and History

## Files

```
config.yaml                 machine config: PLC IP + register map, cameras, shopfloor URL, AI shared folder
src/aoi/
  __main__.py               start-up (python -m aoi)
  app.py                    wires everything together
  config.py                 reads config.yaml
  db.py                     SQLite tables + all queries
  storage.py                image folder layout, thumbnails
  core/workflow.py          THE pipeline state machine (one thread, all PLC traffic)
  devices/plc.py            SLMP client + in-memory registers + PC<->PLC handshake
  devices/camera.py         camera interface + simulated camera
  integrations/shopfloor.py shopfloor HTTP client + simulated shopfloor
  api.py                    AI PC job API + read-only API for other PCs
  ui.py                     operator screens (NiceGUI)
  sim/                      simulated PLC and AI PC (used by --sim and tests)
tests/                      pytest, runs entirely in simulation
ai_pc_kit/                  copy to the AI PC: worker + setup/run .bat + README
```

## AI PC

Everything for the AI PC is in `ai_pc_kit/` (see its README). The AI PC only
calls the AOI PC; the AOI PC never calls the AI PC.

```
GET  /api/ai/jobs/next?worker=<name>   200 {job_id, folder_path, folders:{F, B}, result_folder,
                                            result_files:{json, F_stitched, B_stitched, F_detected, B_detected},
                                            sn, p_no, image_count, deadline_sec, board:{...}, images:[...]}
                                       204 nothing to do
(AI PC writes the 5 files into result_folder)
POST /api/ai/jobs/<job_id>/done        no body; 409 = files missing (listed), 422 = bad result.json
POST /api/ai/jobs/<job_id>/fail        {"message":"..."}
```
Full details and the result.json format: `ai_pc_kit/README.md` and the top of `src/aoi/api.py`.
A job not answered within `ai.job_timeout_sec` goes back to the queue.

`images_dir` (config.yaml) is the local folder, `ai.shared_images_root` the same
folder as the AI PC sees it (`\\%COMPUTERNAME%\AIPC_IPC_Testing\aoi_images`).

**Network**: AI PC and AOI PC on the same network; the AI PC opens
`http://<AOI-PC-IP>:8080`. If it cannot connect, allow the port on the AOI PC
(PowerShell as administrator):

```
New-NetFirewallRule -DisplayName "AOI app 8080" -Direction Inbound -Protocol TCP -LocalPort 8080 -Action Allow
```

Read-only API for other PCs: `/api/status`, `/api/runs`, `/api/runs/<id>`,
`/api/runs/<id>/result/<json|F_detected|...>`, `/api/images/<id>/file`.

## To finish with the hardware team

- PLC register map in `config.yaml` → entries marked TBD
- Real camera driver: add a class with `open/close/ready/capture` in
  `devices/camera.py` and give it a `type` name used in `config.yaml`
- S/N must be numeric to be written to the PLC (non-numeric → 0, logged)

## Still open

- AI result files: the AI team will give the final names / result.json format.
  The current 5 names are provisional: change `RESULT_FILES` in `storage.py` (and
  `run_board` in `ai_pc_kit/ai_worker.py` for the test worker).
- P/N = product code from the shopfloor. Confirm which shopfloor field holds it
  (now `P_NO`, see `integrations/shopfloor.py`).
