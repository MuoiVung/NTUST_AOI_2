# NTUST AOI – one desktop app

**English** · [Tiếng Việt](README.vi.md)

One Python program runs the whole AOI machine. It:

- talks to the PLC (Mitsubishi FX5U, SLMP),
- triggers the 2 IDS cameras (TOP = front, BOTTOM = back),
- saves the images and records them in SQLite (no database server),
- shows the operator screen (NiceGUI, desktop window or browser),
- hands each finished board to the AI PC over HTTP.

There is no Docker, no PostgreSQL, no Node.js and no separate frontend.

> **New here? Read in this order:** [PROGRESS.md](PROGRESS.md) (what is done) → this README → [STATUS.md](STATUS.md) (where the work stands,
> open items, gotchas) → [CLAUDE.md](CLAUDE.md) (coding rules) → the code, starting at
> [src/aoi/core/workflow.py](src/aoi/core/workflow.py).

---

## 1. Run it in 5 minutes

| What | How |
|---|---|
| First time on a PC | double-click `setup.bat` (needs Python 3.10+ on PATH; creates `.venv`) |
| Real IDS cameras (once per PC) | install IDS peak 2.19, then `.venv\Scripts\pip install -e .[ids]` |
| Real machine | double-click the **NTUST AOI** icon on the Desktop (or `AOI.bat`) |
| Desktop icon missing / new user | double-click `create-desktop-shortcut.bat` (setup.bat already does it) |
| Close the app | close the window: it stops the cameras, the PLC connection and the mock AI. Abort does **not** stop PLC motion |
| Simulation, no hardware at all | double-click `AOI-simulation.bat` |
| Simulation + a real AI PC/laptop | `AOI-simulation-real-AI.bat`, then run `ai_pc_kit` on the AI PC |
| Tests (all run in simulation) | `.venv\Scripts\python -m pytest` |

From a terminal:

```powershell
.venv\Scripts\python -m aoi --sim --browser
```

| Flag | Meaning |
|---|---|
| *(none)* | real PLC + real cameras, desktop window |
| `--sim` | simulated PLC, cameras, shopfloor and AI PC; data goes to `data_sim\` |
| `--sim --no-sim-ai` | simulated machine; a real AI PC does the AI part |
| `--sim --real-cameras` | real cameras; PLC, shopfloor and AI stay simulated |
| `--browser` | no desktop window; open `http://127.0.0.1:8080` (other PCs: `http://<aoi-pc>:8080`) |

In simulation, try the S/N `C26602074` or any 9-digit number (e.g. `250052892`).

Camera test without the PLC or the UI (close IDS peak Cockpit first):

```powershell
.venv\Scripts\python -m aoi.camtest
```

`--list` lists the cameras, `--rows 2 --cols 3` takes a small grid, and `--save-settings` saves the
cameras' current settings to the files in `camera_settings/` (see section 6).

---

## 2. What the machine does (the pipeline)

```
Operator        AOI app (this program)                     PLC                    AI PC
--------        ----------------------                     ---                    -----
scan S/N  --->  1 shopfloor lookup (P/N, PCB size)
                  or Manual mode (S/N, P/N, size typed)
                2 create folder {P/N}_{S/N}\
                3 write S/N (and sizes), pulse START  --->  computes grid,
                                                            moves to point 1
                4 loop for every point:            <---    "capture now" (M1000)
                    both cameras shoot IN PARALLEL
                    files saved -> rows written in DB
                    "capture done" (M1005)          --->    moves to next point
                5 PLC finished -> check image count
                6 queue ONE AI job for the board                        <---  GET /api/ai/jobs/next
                                                                              reads _F and _B images,
                                                                              writes 5 result files
                7 read result.json, store OK/NG                         <---  POST .../done
                8 result shown in Run + History
```

A board is sent to the AI only after the PLC has finished **and** the image count is right
(points × 2 cameras). The AI PC always calls the AOI PC; the AOI PC never calls the AI PC.

---

## 3. Architecture in one picture

