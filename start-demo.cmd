@echo off
setlocal
cd /d "%~dp0"
set "PY=runtime\python.exe"
if not exist "%PY%" set "PY=.venv\Scripts\python.exe"
if not exist "%PY%" (
  echo Install the preview wheel first or use the Windows portable package.
  pause
  exit /b 1
)
echo Nav2 Triage - synthetic AMR-01 demo. Preparing two investigations...
echo Open the printed local URL and enter the one-time code. Press Ctrl+C to stop.
"%PY%" -I -B -X utf8 scripts\workbench_demo.py --output demo-workspace --serve
if errorlevel 1 pause
