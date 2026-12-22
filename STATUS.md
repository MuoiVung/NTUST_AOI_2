# STATUS - read this first when continuing in a new session

Updated: 2026-12-22. Code, layout and contract details: `README.md` (English) / `README.vi.md` (Vietnamese,
same content - keep both in step), `ai_pc_kit/README.md`, `CLAUDE.md`.
Version history: `RELEASE_NOTES.md` / `RELEASE_NOTES.vi.md` (now 0.5.0; raise `version` in pyproject.toml with it).
Progress for newcomers (what is done, timeline, who does what): `PROGRESS.md` / `PROGRESS.vi.md` - update both too.
Repo: https://github.com/MuoiVung/NTUST_AOI_2 (branch `main`). Background: `docs/` (pipeline diagram,
flow note of 2026-12-03). The user answers/wants answers in **Vietnamese**.

## 0. Continue on another PC (after `git clone`)

1. Python 3.10+ (tested 3.11) on PATH, then `setup.bat` (creates `.venv`; it is not in git).
2. `.venv\Scripts\python -m pytest` -> all must pass.
3. `AOI-simulation.bat` (or `.venv\Scripts\python -m aoi --sim --browser`): simulated PLC, cameras, shopfloor, AI.
   Images go to `%USERPROFILE%\Desktop\AIPC_IPC_Testing\aoi_images` (`images_dir` in config.yaml, created
   if missing). To test a real AI PC from that PC: share `%USERPROFILE%\Desktop\AIPC_IPC_Testing` as
   `AIPC_IPC_Testing` (read/write for the AI PC's account), then set `AOI_API_TOKEN` (README 5.6).
4. In git for reference: `docs/NTUST_AOI_20261016與硬體團隊溝通.pptx` (hardware-team slides; naming
   `{P/N}_{S/N}_F|B` came from it; F is T since windows_ipc v3).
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
| Cameras | IDS driver `src/aoi/devices/ids_camera.py` (type `ids` in config.yaml, software trigger, PNG); test tool `python -m aoi.camtest`; `--sim --real-cameras` = sim PLC + real cameras. **Not yet tested with a real capture** (Cockpit held the camera; BOTTOM 4110081259 was unplugged on 2026-12-11) |
| Shopfloor lookup (HTTP) + simulated shopfloor (P/N + size typed) | done |
| Folder layout agreed with AI team | done (see 3) |
| AI PC link (`integrations/ai_pc.py`, windows_ipc API) | done 2026-12-21, works with the real AI PC (first boards) |
| `ai_pc_kit/` | obsolete (old pull design), can be deleted |
| Operator UI: Run / History / Devices / Settings, AI result panel (detected/stitched F+B) | done |
| Tests | `.venv\Scripts\python -m pytest` -> **91 passed** |
| Auto / Manual (`simulation.py`, Settings) | Manual: AI PC, shopfloor, PLC, camera each real or simulated, swapped live (`Workflow._swap_devices`). Used with only the shopfloor simulated, the rest real |
| Real PLC (protocol `excel`, `ExcelPlcLink`) | **first full board done 2026-12-11**: 9 points, 18 real images, M1000/M1005 handshake, START pulse M10 |
| Real AI PC | **first 2 boards done 2026-12-21** (real PLC, cameras and AI PC; P/N `board14_01`, 3x2, FOV 55): one NG, one OK, ~7 s from the last photo to the result; second board with scan only |
| git | GitHub `MuoiVung/NTUST_AOI_2`, branch `main` (test data, .venv not in git) |

## 3. Decisions taken (do not re-discuss)

- Architecture: NiceGUI (native window, also browsable at `http://<pc>:8080`) + SQLite. No Docker.
- **AI PC flow (user, 2026-12-21; replaces the old "AI PC pulls jobs" design):** the app calls the AI team's
  `windows_ipc` API. New P/N / mode / grid or first board: stop -> idle -> start -> ready; same P/N: only scan.
  Wait until the AI PC reports the S/N, then PLC START. x = D906, y = D914; NOT cross-checked with the AI PC.
  Settings (all) locked while running. Closing the app always sends stop. Yes/No popup on Stop / close
  before the result.
- **Folders follow the AI team's windows_ipc v3** (user, 2026-12-21): photos flat in `images_dir`, results in
  `results_dir\{P/N}\{S/N}`. Replaces the earlier `{P/N}_{S/N}\result`, `result_2` idea.
- **Same P/N + S/N again: rounds** (v3 and user, 2026-12-21; replaces all earlier ideas): `scan` answers with the inspection
  ID (`007`, `007_2` ...), photos go to `{P/N}_{S/N}_T_2` / `_B_2`, result to `done\{P/N}\007_2`, `board_name` = the ID.
  Photos of an unfinished board are deleted at once on Stop / closing the app (`Workflow._abort_run`, user 2026-12-21);
  after an ERROR they are kept until the same board runs again. Finished
  rounds and photos of unknown origin are never deleted.
- **FOV is owned by the Settings screen and sent to the PLC** (user, 2026-12-21): D990 on Save, again after a PLC
  restart (`Workflow._sync_fov`). The Excel has no writable FOV register: ask the PLC team to add D990. Not tried on
  the real PLC yet; the real DB still holds 40 mm while the ladder starts with 55.
- Settings need the admin password (one password, no accounts); auto-lock on leaving the tab or after 5 min.
- **Original photos are kept for the newest 5 boards** (user, 2026-12-22, `keep_photos_boards`; the oldest go when the 6th has its result; replaces "photos of finished rounds are
  never deleted"): OK and NG, also with the simulated AI PC. `Workflow._delete_photos`, column `runs.photos_deleted` (NULL = kept,
  0 = goes when newer boards come, 1 = deleted). Boards finished before that date have NULL and are not touched. Off: config.yaml.
- **Skipped point / PLC moved during the photos** (2026-12-22): error at once, but the app keeps sending M1005 so that the machine
  finishes its route (`Workflow._spoil_board`), else it would wait in the middle of the board. Idea from `..\optimization` (other
  developer's version, based on our code of 2026-12-11: its new PLC protocol and hardware setup screen are NOT taken over).
- Log files: one per day, days to keep in Settings (user: default 90).
- One board at a time: a run is active until its AI result (own choice, the AI readme recommends it).
- Two shared folders under `%USERPROFILE%\Desktop\AIPC_IPC_Testing`:
  ```
  aoi_images\{P/N}_{S/N}_T\{S/N}_r1c1.png ...  and  {P/N}_{S/N}_B\...      written by the app (they call it "data")
  done\{P/N}\{S/N}[_2]\result.json + 4 mosaics                                written by the AI PC, app reads only
  ```
  `AIPC_IPC_Testing\data\` belongs to the AI team (their datasets): the app must not write there.
- Images PNG. P/N = product code from the shopfloor.
- **Auto / Manual** (user, 2026-12-21): the word on the screen is "Simulate", not "Mock". The scan / test choice was removed
  from Settings: the app always sends the S/N, scanned or typed (`ai.barcode_mode` stays in config.yaml). Switching the
  simulation never writes the FOV to the PLC.
- **The simulated AI PC has its own folders** `mock_aoi_images` / `mock_done` (user, 2026-12-21). Simulation with the REAL AI PC
  (`--no-sim-ai`) writes into `aoi_images`, so the AI PC can be tested without the machine.

## 4. Open items (next steps)

0. **To try on the real machine** (2026-12-22): one 3x2 board (S/N 20261222001) ran without false alarm; still a 3x3 board and 6 boards in a row
   (photos of the first deleted). TIMING of that board: ~4.1 s per point = move 0.95, shot 0.5, save 1.75, preview 1.0. Since then: preview
   from memory (~0.05 s) and BMP (Settings -> Camera photos; IDS writer: 0.18 s against 0.97 s for one photo, pixels identical). Second board
   (2026122202, 15:42, still PNG): 3.4 s per point, capture 25.2 s instead of 29.8. Third board
   (240062839, 16:16, Auto, simulated shopfloor, BMP): 1.9 s per point, capture 16.5 s, start to result 28.6 s (42.8 s before); the AI PC read
   the BMPs. The cameras
   are opened before the PLC connects: the other way round M1500 was 3.3 s late and the PLC reported a lost PC (fixed: 3 starts without it).
   Scanner (`scanner.py`): the real Honeywell 1900 (third board) was not recognised as a scan (keys more than 50 ms
   apart, or another reason): limit now 100 ms, and every S/N writes a line `S/N keys` with the times into the log. Check that line; Auto also needs the real shopfloor URL. Also not tried on the machine: a
   camera failure in the middle of a board (the machine must go home). 2026-12-22 14:55 to 15:18 the BOTTOM camera did not open
   (`DevOpenDataStream`) after a PC restart; it recovered (user).
   Tell the AI team that the photos disappear after 5 boards (training needs them: `keep_photos_boards: all`).
1. **Ask the AI team** (repeat rounds, Stop and errors are only tested against `sim/ai_sim.py`):
   - Is `result.json` written last? (paths are in `transport_paths.json` on the AI PC; first runs worked)
   - v3 can also TRAIN a new P/N from this PC (`train`, readme_training_en.md): not built. It takes ALL photos of the P/N in
     the shared folder, also NG boards and simulated ones.
   - Mode test: the real AI PC takes the oldest board first, so leftover photos of ANOTHER stopped board can block it.
   - S/N: digits only (user, 2026-12-22); the screen refuses anything else, scanned or typed.
   - `board14_test0629_512` is a real P/N on the AI PC (user, 2026-12-21): which x, y? (`board14_test0629` is 8x4; 125 x 85 mm
     with FOV 55 gives 3x2)
   - real P/N list with x, y (the readme only names board12_test 4x3 and board14_test0629 8x4).
   - Network: the AI PC needs its OWN cable (AOI PC 192.168.50.1 <-> AI PC 192.168.50.2); PLC on the switch (192.168.125.x).
     Tried 2026-12-21 with the AI PC on the PLC's 100 Mbps switch: 3 of 3 boards failed "Image count mismatch" (points
     skipped), a board with the simulated AI PC was fine. Likely cause: the AI PC loads 2 x 61 MB per point, the "clear M1005"
     reaches the PLC late and the ladder takes the old M1005 for the next point. Ask the PLC team: the ladder resets M1005 itself.
   - Stitched images of the AI PC: right since 2026-12-22 (user). The app turns the photos on the screen only (`view_rotate` /
     `view_flip_rows`).
2. **P/N field**: which shopfloor field is the product code (now `P_NO`, `src/aoi/integrations/shopfloor.py`).
3. **Still to try with the real AI PC**: the same S/N again (`_2`), Stop while running, closing the app while running, another P/N.
   Real errors seen: 409 "Checkpoint requires x=3, y=2" = wrong FOV in Settings (40 gave 4x3, 55 gives 3x2); 503 "Transport
   folders unavailable" = wrong path in `transport_paths.json` on the AI PC. Real shopfloor URL in config.yaml is still a placeholder,
   so use "Simulate shopfloor", since 2026-12-22 also possible in Auto (user; `AUTO_PARTS`). S/N 240062839 = `board14_01`,
   125 x 85 in `simulated_boards` (config.yaml, user). Runs 33 (129 x 64) and 34 (125 x 85) got NG on all 12 photos,
   run 32 (same board) on 2: photos are fine, the board lay 1-2 mm further to one side and the AI marks the photo edges.
4. **PLC register map**: the Excel `PLC_Register_Map.xlsx` (PLC team, 2026-12-11) is the reference; their ladder `AOI_PLC.gx3` is still in development. config.yaml not yet changed to the Excel. Excel lacks START bit, ALL DONE, row/col; sizes D900/D908 + FOV D902/D910 are marked "PC read only" there. Notes: `docs/thao_luan/01_PLC_va_Camera.md`.
5. **Real cameras**: run `python -m aoi.camtest` with IDS peak Cockpit closed and both cameras plugged in; settings are saved to `camera_settings/*.cset` with `--save-settings` (done 2026-12-11; tune exposure/gain/white balance, see README 5.5). IDS packages: `pip install -e .[ids]`.
6. Barcode step from the slide (`{P/N}_barcode/{S/N}_barcode.png`, AI reads S/N) - not built; S/N is scanned/typed.
7. Network: this PC's Ethernet is 192.168.125.55 = the PLC IP in config.yaml -> change before connecting the real PLC.
8. Optional: package as one .exe (`run_aoi.py` is the entry).

## 5. How to check quickly

```
cd <repo folder>
.venv\Scripts\python -m pytest
.venv\Scripts\python -m aoi --sim --browser          # built-in fake AI, open http://127.0.0.1:8080, S/N 250052892
.venv\Scripts\python -m aoi --sim --no-sim-ai --browser
```
Simulated S/Ns: any 9-digit number (e.g. 250052892); demo boards `26602074`, `26602080`, `250052824` (24 photos). Digits only. A typed P/N containing UNKNOWN shows the 404 error.

## 6. Leftovers / gotchas

- `data_sim\` = simulation DB/thumbs/logs; `data_sim_old_layout\` = data from the old folder layout (can be deleted).
- The old repo `..\NTUST_AOI` was removed on 2026-12-18 (moved to the Recycle Bin of the AOI PC, with its uncommitted
  branch feat/ui-loading-and-fixes). `..\` (AOI_V12) now holds only `aoi_app`, the PLC ladder `AOI_PLC(1)\AOI_PLC.gx3`
  and the register map `PLC_Register_Map.xlsx` (the reference).
- When editing files with backslashes from Bash heredocs, escapes get mangled (`\a` -> bell). Use the Edit/Write
  tools or a script file.
- Diagram of the pipeline for the team: `docs/AOI_pipeline.png` / `.svg`.
- PLC heartbeat (M1500) runs in its own thread every 0.5 s, also while cameras capture; D1800 (1 OK / 2 timeout) is
  shown in Devices. The real PLC accepts only ONE SLMP connection on port 5000: while the app runs, other tools
  (scripts, GX Works3 over the same port) cannot connect.
- Each point: both cameras shoot in PARALLEL (~1.4 s with the real IDS cameras), then DB rows, then M1005.
  Stop (was "Abort"; status stays ABORTED) also works while waiting for the AI (sends stop, run ABORTED).
  AI result images are shown again since 2026-12-21 (toggle above the F / B columns, and History).
- Camera settings: `camera_settings/TOP.cset`, `BOTTOM.cset` (in git) are loaded at EVERY camera open (missing file =
  camera error). Update them: tune in IDS peak Cockpit, close it, `python -m aoi.camtest --save-settings`.
  Saved 2026-12-11: TOP exposure 170 ms gain 9; BOTTOM exposure 344 ms gain 8, white balance AUTO (Continuous).
- Closing the window during a board: `window_guard.py` runs inside NiceGUI's window process (start_args func) and hooks
  pywebview's `closing` event; tested on 2026-12-21 (No keeps the app, Yes ends it).
- API `/api/runs/<id>`: `side` of a photo comes from `images.side` (T / B). Before 2026-12-22 a repeated board gave the round number.
- History of a board inspected again: `store.current_images()` hides photos that a later run has overwritten.
- GitHub history of `main` was rewritten by the team (same content, other hashes): before the next push, put the local
  work on top of origin/main. Never force push.
