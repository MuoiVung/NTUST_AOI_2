@echo off
rem Double-click to start the AOI app (real PLC / cameras).
cd /d "%~dp0"
start "" ".venv\Scripts\pythonw.exe" -m aoi %*
