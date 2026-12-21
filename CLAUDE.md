# Rules for AI coding assistants (and humans)

Keep this app ONE program. Read STATUS.md (where the work stands, open items)
and README.md first. Update STATUS.md when you finish a piece of work, and commit +
push it with the work, so the next person / PC / Claude session continues from it.

- **Answer the user in Vietnamese.** The team vibe-codes: prefer the simplest design,
  explain plainly. The old repo NTUST_AOI is NOT the reference (too complex); its
  rules do not apply here.

- Never add another process, server, database server, Docker, Node.js or a
  separate frontend. UI = NiceGUI in `src/aoi/ui.py`; DB = SQLite via `db.py`.
- Only `core/workflow.py` (its worker thread) talks to the PLC and cameras.
  The UI and API read `workflow.snapshot()` / the database and send commands
  with `request_start / request_abort / request_reset`.
- All SQL / table changes go in `db.py`. All folder/file naming in `storage.py`.
  All machine settings in `config.yaml` + `config.py`. No hard-coded IPs or paths.
- New hardware = new class behind the existing interface (`devices/plc.py`
  RegisterBus, `devices/camera.py` Camera), plus a simulated version.
- The AI PC API belongs to the AI team (`integrations/ai_pc.py`); keep `sim/ai_sim.py` in step with it.
  Its token stays in the environment variable `AOI_API_TOKEN`: never in code, config, logs or git.
- Every change: run `.venv\Scripts\python -m pytest` (must pass) and try
  `.venv\Scripts\python -m aoi --sim --browser`. Add a test in `tests/` for new
  workflow behaviour; tests run fully in simulation.
- Pin dependency versions in `pyproject.toml`; NiceGUI is 4.x.
