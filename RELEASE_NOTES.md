# Release notes

**English** · [Tiếng Việt](RELEASE_NOTES.vi.md)

What changed between versions, newest first. The numbers were given on 2026-12-22 to the existing commits; before that only
`0.1.0` was used. From now on: raise `version` in `pyproject.toml` and add a section here (both languages).

| Version | Date | Commit | In one line |
|---|---|---|---|
| **0.5.0** | 2026-12-22 | the one that adds this file | Faster capture, scanner, Auto with simulated shopfloor, camera failures handled |
| 0.4.0 | 2026-12-22 | `49677c5` | Skipped points found, daily log, old photos deleted |
| 0.3.1 | 2026-12-21 | `80e643f` | Photos shown as they lie on the board |
| 0.3.0 | 2026-12-21 | `0a65a09` | Real AI PC over HTTP, Auto / Manual, admin settings |
| 0.2.0 | 2026-12-11 | `5905335`, `83446cd` | Real PLC and IDS cameras, first full board, desktop icon |
| 0.1.0 | 2026-12-09 | `ad90837` | First version, simulation only |

---

## 0.5.0 – 2026-12-22 (compared with 0.4.0)

**New**

- **BMP photos:** Settings → Camera photos: PNG or BMP. BMP is saved much faster but is larger (~61 MB per photo). The default is PNG.
- **Barcode scanner** (USB, works as a keyboard). Auto: a scan starts the board. Manual: a scan fills in the S/N.
- **Auto with a simulated shopfloor**, to try the whole line before the shopfloor is connected. AI PC, PLC and cameras are always real in Auto.
- `shopfloor.simulated_boards` in `config.yaml`: P/N and size that the simulated shopfloor answers for an S/N.

**Changed**

- The preview is made from the photo in memory, the file is not read again.
- PLC and cameras connect separately, cameras first; the screen names the one that is missing. Before, the heartbeat could be
  3.3 s late at the start.
- **S/N: digits only**, scanned or typed. S/Ns with letters are refused.

**Fixed**

- A camera failure no longer leaves the machine waiting in the middle of a board: it finishes its route, then the app shows ERROR.
- A BMP that was not written completely (disk full) is reported as an error.
- `/api/runs/<id>`: `side` of a photo was wrong for a repeated board.

**Measured on the real machine** (6 points, one board per row)

| Version, format | Per point | Capture | Start to result |
|---|---|---|---|
| 0.4.0, PNG | 4.1 s | 29.8 s | 42.8 s |
| 0.5.0, PNG | 3.3 s | 25.2 s | 40.0 s |
| 0.5.0, BMP | 1.9 s | 16.5 s | 28.6 s |

**Not confirmed yet**

- The real scanner was not recognised as a scan in the first try; the time limit was then widened, not tried again with the scanner.
- A camera failure in the middle of a board was only tested in simulation.
- The real shopfloor is not connected: the URL in `config.yaml` is a placeholder.
- Both 0.5.0 boards got NG on all 12 photos. The photos are fine; the AI model still has to be trained again (AI team).

## 0.4.0 – 2026-12-22 (compared with 0.3.1)

- A point that the PLC skipped, or left while the photos were taken, is reported at once. The machine finishes its route and the
  board gets no AI result.
- TOP and BOTTOM photo records are written together or not at all.
- One log file per day with the time of every step and slow PLC requests. Days to keep: Settings (default 90), at most 1 GB.
- Original photos are kept for the newest 5 boards (`keep_photos_boards`). Results, stitched images and previews stay.

## 0.3.1 – 2026-12-21 (compared with 0.3.0)

- Photos are turned on the screen so that neighbours fit together (`view_rotate`, `view_flip_rows`). Files and names do not change.
- The grid shows all positions from the first photo; the large photo fits the screen.

## 0.3.0 – 2026-12-21 (compared with 0.2.0)

- The app calls the AI PC over HTTP (`windows_ipc` v3) and reads the results from `done\{P/N}\{inspection ID}`. The old API,
  where the AI PC asked for jobs, is removed; `ai_pc_kit/` is obsolete.
- Same S/N again: numbered rounds (`_T_2` / `_B_2`, `{S/N}_2`).
- Stop, or closing the app, deletes the photos of the unfinished board.
- Settings: admin password, FOV sent to the PLC (D990), AI wait time, Auto / Manual with simulated parts.
- First two boards with the real PLC, cameras and AI PC.

## 0.2.0 – 2026-12-11 (compared with 0.1.0)

- Real PLC (Excel register map, M1000 / M1005) and heartbeat M1500 in its own thread.
- Real IDS cameras, both at the same time; settings files `camera_settings/*.cset`; test tool `python -m aoi.camtest`.
- Run screen redesigned; Abort also cancels a board that waits for the AI.
- Desktop icon; a second copy of the app refuses to start.
- First full board on the real machine: 9 points, 18 photos.

## 0.1.0 – 2026-12-09

- First version: one program with PLC, cameras, shopfloor, SQLite, operator screen and AI PC, all in simulation.
