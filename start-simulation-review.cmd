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
set "OUT=runs\simulation-%RANDOM%-%RANDOM%"
echo Offline synthetic MCAP review only. No simulator or robot connection.
"%PY%" -I -B -X utf8 -c "from nav2_triage.bootstrap import main; raise SystemExit(main())" experiment simulation-plan examples/regression/scans.json --output "%OUT%\schedule"
if errorlevel 1 (
  pause
  exit /b 1
)
"%PY%" -I -B -X utf8 -c "from nav2_triage.bootstrap import main; raise SystemExit(main())" experiment simulation-review examples/regression/scans.json examples/regression/simulation/captures.json --output "%OUT%\review"
set "RESULT=%ERRORLEVEL%"
if exist "%OUT%\review\index.html" echo Open %OUT%\review\index.html to review.
pause
exit /b %RESULT%
