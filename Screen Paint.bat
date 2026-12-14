@echo off
title Screen Paint
cd /d "%~dp0"

rem Launcher for the download. It never installs anything on its own: it checks
rem that Python and PyQt6 are present, tells you the exact command if they are
rem not, and otherwise starts the overlay with no console window.

set "PY="
python -c "import sys" >nul 2>&1
if not errorlevel 1 set "PY=python"
if not defined PY (
  py -3 -c "import sys" >nul 2>&1
  if not errorlevel 1 set "PY=py -3"
)

if not defined PY (
  echo.
  echo   Python 3 was not found on this machine.
  echo   Install it from https://www.python.org/downloads/ then run this file again.
  echo.
  pause
  exit /b 1
)

%PY% -c "import PyQt6" >nul 2>&1
if errorlevel 1 (
  echo.
  echo   PyQt6 is not installed for this Python. Nothing was downloaded.
  echo   Open a terminal in this folder and run:
  echo.
  echo       %PY% -m pip install -r requirements.txt
  echo.
  echo   Then run this file again.
  echo.
  pause
  exit /b 1
)

rem launch with pythonw so no black window stays open behind the overlay
for /f "delims=" %%P in ('%PY% -c "import sys,os;print(os.path.join(os.path.dirname(sys.executable),'pythonw.exe'))"') do set "PYW=%%P"

if exist "%PYW%" (
  start "" "%PYW%" app.py
) else (
  start "" %PY% app.py
)
exit /b 0
