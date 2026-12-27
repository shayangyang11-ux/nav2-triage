@echo off
setlocal
cd /d "%~dp0"
if exist "runtime\python.exe" (
  "runtime\python.exe" -I -B -X utf8 -c "from nav2_triage.bootstrap import main;raise SystemExit(main())" serve --db workbench.sqlite
  if errorlevel 1 pause
  exit /b
)
if not exist ".venv\Scripts\nav2-triage.exe" (
  echo Install the local environment first. See README.md or START-HERE.md.
  pause
  exit /b 1
)
echo Open the printed workbench URL in your browser and enter the one-time code.
echo Leave this terminal open. Press Ctrl+C to stop the local service.
".venv\Scripts\nav2-triage.exe" serve --db workbench.sqlite
if errorlevel 1 pause
