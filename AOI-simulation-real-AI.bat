@echo off
rem Simulated PLC + cameras, but the AI part is done by a real AI PC / laptop running ai_pc_kit.
cd /d "%~dp0"
start "" ".venv\Scripts\pythonw.exe" -m aoi --sim --no-sim-ai %*
