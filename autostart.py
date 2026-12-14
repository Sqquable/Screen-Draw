"""Start Screen Paint with Windows, or stop it doing that.

The thing that starts at login is the tiny native tray daemon, not the drawing
layer. It registers the global shortcut and then sleeps in the message queue, so
login adds a ~1.9 MB process and no window.
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
EXE = ROOT / "screen-paint-daemon.exe"
ICON = ROOT / "screen-paint.ico"
LEGACY = ROOT / "hotkey.py.unused"

STARTUP = Path(subprocess.run(
    ["powershell", "-NoProfile", "-Command", "[Environment]::GetFolderPath('Startup')"],
    capture_output=True, text=True).stdout.strip())
SHORTCUT = STARTUP / "Screen Paint Daemon.lnk"
LEGACY_SHORTCUT = STARTUP / "Screen Paint Hotkey.lnk"


def daemon_running() -> bool:
    out = subprocess.run(
        ["powershell", "-NoProfile", "-Command",
         "(Get-Process screen-paint-daemon -ErrorAction SilentlyContinue).Count"],
        capture_output=True, text=True).stdout.strip()
    return out not in ("", "0")


def status() -> str:
    return (f"autostart shortcut: {'present' if SHORTCUT.exists() else 'absent'}\n"
            f"  path: {SHORTCUT}\n"
            f"  target: {EXE} ({'found' if EXE.exists() else 'MISSING'})\n"
            f"daemon running now: {'yes' if daemon_running() else 'no'}")


def enable():
    if not EXE.exists():
        raise SystemExit("screen-paint-daemon.exe is missing - run install_daemon.py first")
    STARTUP.mkdir(parents=True, exist_ok=True)
    ps = f"""
$ws = New-Object -ComObject WScript.Shell
$sc = $ws.CreateShortcut('{SHORTCUT}')
$sc.TargetPath = '{EXE}'
$sc.WorkingDirectory = '{ROOT}'
$sc.IconLocation = '{ICON},0'
$sc.Description = 'Screen Paint background hotkey (no window)'
$sc.WindowStyle = 7
$sc.Save()
"""
    subprocess.run(["powershell", "-NoProfile", "-Command", ps], check=True)
    # the old Python listener must not come back
    if LEGACY_SHORTCUT.exists():
        LEGACY_SHORTCUT.unlink()
    print("autostart enabled (daemon only, nothing opens at login)")


def disable():
    if SHORTCUT.exists():
        SHORTCUT.unlink()
        print("autostart disabled - the daemon will not start at login")
    else:
        print("autostart was already off")


def start_now():
    if daemon_running():
        print("daemon already running")
        return
    subprocess.Popen([str(EXE)], cwd=str(ROOT))
    print("daemon started in the background")


if __name__ == "__main__":
    action = sys.argv[1] if len(sys.argv) > 1 else "--status"
    if action == "--enable":
        enable()
        start_now()
    elif action == "--disable":
        disable()
    elif action == "--start":
        start_now()
    print(status())
