"""Start Screen Paint with Windows, or stop it doing that.

The thing that starts at login is the tiny native tray helper, not the drawing
layer. It registers the global shortcut and then sleeps in the message queue, so
login adds a ~1.9 MB process and no window.
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
EXE = ROOT / "screen-marker.exe"
ICON = ROOT / "screen-paint.ico"
LEGACY = ROOT / "hotkey.py.unused"

STARTUP = Path(subprocess.run(
    ["powershell", "-NoProfile", "-Command", "[Environment]::GetFolderPath('Startup')"],
    capture_output=True, text=True).stdout.strip())
SHORTCUT = STARTUP / "Screen Marker.lnk"
LEGACY_SHORTCUTS = (STARTUP / "Screen Paint Hotkey.lnk",
                    STARTUP / "Screen Paint Daemon.lnk")


def tray_running() -> bool:
    out = subprocess.run(
        ["powershell", "-NoProfile", "-Command",
         "(Get-Process screen-marker -ErrorAction SilentlyContinue).Count"],
        capture_output=True, text=True).stdout.strip()
    return out not in ("", "0")


def status() -> str:
    return (f"autostart shortcut: {'present' if SHORTCUT.exists() else 'absent'}\n"
            f"  path: {SHORTCUT}\n"
            f"  target: {EXE} ({'found' if EXE.exists() else 'MISSING'})\n"
            f"tray helper running now: {'yes' if tray_running() else 'no'}")


def enable():
    if not EXE.exists():
        raise SystemExit("screen-marker.exe is missing - run install_tray.py first")
    STARTUP.mkdir(parents=True, exist_ok=True)
    ps = f"""
$ws = New-Object -ComObject WScript.Shell
$sc = $ws.CreateShortcut('{SHORTCUT}')
$sc.TargetPath = '{EXE}'
$sc.WorkingDirectory = '{ROOT}'
$sc.IconLocation = '{ICON},0'
$sc.Description = 'Screen Marker - Screen Paint tray helper (no window)'
$sc.WindowStyle = 7
$sc.Save()
"""
    subprocess.run(["powershell", "-NoProfile", "-Command", ps], check=True)
    # older names must not come back and steal the hotkey
    for legacy in LEGACY_SHORTCUTS:
        if legacy.exists():
            legacy.unlink()
            print("removed old autostart shortcut:", legacy.name)
    print("autostart enabled (tray helper only, nothing opens at login)")


def disable():
    if SHORTCUT.exists():
        SHORTCUT.unlink()
        print("autostart disabled - the tray helper will not start at login")
    else:
        print("autostart was already off")


def start_now():
    if tray_running():
        print("tray helper already running")
        return
    subprocess.Popen([str(EXE)], cwd=str(ROOT))
    print("tray helper started in the background")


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
