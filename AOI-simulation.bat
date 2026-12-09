@echo off
rem Double-click to start the AOI app in simulation mode (no PLC, cameras or AI PC needed).
cd /d "%~dp0"
start "" ".venv\Scripts\pythonw.exe" -m aoi --sim %*
