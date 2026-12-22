# NTUST AOI – one desktop app

**English** · [Tiếng Việt](README.vi.md)

One Python program runs the whole AOI machine. It:

- talks to the PLC (Mitsubishi FX5U, SLMP),
- triggers the 2 IDS cameras (TOP and BOTTOM side),
- saves the images and records them in SQLite (no database server),
- shows the operator screen (NiceGUI, desktop window or browser),
- tells the AI PC over HTTP which board comes next, and shows its result.

There is no Docker, no PostgreSQL, no Node.js and no separate frontend.

> **What changed in each version:** [RELEASE_NOTES.md](RELEASE_NOTES.md).
>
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
| Close the app | close the window: it stops the cameras, the PLC connection, and tells the AI PC to stop (asks Yes/No if a board is not finished). The Stop button does **not** stop PLC motion |
| Simulation, no hardware at all | double-click `AOI-simulation.bat` |
| Simulation + a real AI PC/laptop | `AOI-simulation-real-AI.bat` (needs `AOI_API_TOKEN`, see 5.6) |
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

In simulation, try any 9-digit S/N (e.g. `250052892`). The AI PC accepts digits only.

Without `--sim`, single parts can be simulated in the app: Settings → **Manual** (see 5.7).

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
                  or typed: P/N, size (simulated shopfloor)
                2 delete photos left from a stopped run of this board
                3 read the grid x = D906, y = D914   <---   computed from the HMI sizes
                  new P/N: stop, start(P/N, x, y)  ------------------>  loads the P/N
                  scan(S/N), wait for "received"   <----------------->  waits for photos
                  write S/N, pulse START          --->    computes grid,
                                                            moves to point 1
                4 loop for every point:            <---    "capture now" (M1000)
                    both cameras shoot IN PARALLEL
                    files saved -> rows written in DB  ---------------->  reads the photos itself
                    PLC still at this point?
                    "capture done" (M1005)          --->    moves to next point
                5 PLC finished -> check image count
                6 wait for the new result          <----------------- writes done\{P/N}\{ID}\
                7 read result.json, store OK/NG, delete the photos of old boards
                8 result shown in Run + History
```

The AOI PC calls the AI PC, never the other way round. For the next board with the same P/N only `scan` is sent.

---

## 3. Architecture in one picture

```
            +----------------------------- one Python process -----------------------------+
            |                                                                              |
 operator --+--> ui.py (NiceGUI)         api.py (FastAPI, same web server) <---------------+-- other PCs
            |      |  reads snapshot()     |  reads DB                                      |
            |      |  sends commands        |                                               |
            |      v                        v                                               |
            |   core/workflow.py  ------>  db.py (SQLite: data\aoi.db)                      |
            |   ONE worker thread           storage.py (folder + file names, thumbnails)    |
            |      |        \                                                               |
            |      |         +-- heartbeat thread (M1500 every 0.5 s)                       |
            |      v                                                                        |
            |   devices/plc.py ----- SLMP TCP ------------------------------------------>  PLC |
            |   devices/camera.py / ids_camera.py ---- USB3 -------------------------->  2 cameras |
            |   integrations/ai_pc.py ---- HTTP --------------------------------------->  AI PC |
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
config.yaml                  machine config: PLC IP + register map, cameras, folders, shopfloor, AI PC address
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
  integrations/ai_pc.py      HTTP client of the AI PC: status / start / scan / stop + error codes
  integrations/shopfloor.py  shopfloor HTTP lookup by S/N + simulated shopfloor
  admin.py                   admin password of the Settings screen (hash only)
  db.py                      SQLite tables (SQLAlchemy) and every query
  logfiles.py                one log file per day, deletes the old ones
  storage.py                 folder layout agreed with the AI team, reads result.json, thumbnails
  api.py                     read-only API for other PCs
  ui.py                      operator screens: Run / History / Devices / Settings
  camtest.py                 camera test tool (python -m aoi.camtest)
  sim/plc_sim.py             simulated PLC (computes the grid, asks for captures)
  sim/ai_sim.py              built-in simulated AI PC, random verdicts
  window_guard.py            Yes/No question when the window is closed during a board
