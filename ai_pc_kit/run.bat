@echo off
rem Start the AI worker. The first time it asks for the AOI PC IP and remembers it in server.txt
rem (delete server.txt to change it). Extra options are passed on, e.g.  run.bat --fake
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" call setup.bat
if not exist ".venv\Scripts\python.exe" exit /b 1
if exist server.txt goto :run
set /p IP=AOI PC IP address (example 192.168.25.118): 
echo http://%IP%:8080> server.txt
:run
set /p SERVER=<server.txt
".venv\Scripts\python.exe" ai_worker.py --server %SERVER% %*
pause
