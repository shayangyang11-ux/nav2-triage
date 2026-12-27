@echo off
setlocal DisableDelayedExpansion
cd /d "%~dp0"
set "PY=runtime\python.exe"
if not exist "%PY%" set "PY=.venv\Scripts\python.exe"
if not exist "%PY%" (
  echo Install the wheel or use the portable package. See docs\navigation-bench.md.
  pause
  exit /b 1
)
if not defined NAV2_TRIAGE_RUNS (
  set "NAV2_TRIAGE_RUNS=runs"
  if exist F:\Nav2Lab\runs\ set "NAV2_TRIAGE_RUNS=F:\Nav2Lab\runs"
)
set "OUT=%NAV2_TRIAGE_RUNS%\navigation-%RANDOM%-%RANDOM%"
echo Isolated Gazebo navigation. No robot connection.
echo Output "%OUT%"
if "%~1"=="" (
  "%PY%" -I -B -X utf8 scripts\run_navigation.py --output "%OUT%"
) else (
  "%PY%" -I -B -X utf8 scripts\run_navigation.py --output "%OUT%" --plan "%~f1"
)
set "RESULT=%ERRORLEVEL%"
if exist "%OUT%\index.html" echo Open "%OUT%\index.html" to review.
pause
exit /b %RESULT%
