@echo off
title Screen Paint - start with Windows
cd /d "%~dp0"
python autostart.py --enable
echo.
echo   At login only the tiny tray daemon starts - no window, no drawing layer.
echo   Press Ctrl+Shift+P (or whatever you set) to draw.
echo   To undo this, run "Disable autostart.bat".
echo.
pause
