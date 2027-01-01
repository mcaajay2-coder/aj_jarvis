@echo off
setlocal
cd /d "%~dp0"
if exist "release\AJ JARVIS\AJ JARVIS.exe" (
  start "" "release\AJ JARVIS\AJ JARVIS.exe"
  exit /b
)
if exist ".venv\Scripts\pythonw.exe" (
  start "" ".venv\Scripts\pythonw.exe" "launch_jarvis.py"
  exit /b
)
echo Run scripts\setup-jarvis.ps1 in PowerShell first.
pause
