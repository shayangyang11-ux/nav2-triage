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
set "OUT=runs\field-%RANDOM%-%RANDOM%"
"%PY%" -I -B -X utf8 scripts\accept_capture.py --output "%OUT%"
if errorlevel 1 (
  pause
  exit /b 1
)
echo Offline demo complete. The synthetic case is excluded from field signoff.
echo Open %OUT%\incident.html, %OUT%\site-review.html and %OUT%\experiment.html
echo Workbench database: %OUT%\workbench.sqlite
pause
