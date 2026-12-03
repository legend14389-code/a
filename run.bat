@echo off
setlocal
cd /d "%~dp0"

set "PY=python"
where py >nul 2>nul
if %errorlevel%==0 set "PY=py -3"

echo Installing / updating dependencies...
%PY% -m pip install --upgrade -r pc\requirements.txt
if errorlevel 1 (
  echo.
  echo Failed to install dependencies. Is Python 3.10+ installed and on PATH?
  pause
  exit /b 1
)

echo.
echo Starting Xbox 360 Phone Pad server...
%PY% pc\server.py %*
pause
