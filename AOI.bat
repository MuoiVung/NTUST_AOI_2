@echo off
rem Double-click to start the AOI app. Real or simulated devices: Settings, Auto / Manual.
cd /d "%~dp0"
start "" ".venv\Scripts\pythonw.exe" -m aoi %*
