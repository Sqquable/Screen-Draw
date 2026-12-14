@echo off
title Screen Paint - stop starting with Windows
cd /d "%~dp0"
python autostart.py --disable
echo.
echo   The tray daemon will no longer start at login. A copy running now keeps
echo   working until you press Exit on its tray menu or restart the PC.
echo.
pause