```
            +----------------------------- one Python process -----------------------------+
            |                                                                              |
 operator --+--> ui.py (NiceGUI)         api.py (FastAPI, same web server) <---------------+-- AI PC
            |      |  reads snapshot()     |  reads/writes DB                              |   other PCs
            |      |  sends commands        |                                               |
            |      v                        v                                               |
            |   core/workflow.py  ------>  db.py (SQLite: data\aoi.db)                      |
            |   ONE worker thread           storage.py (folder + file names, thumbnails)    |
            |      |        \                                                               |
            |      |         +-- heartbeat thread (M1500 every 0.5 s)                       |
            |      v                                                                        |
            |   devices/plc.py ----- SLMP TCP ------------------------------------------>  PLC |
            |   devices/camera.py / ids_camera.py ---- USB3 -------------------------->  2 cameras |
            |   integrations/shopfloor.py ---- HTTP ----------------------------------->  shopfloor |
            +------------------------------------------------------------------------------+
```

The golden rules (full list in [CLAUDE.md](CLAUDE.md)):

1. **Only `core/workflow.py` talks to the PLC and cameras.** The UI and the API never do. They read
   `workflow.snapshot()` and the database, and send commands with
   `request_start / request_abort / request_reset`.
2. **All SQL is in `db.py`**, **all folder and file naming is in `storage.py`**, and **all machine settings
   are in `config.yaml` + `config.py`**. Never hard-code IPs or paths.
3. **New hardware = a new class behind an existing interface** (`RegisterBus` for the PLC, `Camera`
   for cameras), plus a simulated version so the tests keep running without hardware.

---

## 4. Code map

```
config.yaml                  machine config: PLC IP + register map, cameras, folders, shopfloor, AI share
camera_settings/TOP.cset     IDS camera settings, loaded at every camera open (BOTTOM.cset too)
src/aoi/
  __main__.py                start-up and command-line flags (python -m aoi)
  app.py                     builds every object and wires them together (Context); start/stop hooks
  config.py                  reads config.yaml into dataclasses; --sim overrides
  core/workflow.py           THE pipeline: state machine + worker thread + heartbeat thread
  devices/plc.py             SlmpBus (real TCP) / MemoryBus (sim); PlcLink (sim protocol);
                             ExcelPlcLink (real PLC protocol); serpentine() point -> row/col
  devices/camera.py          Camera interface, SimCamera, make_camera() factory
  devices/ids_camera.py      IDS peak driver: software trigger, settings file, save PNG
  integrations/shopfloor.py  shopfloor HTTP lookup by S/N + simulated shopfloor
  db.py                      SQLite tables (SQLAlchemy) and every query
  storage.py                 folder layout agreed with the AI team, result file names, thumbnails
  api.py                     AI PC job API + read-only API for other PCs
  ui.py                      operator screens: Run / History / Devices / Settings
  camtest.py                 camera test tool (python -m aoi.camtest)
  sim/plc_sim.py             simulated PLC (computes the grid, asks for captures)
  sim/ai_sim.py              built-in fake AI PC ("Mock AI PC" switch); reuses ai_pc_kit/ai_worker.py
tests/                       pytest; everything runs in simulation (conftest.py builds a sim app)
ai_pc_kit/                   copy to the AI PC: ai_worker.py + setup/run .bat + README
docs/                        pipeline diagram, hardware-team slides, discussion notes (thao_luan/)
data/                        created at run time: aoi.db, thumbs\, logs\aoi.log   (not in git)
```

Where to start reading, by task:

| I want to… | Read |
|---|---|
| understand the flow | `core/workflow.py`: the docstring, then `_begin_run` → `_tick_wait_plc` → `_tick_capturing` → `_capture_point` → `_finish_run` |
| change PLC addresses | `config.yaml` → `plc.registers` |
| change the PLC handshake | `ExcelPlcLink` in `devices/plc.py` (keep `sim/plc_sim.py` + tests in step) |
| change a screen | `ui.py`: `register_ui()` builds the tabs; `refresh()` redraws on a 0.3 s timer |
| change folder or file names | `storage.py` only |
| add a column or table | `db.py` only (`_add_missing_columns` adds new columns to old DBs) |
| change what the AI PC gets | `api.py` → `next_job` (**tell the AI team**; keep `ai_pc_kit` + `sim/ai_sim.py` in step) |
| use a new camera brand | new class with `open / close / ready / capture(path)` + a `type` in `make_camera()` |

---

## 5. Key concepts

### 5.1 Workflow states (`core/workflow.py`)