tests/                       pytest; everything runs in simulation (conftest.py builds a sim app)
ai_pc_kit/                   OBSOLETE since 2026-12-21 (old design where the AI PC asked us for jobs)
docs/                        pipeline diagram, hardware-team slides, discussion notes (thao_luan/)
data/                        created at run time: aoi.db, thumbs\, logs\aoi-<date>.log   (not in git)
```

Where to start reading, by task:

| I want to… | Read |
|---|---|
| understand the flow | `core/workflow.py`: the docstring, then `_begin_run` → `_tick_ai_prepare` → `_tick_wait_plc` → `_tick_capturing` → `_capture_point` → `_finish_run` → `_tick_wait_ai` |
| change PLC addresses | `config.yaml` → `plc.registers` |
| change the PLC handshake | `ExcelPlcLink` in `devices/plc.py` (keep `sim/plc_sim.py` + tests in step) |
| change a screen | `ui.py`: `register_ui()` builds the tabs; `refresh()` redraws on a 0.3 s timer |
| change folder or file names | `storage.py` only |
| add a column or table | `db.py` only (`_add_missing_columns` adds new columns to old DBs) |
| change what the AI PC gets | `integrations/ai_pc.py` (the AI team's API; keep `sim/ai_sim.py` in step) |
| use a new camera brand | new class with `open / close / ready / capture(path)` + a `type` in `make_camera()` |

---

## 5. Key concepts

### 5.1 Workflow states (`core/workflow.py`)

```
CONNECTING --(PLC + cameras OK)--> IDLE --(Start)--> LOOKUP --> AI_PREPARE --> SENDING --> WAIT_PLC
     ^                              ^                                          |
     |                              |                          first capture request
 connection lost                    |                                          v
 (auto retry)                       +-- WAIT_AI <-- FINISHING <--(PLC done)-- CAPTURING (loop per point)
                                                                               |
  any error ------------------------------------------------------------> ERROR --(Reset)--> IDLE
```

- The worker thread loops every few tens of ms. It handles UI commands from a queue, then
  calls `_tick()` for the current state.
- **Timeouts:** `plc.start_timeout_sec` (no first capture request) and `plc.move_timeout_sec`
  (no next capture request).
- **Errors:** a wrong image count → `ERROR`; the operator presses Reset. A camera failure is shown at once and becomes `ERROR`
  when the machine has finished its route (like a skipped point, below); Reset opens the camera again.
  A lost PLC connection → `CONNECTING` (automatic retry).
- **Barcode scanner** (Honeywell 1900, USB, works like a keyboard, no driver). Auto: a scan looks up the shopfloor and starts the
  board. Manual: a scan or typing fills in the S/N, the operator presses Start. A S/N has digits only. The cursor may be
  anywhere on the page except in a search or Settings field; the app must be the window in front. A scan is refused while a
  board is running, after an error (Reset first) and on the Settings tab.
- **Connecting:** the PLC and each camera connect on their own. The header names the camera that is missing.
- **Skipped points:** the points must come one by one, and the PLC must still be at the point after the photos were
  taken. If not, the error is shown at once and no more photos are taken, but the app keeps confirming the points so
  that the machine finishes its route; then the board becomes `ERROR`. It never gets an AI result.
- The screen shows **RUNNING** from Start until the AI result; the Stop button works only then.
- **Stop** ends the app's run (the run becomes `ABORTED`). It does **not** stop the PLC motion:
  use the HMI or E-stop. It asks Yes/No first and sends `stop` to the AI PC.
- **A board is "running" until its AI result is there.** Only then the next board can start. While running, all
  Settings are locked.

### 5.2 Database (`db.py`, file `data\aoi.db`)

| Table | One row per | Key columns |
|---|---|---|
| `runs` | board inspection | `sn, p_no, pcb_length_mm, pcb_width_mm, status, result, folder, result_dir, result_json, barcode_mode, simulated, mock_ai, grid_x, grid_y` |
| `images` | camera image | `run_id, side (TOP/BOTTOM), row, col (0-based), rel_path, thumb_rel_path, result` |
| `settings` | Settings-screen value | `key, value` (FOV, Auto / Manual, simulated parts, AI wait time, admin password hash) |
| `event_log` | log line in the UI | `ts, level, source, message, run_id` |

Status values:

- **`runs.status`:** `RUNNING → AI_PENDING → DONE`, or `ERROR`, or `ABORTED`.
  `runs.result` is `OK` or `NG`.

### 5.3 Folder layout (`storage.py`, as in the AI team's windows_ipc v3)

```
<images_dir>\                                 e.g. %USERPROFILE%\Desktop\AIPC_IPC_Testing\aoi_images
    {P/N}_{S/N}_T\{S/N}_r1c1.png ...          TOP camera; row/col start at 1 in file names
    {P/N}_{S/N}_B\{S/N}_r1c1.png ...          BOTTOM camera, same file names
    {P/N}_{S/N}_T_2\  {P/N}_{S/N}_B_2\        same board inspected again, then _3 ...
<results_dir>\                                e.g. %USERPROFILE%\Desktop\AIPC_IPC_Testing\done
    {P/N}\{S/N}\                              MADE BY THE AI PC: result.json + 4 stitched images
    {P/N}\{S/N}_2\                            result of the repeat, then _3 ...
