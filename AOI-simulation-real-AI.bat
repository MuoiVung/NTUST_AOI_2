@echo off
rem Simulated PLC + cameras, but the AI part is done by the real AI PC (needs AOI_API_TOKEN).
cd /d "%~dp0"
start "" ".venv\Scripts\pythonw.exe" -m aoi --sim --no-sim-ai %*
