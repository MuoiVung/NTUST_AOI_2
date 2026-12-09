# STATUS - read this first when continuing in a new session

Updated: 2026-12-09. Code, layout and contract details: `README.md`, `ai_pc_kit/README.md`, `CLAUDE.md`.
Repo: https://github.com/MuoiVung/NTUST_AOI_2 (branch `main`). Background: `docs/` (pipeline diagram,
flow note of 2026-12-03). The user answers/wants answers in **Vietnamese**.

## 0. Continue on another PC (after `git clone`)

1. Python 3.10+ (tested 3.11) on PATH, then `setup.bat` (creates `.venv`; it is not in git).
2. `.venv\Scripts\python -m pytest` -> all must pass.
3. `AOI-simulation.bat` (or `.venv\Scripts\python -m aoi --sim --browser`): simulated PLC, cameras, shopfloor, AI.
   Images go to `%USERPROFILE%\Desktop\AIPC_IPC_Testing\aoi_images` (`images_dir` in config.yaml, created
   if missing). To test a real AI PC from that PC: share `%USERPROFILE%\Desktop\AIPC_IPC_Testing` as
   `AIPC_IPC_Testing` (read/write for the AI PC's account), then follow `ai_pc_kit/README.md`.
4. In git for reference: `docs/NTUST_AOI_20261016與硬體團隊溝通.pptx` (hardware-team slides; naming
   `{P/N}_{S/N}_F|B` came from it).
   Not in git (stay on the first AOI PC `DESKTOP-TK5JKKE`): simulation DBs `data_sim*` (rebuilt by running),
   the test boards in `AIPC_IPC_Testing\aoi_images` (simulation makes new ones),
   the AI team's datasets `AIPC_IPC_Testing\data` (theirs), the old repo `NTUST_AOI` (own git repo).
   Nothing in the code needs them; simulation makes its own boards.

## 1. Goal

One Windows desktop program (NiceGUI native window) that replaces the old repo `..\NTUST_AOI`
(too complex, Docker, PostgreSQL). It runs the DB, talks to the PLC, triggers both cameras, shows
images and results to the operator, and hands each board to a separate AI PC.
The team "vibe codes": keep it simple, one program, easy to maintain. No Docker, no extra servers.

## 2. State: works end to end in simulation

| Part | State |
|---|---|
| App (NiceGUI native, SQLite, 1 worker thread for PLC/cameras) | done, `python -m aoi [--sim] [--no-sim-ai] [--browser]` |
| PLC (SLMP 3E binary, FX5U) + simulated PLC | done; **register map partly TBD** (config.yaml) |
| Cameras | **simulated only**; real driver not written |
| Shopfloor lookup (HTTP) + simulated shopfloor, manual mode (S/N + P/N + size) | done |
| Folder layout agreed with AI team | done (see 3) |
| AI PC contract (1 job per board, 5 result files, `done`) | done, tested over UNC share from this PC |
| AI PC kit `ai_pc_kit/` (worker, setup/run .bat, README) | done; `detect()` is a stub (`--fake` = random defects) |
| Operator UI: Run / History / Devices / Settings, AI result panel (detected/stitched F+B) | done |
| Tests | `.venv\Scripts\python -m pytest` -> **11 passed** |
| Real AI PC on another machine | **not tested yet** (only from the AOI PC itself via `\\DESKTOP-TK5JKKE\...`) |
| git | GitHub `MuoiVung/NTUST_AOI_2`, branch `main` (test data, .venv not in git) |

## 3. Decisions taken (do not re-discuss)

- Architecture: NiceGUI (native window, also browsable at `http://<pc>:8080`) + SQLite. No Docker.
- AI PC **pulls**: `GET /api/ai/jobs/next` every 1 s -> job; never the AOI PC calling the AI PC.
- One board = one job, sent only after PLC ALL DONE + image count OK.
- Images live in a shared folder, AI reads them by path:
  ```
  \\<AOI-PC>\AIPC_IPC_Testing\aoi_images\          (local: %USERPROFILE%\Desktop\AIPC_IPC_Testing\aoi_images)
      {P/N}_{S/N}\
          {P/N}_{S/N}_F\{S/N}_r1c1.png ...     row/col start at 1 (AI team's data does this)
          {P/N}_{S/N}_B\...
          {P/N}_{S/N}_RESULT\                  AI PC writes 5 files, then POST /api/ai/jobs/<id>/done
      {P/N}_{S/N}_2\                           same board again
  ```
  `AIPC_IPC_Testing\data\` belongs to the AI team (their datasets): the app must not write there.
- Images PNG. P/N = product code from the shopfloor.
- Simulation also writes into `aoi_images` (`images_dir` in config.yaml) so the AI PC can be tested.

## 4. Open items (next steps)

1. **AI result files**: the user will provide the final names + result.json format.
   Now provisional: `{base}_result.json`, `{base}_F|B_stitched.png`, `{base}_F|B_detected.png`.
   Change `RESULT_FILES` in `src/aoi/storage.py`, `parse_result_json` in `src/aoi/api.py`,
   `run_board` in `ai_pc_kit/ai_worker.py`, and the tests.
2. **P/N field**: which shopfloor field is the product code (now `P_NO`, `src/aoi/integrations/shopfloor.py`).
3. **Test with the real AI PC / laptop** on the same network: steps in `ai_pc_kit/README.md`
   (AOI PC: `AOI-simulation-real-AI.bat`; AI PC: `run-fake-model.bat`, IP of this PC on Wi-Fi was 192.168.25.118).
4. **PLC register map** entries marked TBD in `config.yaml` (hardware team). Status 3 = ALL DONE is TBD.
5. **Real camera driver** in `src/aoi/devices/camera.py` (class with open/close/ready/capture).
6. Barcode step from the slide (`{P/N}_barcode/{S/N}_barcode.png`, AI reads S/N) - not built; S/N is scanned/typed.
7. Network: this PC's Ethernet is 192.168.125.55 = the PLC IP in config.yaml -> change before connecting the real PLC.
8. Optional: package as one .exe (`run_aoi.py` is the entry).

## 5. How to check quickly

```
cd <repo folder>
.venv\Scripts\python -m pytest
.venv\Scripts\python -m aoi --sim --browser          # built-in fake AI, open http://127.0.0.1:8080, S/N C26602074
.venv\Scripts\python -m aoi --sim --no-sim-ai --browser
ai_pc_kit\..\.venv\Scripts\python ai_pc_kit\ai_worker.py --server http://127.0.0.1:8080 --fake
```
Simulated S/Ns: `C26602074`, `SN24_TEST`, `BOARD_A_V2`, any 9-digit number (e.g. 250052892).

## 6. Leftovers / gotchas

- `data_sim\` = simulation DB/thumbs/logs; `data_sim_old_layout\` = data from the old folder layout (can be deleted).
- The old repo `..\NTUST_AOI` has uncommitted changes of the user (branch feat/ui-loading-and-fixes): do not touch.
- When editing files with backslashes from Bash heredocs, escapes get mangled (`\a` -> bell). Use the Edit/Write
  tools or a script file.
- Diagram of the pipeline for the team: `docs/AOI_pipeline.png` / `.svg`.