```

- **Inspection ID:** `{S/N}` the first time, `{S/N}_2`, `{S/N}_3`… for the same board again. In mode `scan` the AI PC gives
  it out in the answer to `scan`; the photos go to the folders of that round. In mode `test` the app counts itself.
  Results of finished rounds are never touched. Photo file names keep the plain S/N.
- **Original photos are kept for the newest 5 boards** (`keep_photos_boards` in `config.yaml`; ~730 MB per 6-point board). When
  the 6th board has its AI result (OK or NG), the photos of the oldest one are deleted for good, and so on.
  Only when `result.json` is complete and all 4 stitched images can be read; a photo in use is tried again later. Kept:
  the result folder and the small previews in `data\thumbs`. Boards without a result keep their photos and do not count. Boards finished
  before 2026-12-22 are not touched. `keep_photos_boards: all` = never delete, e.g. to
  collect photos for AI training.
- **Stopped inspection:** it has no result, so the AI PC gives the same round again. **Stop** and closing the app delete
  its photos at once, for good. After an error they are kept to find the cause, and deleted when the same board runs again. Photos that the DB does not know as a stopped inspection are never deleted: the
  board is refused with "already has photos".
- **Simulated AI PC:** uses `mock_aoi_images` and `mock_done`, beside the two folders above, with the same names inside. The real
  AI PC never sees them, and they can be deleted at any time (History then has no pictures for those runs).
- Share both folders to the AI PC: `images_dir` (read) and `results_dir` (read **and write**).
- On the screen the photos are turned 90° clockwise and the T rows are flipped (`view_rotate`, `view_flip_rows` in
  `config.yaml`), because the cameras are mounted across the X axis. Files, names and what the AI PC reads do not change.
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
| grid | D906, D914 | PLC→PC | columns (x) and rows (y), read before START and sent to the AI PC |
| total points | D920 | PLC→PC | grid = ceil(board X / FOV) × ceil(board Y / FOV) |
| capture done | M1005 | PC→PLC | 1 = pictures saved **and** in DB; the app clears it when M1000 goes OFF |
| status | D1000 | PLC→PC | 0 idle, 1 capturing, 2 moving |
| heartbeat | M1500 | both | PLC sets 1, the PC writes 0 every 0.5 s (own thread) |
| link status | D1800 | PLC→PC | 1 OK, 2 heartbeat timeout (shown in Devices) |

Notes:

- **Board size:** set on the HMI (`write_sizes: false`).
- **FOV:** set in Settings and written to D990 (whole mm, one value for X and Y) on Save. The PLC goes back to 55 at
  power-on, so the app checks it at every connect and before every board and sends it again. Nothing is written before
  the first Save, or while the machine moves. D990 comes from the ladder; it is not in the Excel yet.
- **Single connection:** the PLC accepts only **one** SLMP connection (192.168.125.10:5000). While the app
  runs, no other tool can connect on that port.
- **Simulation:** the simulator (`sim/plc_sim.py`) speaks a simpler "app" protocol with default addresses
  from `config.py`. `--sim` and "Simulate PLC" use it.

### 5.5 Cameras (`devices/ids_camera.py`)

- Two IDS U3-399xCP-C cameras (4504 × 4504, colour). They are found by the serial number in `config.yaml`.
- Software trigger. At each point both cameras shoot in parallel, about 1.4 s.
- Images are PNG or BMP (Settings → Camera photos), about 61 MB each. Same pixels, same size; BMP is saved about 5 times
  faster. The AI team's readme allows both: compare the result of one board before using BMP for production.
- The small preview is made from the photo in memory, the file is not read again.
- **Settings** (exposure, gain, white balance…) come from `camera_settings/<side>.cset` and are loaded at
  every camera open. If the file is missing, the camera reports an error and nothing is shot with unknown
  settings.
- **Only one program can use a camera.** Close IDS peak Cockpit before starting the app, and stop the
  app before opening Cockpit.

### 5.6 AI PC (`integrations/ai_pc.py`, the AI team's `windows_ipc` API)

| Call | When |
|---|---|
| `POST /v1/stop` | new P/N, mode or grid; first board after app start; Stop; error; closing the app |
| `POST /v1/start {part_number, x, y, barcode_mode}` | after `stop`, once the state is `idle` |
| `POST /v1/scan {serial}` | every board (mode `scan`); the PLC starts only after `status` shows this S/N |
| `GET /v1/status` | while waiting, and every 3 s for the AI PC chip |

- **Token:** in the Windows user environment variable `AOI_API_TOKEN`. Never put it in code, config or git.
- **S/N:** always sent by the app, scanned or typed, digits only (1–64). (`ai.barcode_mode: test` in config.yaml = the AI PC
  takes it from the folder name; only for commissioning with the AI team.)
- **Result:** read from `results_dir\{P/N}\{inspection ID}\result.json`. A wrong S/N, a missing photo or an unknown verdict is an
  error, never an OK.

Read-only API for other PCs: `/api/status`, `/api/runs`, `/api/runs/<id>`,
`/api/runs/<id>/result/<key>`, `/api/images/<id>/file`.

### 5.7 Auto and Manual (`simulation.py`)

- **Auto:** production; a scan starts the board. PLC, cameras and AI PC are always real. Only the shopfloor may be simulated, to
  try the whole line before the real one is connected: type P/N, length and width once in the Run tab, every scan then uses them.
  The header shows it in orange. Turn it off for production: the app cannot see that a board has another P/N.
- **Manual:** for trying things out. Settings has one switch for each part; what is off stays real.

| Switch | When on |
|---|---|
| Simulate AI PC | random OK/NG; any P/N, photos and results in `mock_aoi_images` / `mock_done` |
| Simulate shopfloor | S/Ns listed in `config.yaml` (`simulated_boards`) get their P/N and size from there; for others the operator types them in the Run tab |
| Simulate PLC | the app plays the PLC; the machine does not move |
| Simulate camera | fake photos. With the real AI PC they go to its photo folder |

Changes work at once, without a restart, but not while a board is running. The header shows what is simulated in orange, and
every such result is marked SIMULATED in Run and History. With a **real** PLC the machine moves, also in Manual.

---

## 6. Everyday tasks

**Change camera settings:**

1. Stop the app.
2. Tune in IDS peak Cockpit.
3. **Close Cockpit.**
4. Run `.venv\Scripts\python -m aoi.camtest --save-settings`.
5. Start the app.

The app log (`data\logs\aoi-<date>.log`) prints the loaded exposure and gain at every camera open.

**Find out why a board failed or was slow:** open `data\logs\aoi-<date>.log` (one file per day). Lines with `TIMING` give the
milliseconds of every step of a point: `move` = from "capture done" to the next request, `poll_max` = longest gap between
two PLC readings, `done_off` / `done_on` = clearing / setting M1005, `..._shot`, `..._save`, `..._thumb` = camera, file,
preview; then one line per board in seconds. `slow PLC` = a PLC request took more than 0.2 s (network trouble). Files are
deleted after 90 days (Settings), and the oldest ones first above 1 GB in total.

**Change settings (Auto / Manual, FOV, AI wait time, photo format, days to keep log files):** Settings tab → **Unlock** → admin password → change →
**Save**. They are kept after a restart. The tab locks itself when you leave it or after 5 minutes without a change. The
first Unlock asks you to choose the password. Forgotten: close the app, then run
`.venv\Scripts\python -m aoi --reset-admin-password`.

**Another PC cannot open the screen:** open port 8080 on the AOI PC (PowerShell as administrator):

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
| "PLC is at point …, expected point …" | the PLC did not wait for the photos: M1005 was cleared too late. Look for `slow PLC` in the log; the AI PC must not be on the PLC's switch |
| "PLC left point … while the photos were taken" | the machine moved during the photos: PLC program or HMI |
| "Photos of … not deleted yet" | a stitched image is missing or damaged, or a photo is open: the app tries again by itself |
| D1800 shows LINK TIMEOUT | heartbeat not cleared within 3 s: the app hung or the network dropped |
| 409 "Checkpoint requires x=…, y=…" | the PLC grid differs from the AI model: correct the FOV in Settings (or the board size on the HMI) |
| 503 "Transport folders unavailable" | wrong folder in `transport_paths.json` on the AI PC: it must point to `aoi_images` and `done` of this PC |
| "AOI_API_TOKEN is not set" | set the environment variable (5.6), then restart the app |
| "AI PC error 404" | the AI PC does not know this P/N |
| "AI PC error 409" | S/N still in work, x/y differ from the AI PC, or wrong state; the text in [ ] is the AI PC's own message |
| "No result from the AI PC" | nothing in the named folder of `results_dir`: check the share, its write access and the folder name |
| "already has photos" | photos of unknown origin in the folder of this round: check them and move them away |
| "Cannot delete the photos of the stopped inspection" | a photo is open in another program: close it and start again |
| "it needs windows_ipc v3" | the AI PC runs an older version |
| "AI PC is training a model" | wait until the training has finished |
| `ModuleNotFoundError: aoi` | run from the `aoi_app` folder with `.venv\Scripts\python` |

---

## 8. Still open

See [STATUS.md](STATUS.md), section 4. In short:

- Which shopfloor field holds the P/N (`integrations/shopfloor.py`).
- The Excel register map lacks the START bit, ALL DONE and row/col.
- Repeats, Stop and other P/Ns are not tried with the real AI PC yet; open questions are in STATUS.md, section 4.
