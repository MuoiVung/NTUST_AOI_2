# Progress – what is done so far

**English** · [Tiếng Việt](PROGRESS.vi.md) · Updated **2026-12-22**

This file is for someone new to the project. It answers three questions:

- what works today,
- what has been tested on the real machine,
- what is still missing.

For how the code works, read [README.md](README.md). For the detailed working notes used by
developers (gotchas, exact open items), read [STATUS.md](STATUS.md).

---

## 1. Summary in 30 seconds

- ✅ **The app works end to end in simulation** (no hardware needed).
- ✅ **A full board was inspected on the real machine on 2026-12-11** with the real PLC and both real cameras:
  9 points, 18 images, handshake OK.
- ✅ The app works with the **real AI PC**: first 2 boards on 2026-12-21 with real PLC, cameras and AI PC.
- ⏳ Still missing:
  - testing with the real AI PC,
  - a few PLC signals (PLC team),
  - better camera settings (lighting).

---

## 2. Status by part

Legend: ✅ done and tested · 🟡 done, needs more testing or tuning · ⏳ not done yet

| Part | Status | Notes |
|---|---|---|
| App skeleton: one program, NiceGUI window + browser, SQLite | ✅ | `python -m aoi`, no Docker or server |
| Simulation of everything (PLC, cameras, shopfloor, AI PC) | ✅ | `AOI-simulation.bat` / `--sim` |
| Operator UI: Run / History / Devices / Settings | ✅ | Run tab redesigned 2026-12-11 (see 3.6) |
| Shopfloor lookup by S/N, or P/N and size typed | 🟡 | works with the simulated shopfloor; **real shopfloor not tested**; P/N field to confirm |
| Image folder layout agreed with the AI team | ✅ | `{P/N}_{S/N}_T\{S/N}_r1c1.png` |
| Real PLC (FX5U, SLMP) | ✅ | full board done 2026-12-11; register map follows the PLC team's Excel |
| PLC heartbeat (M1500) + link status (D1800) | ✅ | own thread every 0.5 s, shown in Devices |
| Real IDS cameras (TOP + BOTTOM) | ✅ | parallel capture ~1.4 s per point; PNG 4504×4504 |
| Camera settings file loaded at every start | ✅ | `camera_settings/*.cset` |
| Camera image quality (exposure, gain, white balance) | 🟡 | exposure 170–344 ms and gain 8–9 are too high; white balance auto on BOTTOM → tune the lighting |
| AI PC over HTTP (`windows_ipc`): stop / start / scan, results from `done\{P/N}\{S/N}` | ✅ | first 2 real boards 2026-12-21 (P/N `board14_01`, 3x2, FOV 55) |
| Auto / Manual with simulated AI PC, shopfloor, PLC, camera (Settings) | ✅ | switched without a restart |
| Real AI model | 🟡 | on the AI PC (AI team) |
| More tests with the real AI PC | 🟡 | still to try: same S/N again, Stop / closing while running, another P/N |
| AI result files / `result.json` format | ✅ | from the AI team's sample |
| Automated tests | ✅ | `pytest`: 91 tests, all pass, all in simulation |
| Copy images to NAS/server, DB changes for production | ⏳ | only discussed (`docs/thao_luan/02`, `03`) |
| Package as one .exe | ⏳ | optional |

---

## 3. Timeline – what was done

### 3.1 Up to 2026-12-03 – requirements

- Agreed the flow with the hardware team (`docs/flow-note-2026-12-03.txt`, slides in `docs/`):
  1. The PC is the master.
  2. Scan the S/N, then get the PCB size from the shopfloor.
  3. The PLC computes the capture points and asks the PC to capture at each one.
  4. The AI checks the board afterwards.

### 3.2 2026-12-09 – first version (simulation)

- Replaced the old, complex repo (`NTUST_AOI`: Docker, PostgreSQL) with **one simple program**.
- Built the whole pipeline as one state machine (`core/workflow.py`), with:
  - the SLMP PLC client,
  - simulated PLC, cameras, shopfloor and AI PC,
  - the SQLite database,
  - the operator UI,
  - the AI PC job API ("pull": the AI PC asks for work).
- Agreed the image folder layout with the AI team. Built `ai_pc_kit/` for the AI PC.
- Pushed to GitHub (`MuoiVung/NTUST_AOI_2`). Wrote STATUS.md so other PCs and people can continue.

### 3.3 2026-12-11 – discussion notes

- `docs/thao_luan/` (Vietnamese) holds three discussion notes:
  1. PLC + camera integration,
  2. DB changes before production,
  3. image storage on NAS/server.

### 3.4 2026-12-11 – real cameras

- New camera module `devices/ids_camera.py` for the 2 IDS U3-399xCP-C cameras:
  - finds each camera by its serial number,
  - captures with a software trigger,
  - saves PNG files in the agreed layout.
  It is easy to replace: any class with `open / close / ready / capture` works.
- Camera test tool `python -m aoi.camtest`, so the cameras can be tested without the PLC or the UI.
- On exit the camera is set back to free-run, so IDS peak Cockpit shows an image again.
- **Camera settings files** `camera_settings/TOP.cset` and `BOTTOM.cset` hold the settings read from the
  cameras. They are loaded at every camera open, and settings made in Cockpit are no longer lost on power-off.
  Update them with `python -m aoi.camtest --save-settings`.