```
CONNECTING --(PLC + cameras OK)--> IDLE --(Start)--> LOOKUP --> SENDING --> WAIT_PLC
     ^                              ^                                          |
     |                              |                          first capture request
 connection lost                    |                                          v
 (auto retry)                       +---------- FINISHING <--(PLC done)-- CAPTURING (loop per point)
                                                                               |
  any error ------------------------------------------------------------> ERROR --(Reset)--> IDLE
```

- The worker thread loops every few tens of ms. It handles UI commands from a queue, then
  calls `_tick()` for the current state.
- **Timeouts:** `plc.start_timeout_sec` (no first capture request) and `plc.move_timeout_sec`
  (no next capture request).
- **Errors:** a camera failure or a wrong image count → `ERROR`; the operator presses Reset.
  A lost PLC connection → `CONNECTING` (automatic retry).
- **Abort** stops the app's run (the run becomes `ABORTED`). It does **not** stop the PLC motion:
  use the HMI or E-stop. Pressed while a board waits for the AI, Abort cancels that AI job.

### 5.2 Database (`db.py`, file `data\aoi.db`)

| Table | One row per | Key columns |
|---|---|---|
| `runs` | board inspection | `sn, p_no, pcb_length_mm, pcb_width_mm, status, result, folder` |
| `images` | camera image | `run_id, side (TOP/BOTTOM), row, col (0-based), rel_path, thumb_rel_path, result` |
| `ai_jobs` | board sent to the AI | `run_id, status, worker, attempts, result_json` |
| `settings` | Settings-screen value | `key, value` (e.g. FOV) |
| `event_log` | log line in the UI | `ts, level, source, message, run_id` |

Status values:

- **`runs.status`:** `RUNNING → AI_PENDING → DONE`, or `ERROR`, or `ABORTED`.
  `runs.result` is `OK` or `NG`.
- **`ai_jobs.status`:** `PENDING → IN_PROGRESS → DONE`, or `FAILED`, or `CANCELLED`.
  A job with no answer within `ai.job_timeout_sec` goes back to `PENDING`.

### 5.3 Folder layout (`storage.py`, agreed with the AI team)

```
<images_dir>\                                 e.g. %USERPROFILE%\Desktop\AIPC_IPC_Testing\aoi_images
    {P/N}_{S/N}\                              one board = one AI job
        {P/N}_{S/N}_F\{S/N}_r1c1.png ...      TOP camera (front); row/col start at 1 in file names
        {P/N}_{S/N}_B\{S/N}_r1c1.png ...      BOTTOM camera (back)
        {P/N}_{S/N}_RESULT\                   written by the AI PC: result.json + F/B stitched + F/B detected
    {P/N}_{S/N}_2\                            same board inspected again
```

- The AI PC sees the same folder through the Windows share `ai.shared_images_root`.
- UI thumbnails go to `data\thumbs`, so the AI PC only sees real images.
- The DB stores 0-based row/col; file names use 1-based row/col.

### 5.4 PLC handshake (real PLC, `ExcelPlcLink`)

The reference is the PLC team's Excel register map. Their ladder program is still in development.
The addresses are in `config.yaml`:

| Signal | Address | Direction | Meaning |
|---|---|---|---|
| S/N | D4000 (32-bit) | PC→PLC | numeric S/N (text S/N → 0, logged) |
| START | M10 | PC→PLC | pulse 0.3 s; PLC must be homed and in auto mode |
| capture request | M1000 | PLC→PC | ON = at the point, take the pictures |
| current point | D922 | PLC→PC | 1…total; row/col = zig-zag along X (`serpentine`, D906 points per row) |
| total points | D920 | PLC→PC | grid = ceil(board X / FOV) × ceil(board Y / FOV) |
| capture done | M1005 | PC→PLC | 1 = pictures saved **and** in DB; the app clears it when M1000 goes OFF |
| status | D1000 | PLC→PC | 0 idle, 1 capturing, 2 moving |
| heartbeat | M1500 | both | PLC sets 1, the PC writes 0 every 0.5 s (own thread) |
| link status | D1800 | PLC→PC | 1 OK, 2 heartbeat timeout (shown in Devices) |

Notes:

