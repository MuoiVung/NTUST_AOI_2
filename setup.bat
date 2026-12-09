@echo off
rem First-time setup on a new PC: creates .venv and installs the app. Needs Python 3.10+ on PATH.
cd /d "%~dp0"
python -m venv .venv || goto :error
".venv\Scripts\python.exe" -m pip install --upgrade pip || goto :error
".venv\Scripts\python.exe" -m pip install -e ".[dev]" || goto :error
echo.
echo Setup done. Start with AOI.bat (real machine) or AOI-simulation.bat.
pause
exit /b 0
:error
echo Setup FAILED.
pause
exit /b 1