### 3.5 2026-12-11 – real PLC, first full board

- Read the PLC team's register Excel and their ladder program (GX Works3). **The Excel is the reference**,
  because the ladder is still in development.
- New `ExcelPlcLink` for the real handshake:
  - START pulse on M10,
  - capture request M1000, capture done M1005,
  - point number D922, total points D920,
  - row/col computed from the zig-zag path.
- Heartbeat M1500 moved to its own thread, so it keeps running while the cameras capture. D1800 (link OK or
  timeout) is shown in the Devices tab.
- **Result: one full board on the real machine.** 9 points, 18 real images, every point confirmed with
  M1000/M1005.

### 3.6 2026-12-11 – improvements after the real test

- **Parallel capture:** both cameras shoot at the same time (≈1.4 s per point instead of ≈3 s).
  Order at each point: shoot → files saved → DB written → only then M1005 to the PLC.
- **Mock AI PC switch:** a fake AI PC built into the app, for when no AI PC is connected. Made faster:
  ≈12 s per board instead of ≈75 s.
- **Abort fixed:** Abort now also cancels a board that is waiting for the AI. Before, it stayed on
  "AI checking".
- **Run tab redesigned:**
  - board input on one horizontal line at the top,
  - status line below it,
  - two fixed-height, scrollable columns F and B,
  - every image tile 180×180 px.
- AI result images (stitched/detected) are not shown in the UI for now (decision of 2026-12-11).
- Documentation: README in English and Vietnamese, plus this progress file.

### 3.7 2026-12-21 – new AI PC link (`windows_ipc`)

- The app now calls the AI PC: `stop` → `start` for a new P/N, only `scan` for the same P/N. The PLC starts after the
  AI PC confirms the S/N.
- Results (4 stitched images, OK/NG per photo) come from `done\{P/N}\{S/N}\` (windows_ipc v3) and are shown in Run and
  History.
- Same board again: the AI PC gives the round (`{S/N}_2`, `_3`…); photos go to `_T_2` / `_B_2`, results to `{S/N}_2`.
  Stop / closing the app deletes the photos of the unfinished board; after an error they stay until it runs again.
- Settings: admin password; FOV is sent to the PLC (D990) on Save; Auto / Manual with a
  "Simulate" switch for AI PC, shopfloor, PLC and camera, and the AI wait time are here too. Kept after a restart, locked while a board is running.
- Each run also stores which parts were simulated, and the grid. Low disk space shows a warning.
- Yes/No warning on Stop or when closing the app before the AI has finished; closing sends `stop`.
- The old "AI PC asks for jobs" API was removed; `ai_pc_kit/` is obsolete.

### 3.8 2026-12-22 – safer capture, log files, disk space

- A skipped point, or a machine that moves while the photos are taken, is found and shown at once; the machine still
  finishes its route and the board gets no AI result.
- One log file per day with the time of every step; days to keep are set in Settings (90).
- Original photos are kept for the newest 5 boards only; result, stitched images and previews always stay.
- Faster capture: preview made from memory; photos as BMP possible (Settings; tried with the AI PC: 1.9 s per point instead of 4.1 s).
- Auto can run with a simulated shopfloor (P/N and size typed once).
- Barcode scanner: Auto starts the board by itself, Manual fills in the S/N; digits only.
- A camera failure no longer leaves the machine waiting in the middle of a board; PLC and cameras show their own state.
- First real board with the new version 2026-12-22 (3x2, NG, no false alarm); photo clean-up of 5 boards tested in simulation.

---

## 4. Not done yet – who does what

| Item | Owner | Where in the code |
|---|---|---|
| Confirm the open AI questions (STATUS.md, section 4) | AI team | `integrations/ai_pc.py`, `storage.py` |
| Same S/N again, Stop and another P/N with the real AI PC; S/Ns with letters | AOI + AI team | README 5.6 |
| Add START bit, ALL DONE, row/col to the register Excel; finish the ladder | PLC team | `config.yaml`, `ExcelPlcLink` |
| Better lighting, then fixed exposure / gain / white balance | hardware + AOI | `camera_settings/`, README 5.5 |
| Confirm which shopfloor field holds the P/N; test the real shopfloor | AOI + IT | `integrations/shopfloor.py` |
| DB changes before production, copy images to NAS/server | AOI | `docs/thao_luan/02`, `03` |
| Read the S/N with a camera (barcode), package as .exe | later / optional | – |

Important limits to know:

- The **Stop** button (was "Abort") does not stop the PLC motion. Use the HMI or E-stop.
- The PLC accepts **only one** connection. While the app runs, no other tool can connect to it.
- Only **one program** can use a camera at a time: close IDS peak Cockpit before starting the app.

---

## 5. Keep this file up to date

When a piece of work is finished, add one line to section 3 and update the tables in sections 2 and 4.
Update **both** `PROGRESS.md` and `PROGRESS.vi.md`, and also [STATUS.md](STATUS.md).
