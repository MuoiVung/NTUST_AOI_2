@echo off
rem One-time setup on the AI PC / laptop: makes .venv here and installs Pillow.
rem Real model libraries go in the same venv:  .venv\Scripts\pip install torch ultralytics ...
cd /d "%~dp0"
where python >nul 2>nul || goto :nopython
python -m venv .venv || goto :error
".venv\Scripts\python.exe" -m pip install --upgrade pip pillow || goto :error
echo Setup done.
exit /b 0
:nopython
echo Python 3.10+ is not installed. Install it from python.org and tick "Add python.exe to PATH".
pause
exit /b 1
:error
echo Setup FAILED.
pause
exit /b 1
