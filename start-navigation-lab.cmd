@echo off
setlocal DisableDelayedExpansion
cd /d "%~dp0"
set "PY=runtime\python.exe"
if not exist "%PY%" set "PY=.venv\Scripts\python.exe"
if not exist "%PY%" (
  echo See docs\navigation-campaign.md for setup.
  pause
  exit /b 1
)
if not defined NAV2_TRIAGE_RUNS (
  set "NAV2_TRIAGE_RUNS=runs"
  if exist F:\Nav2Lab\runs\ set "NAV2_TRIAGE_RUNS=F:\Nav2Lab\runs"
)
set "OUT=%NAV2_TRIAGE_RUNS%\navigation-lab-dev33"
if not "%~1"=="" set "OUT=%~f1"
if not exist "%OUT%\workbench.sqlite" (
  echo Preparing offline case A03...
  "%PY%" -I -B -X utf8 scripts\accept_capture.py --output "%OUT%"
  if errorlevel 1 (
    pause
    exit /b 1
  )
)
set "NAV2_TRIAGE_NAVIGATION_ROOT=%CD%"
echo Navigation lab "%OUT%"
echo Use the printed local address and one-time code. Open A03 and select Experiments.
echo Only an explicit approval starts the isolated simulations.
"%PY%" -I -B -X utf8 -c "from nav2_triage.bootstrap import main; raise SystemExit(main())" serve --db "%OUT%\workbench.sqlite" --port 8768
if errorlevel 1 pause
