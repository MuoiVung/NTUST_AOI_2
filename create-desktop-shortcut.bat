@echo off
rem Creates the "NTUST AOI" icon on this user's Desktop (same as AOI.bat; real or simulated devices are chosen in Settings).
rem Run once per PC / user, after setup.bat. Safe to run again (it just overwrites the icon).
cd /d "%~dp0"
if not exist ".venv\Scripts\pythonw.exe" (
    echo .venv not found - run setup.bat first.
    pause
    exit /b 1
)
powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$app = (Resolve-Path '.').Path;" ^
  "$desk = [Environment]::GetFolderPath('Desktop');" ^
  "$s = (New-Object -ComObject WScript.Shell).CreateShortcut((Join-Path $desk 'NTUST AOI.lnk'));" ^
  "$s.TargetPath = Join-Path $app '.venv\Scripts\pythonw.exe';" ^
  "$s.Arguments = '-m aoi';" ^
  "$s.WorkingDirectory = $app;" ^
  "$s.IconLocation = (Join-Path $app 'assets\aoi.ico') + ',0';" ^
  "$s.Description = 'NTUST AOI inspection app (Auto or Manual: see Settings)';" ^
  "$s.Save();" ^
  "Write-Host ('Created: ' + (Join-Path $desk 'NTUST AOI.lnk'))"
if errorlevel 1 (
    echo FAILED to create the shortcut.
    pause
    exit /b 1
)
exit /b 0
