@echo off
setlocal
cd /d "%~dp0"
set "PY=runtime\python.exe"
if not exist "%PY%" set "PY=.venv\Scripts\python.exe"
if not exist "%PY%" (
  echo Install the preview wheel or use the Windows portable package.
  pause
  exit /b 1
)
set "OUT=runs\lab-%RANDOM%-%RANDOM%"
echo Preparing a separate synthetic experiment workspace...
"%PY%" -I -B -X utf8 scripts\accept_capture.py --output "%OUT%"
if errorlevel 1 (
  pause
  exit /b 1
)
echo Workspace: %OUT%\workbench.sqlite
echo Open the printed local address, enter the one-time code and open the A03 case.
echo Keep this terminal open. Press Ctrl+C to stop the workbench.
"%PY%" -I -B -X utf8 -c "from nav2_triage.bootstrap import main; raise SystemExit(main())" serve --db "%OUT%\workbench.sqlite" --port 8767
if errorlevel 1 pause
