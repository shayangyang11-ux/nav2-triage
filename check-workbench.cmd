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
set "OUT=runs\check-%RANDOM%-%RANDOM%"
echo Nav2 Triage - local fault drills. Only temporary synthetic workspaces are used.
"%PY%" -I -B -X utf8 scripts\accept_workbench.py --output "%OUT%"
set "RESULT=%ERRORLEVEL%"
if "%RESULT%"=="0" (echo All drills passed.) else (echo One or more drills failed.)
echo Report: %OUT%\acceptance.json
pause
exit /b %RESULT%