- **Board size and FOV:** by default they are set on the HMI (`write_sizes: false`). FOV is D990 in mm.
- **Single connection:** the PLC accepts only **one** SLMP connection (192.168.125.10:5000). While the app
  runs, no other tool can connect on that port.
- **Simulation:** the simulator (`sim/plc_sim.py`) speaks a simpler "app" protocol with default addresses
  from `config.py`. `--sim` always uses it.

### 5.5 Cameras (`devices/ids_camera.py`)

- Two IDS U3-399xCP-C cameras (4504 × 4504, colour). They are found by the serial number in `config.yaml`.
- Software trigger. At each point both cameras shoot in parallel, about 1.4 s.
- Images are PNG, about 61 MB each.
- **Settings** (exposure, gain, white balance…) come from `camera_settings/<side>.cset` and are loaded at
  every camera open. If the file is missing, the camera reports an error and nothing is shot with unknown
  settings.
- **Only one program can use a camera.** Close IDS peak Cockpit before starting the app, and stop the
  app before opening Cockpit.

### 5.6 AI PC contract (`api.py`, details in [ai_pc_kit/README.md](ai_pc_kit/README.md))

```
GET  /api/ai/jobs/next?worker=<name>   200 {job_id, folders:{F,B}, result_folder, result_files, sn, p_no, ...}
                                       204 nothing to do          (the AI PC asks about every 1 s)
(the AI PC writes the 5 files into result_folder)
POST /api/ai/jobs/<job_id>/done        409 files missing / job cancelled, 422 bad result.json
POST /api/ai/jobs/<job_id>/fail        {"message": "..."}
```

Read-only API for other PCs: `/api/status`, `/api/runs`, `/api/runs/<id>`,
`/api/runs/<id>/result/<key>`, `/api/images/<id>/file`.

The **Mock AI PC** switch in the header starts a built-in fake AI worker for when no AI PC is
connected. It writes FAKE results (model `sim`), takes about 12 s per board, and stitches at 1/8 size.

---

## 6. Everyday tasks

**Change camera settings:**

1. Stop the app.
2. Tune in IDS peak Cockpit.
3. **Close Cockpit.**
4. Run `.venv\Scripts\python -m aoi.camtest --save-settings`.
5. Start the app.

The app log (`data\logs\aoi.log`) prints the loaded exposure and gain at every camera open.

**Change the FOV:** use the Settings tab (stored in the DB). On the real PLC, FOV is also set on the HMI.

**The AI PC cannot connect:** open port 8080 on the AOI PC (PowerShell as administrator):

```powershell
New-NetFirewallRule -DisplayName "AOI app 8080" -Direction Inbound -Protocol TCP -LocalPort 8080 -Action Allow
```

**Before you commit:**

1. Run `.venv\Scripts\python -m pytest`; all tests must pass.
2. Try `python -m aoi --sim --browser`.
3. Add a test for any new workflow behaviour.
4. Update [STATUS.md](STATUS.md).

---

## 7. Troubleshooting

| Symptom | Cause / fix |
|---|---|
| Camera error "in use" / BadAccess | IDS peak Cockpit (or a second app) holds the camera: close it |
| Cockpit shows a black image, 0 fps | camera left in trigger mode: set Trigger Mode Off (the app now does this on exit) |
| "settings file not found" | run `python -m aoi.camtest --save-settings` (Cockpit closed) |
| Stuck in CONNECTING | PLC unreachable: cable, PC IP in 192.168.125.x, or another tool holds the single SLMP connection |
| "PLC did not request the first capture" | PLC not homed, not in auto mode (D50=2), or START not accepted |
| D1800 shows LINK TIMEOUT | heartbeat not cleared within 3 s: the app hung or the network dropped |
| Run screen stuck on "Waiting for AI PC" | no AI PC polling: turn on Mock AI PC, or start `ai_pc_kit` on the AI PC |
| `ModuleNotFoundError: aoi` | run from the `aoi_app` folder with `.venv\Scripts\python` |

---

## 8. Still open

See [STATUS.md](STATUS.md), section 4. In short:

- The final AI result file names and the `result.json` format are still provisional (`RESULT_FILES` in `storage.py`).
- Which shopfloor field holds the P/N (`integrations/shopfloor.py`).
- The Excel register map lacks the START bit, ALL DONE and row/col.
- The real AI PC on another machine is not tested yet.
