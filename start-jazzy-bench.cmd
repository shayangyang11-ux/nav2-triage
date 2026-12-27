@echo off
setlocal
cd /d "%~dp0"
set "PY=runtime\python.exe"
if not exist "%PY%" set "PY=.venv\Scripts\python.exe"
if not exist "%PY%" (
  echo Install the wheel or use the portable package. See docs\jazzy-bench.md.
  pause
  exit /b 1
)
if not defined NAV2_TRIAGE_RUNS (
  set "NAV2_TRIAGE_RUNS=runs"
  if exist F:\Nav2Lab\runs\ set "NAV2_TRIAGE_RUNS=F:\Nav2Lab\runs"
)
set "OUT=%NAV2_TRIAGE_RUNS%\jazzy-%RANDOM%-%RANDOM%"
echo WSL Ubuntu-24.04 / ROS 2 Jazzy / Gazebo Harmonic
echo Isolated simulation. No robot connection.
echo Output: %OUT%
"%PY%" -I -B -X utf8 scripts\run_jazzy.py --output "%OUT%"
set "RESULT=%ERRORLEVEL%"
if exist "%OUT%\index.html" echo Open %OUT%\index.html to review.
pause
exit /b %RESULT%
