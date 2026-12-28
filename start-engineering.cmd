@echo off
setlocal
cd /d "%~dp0"
set "PY=.venv\Scripts\python.exe"
if not exist "%PY%" (
  echo Install the source environment first. See docs\engineering-workbench.md.
  pause
  exit /b 1
)
set "DESK=runs\engineering-demo"
if /I "%~1"=="inquiry" set "DESK=runs\source-review"
set "NAV2_TRIAGE_NAVIGATION_ROOT="
set "NAV2_TRIAGE_PLANNER=offline"
set "NAV2_TRIAGE_ENGINEERING=%DESK%\project.json"
if not exist "%DESK%" (
  echo Preparing the synthetic investigation and verifying three recorded versions...
  "%PY%" -B -X utf8 -m scripts.engineering_catalog --demo --output "%DESK%"
  if errorlevel 1 goto failed
)
if not exist "%DESK%\desk.sqlite" goto failed
if not exist "%NAV2_TRIAGE_ENGINEERING%" goto failed
echo Open the printed local URL and enter the one-time code. Press Ctrl+C to stop.
"%PY%" -I -B -X utf8 -c "from nav2_triage.bootstrap import main;raise SystemExit(main())" serve --db "%DESK%\desk.sqlite" --port 8766
if not errorlevel 1 exit /b 0
:failed
echo Unable to open the isolated demo. See docs\engineering-workbench.md.
pause
exit /b 1
