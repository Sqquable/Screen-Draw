@echo off
title Screen Paint
cd /d "%~dp0"

rem One-click launcher for the download: no console left behind, and PyQt6 is
rem installed on first run. Nothing here touches your files.

set "PY="
python -c "import sys" >nul 2>&1
if not errorlevel 1 set "PY=python"
if not defined PY (
  py -3 -c "import sys" >nul 2>&1
  if not errorlevel 1 set "PY=py -3"
)

if not defined PY (
  echo.
  echo   Screen Paint needs Python 3.
  echo   Opening the download page - install it, then run this file again.
  echo.
  start "" https://www.python.org/downloads/
  pause
  exit /b 1
)

%PY% -c "import PyQt6" >nul 2>&1
if errorlevel 1 (
  echo.
  echo   First run: installing PyQt6, one moment...
  %PY% -m pip install --user PyQt6
  if errorlevel 1 (
    echo   Install failed. Check your connection and try again.
    pause
    exit /b 1
  )
)

rem launch with pythonw so no black window stays open behind the overlay
for /f "delims=" %%P in ('%PY% -c "import sys,os;print(os.path.join(os.path.dirname(sys.executable),'pythonw.exe'))"') do set "PYW=%%P"

if exist "%PYW%" (
  start "" "%PYW%" app.py
) else (
  start "" %PY% app.py
)
exit /b 0
