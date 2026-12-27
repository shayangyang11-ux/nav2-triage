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
set "OUT=runs\regression-%RANDOM%-%RANDOM%"
echo Running six offline synthetic scenarios against dev27...
"%PY%" -I -B -X utf8 -c "from nav2_triage.bootstrap import main; raise SystemExit(main())" experiment regress examples/regression/scans.json --baseline examples/regression/dev27.json --prior examples/regression/dev28-report.json --output "%OUT%"
set "RESULT=%ERRORLEVEL%"
if exist "%OUT%\index.html" echo Open %OUT%\index.html to review.
pause
exit /b %RESULT%
