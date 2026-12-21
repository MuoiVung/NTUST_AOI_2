> **OBSOLETE since 2026-12-21.** The app now calls the AI team's `windows_ipc` API (`src/aoi/integrations/ai_pc.py`).
> This kit no longer works with the app.

# AI PC kit

Copy this folder to the AI PC. One board = one job.

## Folders (on the AOI PC, shared as `\\<AOI-PC>\AIPC_IPC_Testing`; the AOI app writes only in `aoi_images`, next to the AI team's `data`)

```
\\<AOI-PC>\AIPC_IPC_Testing\aoi_images\
    {P/N}_{S/N}\                                 one board  (= folder_path of the job)
        {P/N}_{S/N}_F\{S/N}_r1c1.png ...          front patches, row/col start at 1
        {P/N}_{S/N}_B\{S/N}_r1c1.png ...          back patches
        {P/N}_{S/N}_RESULT\                       the AI PC writes 5 files here, OK or NG:
            {P/N}_{S/N}_result.json
            {P/N}_{S/N}_F_stitched.png            front patches stitched
            {P/N}_{S/N}_B_stitched.png
            {P/N}_{S/N}_F_detected.png            stitched + defects marked
            {P/N}_{S/N}_B_detected.png
    {P/N}_{S/N}_2\                                same board inspected again
```
Example: `board14_test0629_512_250052892\board14_test0629_512_250052892_F\250052892_r1c1.png`

## The signal

| Step | Who | What |
|---|---|---|
| 1 | AI PC | `GET http://<AOI-PC>:8080/api/ai/jobs/next` every 1 s. `204` = nothing. `200` = a board is ready: every image is already saved |
| 2 | AI PC | run the model on every image in `folders.F` and `folders.B` |
| 3 | AI PC | write the 5 files into `result_folder` (json last) |
| 4 | AI PC | `POST /api/ai/jobs/<job_id>/done` - the AOI PC checks the 5 files, reads the json, shows OK/NG |
|   |       | or `POST /api/ai/jobs/<job_id>/fail {"message": "..."}` if it cannot finish |

The job (step 1) contains, among others:
`job_id`, `folder_path`, `folders.F`, `folders.B`, `result_folder`, `result_files` (the 5 names),
`sn`, `p_no`, `image_count`, `deadline_sec` (answer within it, or the job is handed out again).

`done` replies `409` with the list of missing files if the 5 files are not all there, `422` if the json is wrong.

## result.json

Only `"result"` is required (`OK`/`NG`; `GOOD`/`PASS` also mean OK).

```json
{
  "result": "NG",
  "model_version": "v1.2",
  "F": {"result": "OK", "defects": []},
  "B": {"result": "NG", "defects": [
        {"image": "250052892_r2c3.png", "type": "missing", "score": 0.93, "bbox": [x, y, w, h]}]}
}
```
A defect with `"image"` turns that patch red on the operator screen.

## Steps

1. AI PC and AOI PC on the same network. On the AI PC, File Explorer must open
   `\\<AOI-PC-IP>\AIPC_IPC_Testing\aoi_images` (log in with the AOI PC's account if asked).
2. `setup.bat` once (Python 3.10+ with "Add to PATH").
3. AOI PC: start `AOI-simulation-real-AI.bat` (or `AOI.bat` on the machine).
4. AI PC: `run-fake-model.bat` (random defects), type the AOI PC IP the first time (kept in `server.txt`).
5. AOI PC: start a run. The worker prints `job ...: {P/N}_{S/N} -> NG (4 s)`; the app shows the result and the
   detected images.
6. Real model: put it in `detect()` in `ai_worker.py` (defects of one patch, in its pixels, empty = OK),
   `.venv\Scripts\pip install ...` its libraries, then use `run.bat`.
   Or keep your own program: it only has to do steps 1-4 above.

## Problems

| Symptom | Fix |
|---|---|
| `cannot reach the AOI PC` | wrong IP / not same network / AOI app not running |
| `cannot open \\...` | share not reachable from the AI PC: check step 1 |
| `done -> 409 missing` | not all 5 files written, or wrong names (see `result_files` in the job) |
| job never comes | the AOI app runs with the built-in fake AI (`AOI-simulation.bat`); use `AOI-simulation-real-AI.bat` |
