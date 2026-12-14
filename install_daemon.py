"""Build + install the Screen Paint daemon: settings, autostart, no BOM issues."""
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
EXE = ROOT / "screen-paint-daemon.exe"
INI = ROOT / "settings.ini"
ICON = ROOT / "screen-paint.ico"
APP = ROOT / "app.py"

PYTHONW = Path(sys.executable).with_name("pythonw.exe")
if not PYTHONW.exists():
    PYTHONW = Path(sys.executable)


def build():
    if EXE.exists():
        EXE.unlink()
    cmd = [
        "g++", "-std=c++17", "-Os", "-static", "-s", "-municode", "-mwindows",
        str(ROOT / "daemon.cpp"), "-o", str(EXE),
        "-lshell32", "-luser32", "-lgdi32", "-lole32",
    ]
    result = subprocess.run(cmd, cwd=str(ROOT), capture_output=True, text=True)
    if result.returncode != 0:
        print(result.stderr[-2000:])
        raise SystemExit("build failed")
    print(f"built {EXE.name}: {EXE.stat().st_size/1024:.0f} KB")


def write_settings(enabled=True, mods=0x0002 | 0x0004, vk=ord("P")):
    text = (
        "[screenpaint]\n"
        f"enabled={1 if enabled else 0}\n"
        f"hotkey_mods={mods}\n"
        f"hotkey_vk={vk}\n"
        f"pythonw={PYTHONW}\n"
        f"app={APP}\n"
        f"icon={ICON}\n"
    )
    INI.write_text(text, encoding="utf-8", newline="\r\n")
    print("settings.ini written (no BOM)")
    for line in text.splitlines():
        print("   ", line)


def stop_old():
    subprocess.run(["powershell", "-NoProfile", "-Command",
                    "Get-Process screen-paint-daemon,pythonw -ErrorAction SilentlyContinue | "
                    "Stop-Process -Force"], check=False)
    startup = Path(subprocess.run(
        ["powershell", "-NoProfile", "-Command",
         "[Environment]::GetFolderPath('Startup')"],
        capture_output=True, text=True).stdout.strip())
    old = startup / "Screen Paint Hotkey.lnk"
    if old.exists():
        old.unlink()
        print("removed old python listener autostart")
    dead = ROOT / "hotkey.py"
    if dead.exists():
        dead.rename(ROOT / "hotkey.py.unused")
        print("disabled old python listener (renamed)")
    return startup


def install_autostart(startup: Path):
    link = startup / "Screen Paint Daemon.lnk"
    ps = f"""
$ws = New-Object -ComObject WScript.Shell
$sc = $ws.CreateShortcut('{link}')
$sc.TargetPath = '{EXE}'
$sc.WorkingDirectory = '{ROOT}'
$sc.IconLocation = '{ICON},0'
$sc.Description = 'Screen Paint background hotkey (no window)'
$sc.WindowStyle = 7
$sc.Save()
"""
    subprocess.run(["powershell", "-NoProfile", "-Command", ps], check=True)
    print("autostart installed:", link.name, "->", link.exists())


def start_now():
    subprocess.Popen([str(EXE)], cwd=str(ROOT))
    print("daemon started")


if __name__ == "__main__":
    build()
    startup = stop_old()
    write_settings()
    install_autostart(startup)
    start_now()
    print("\ndone - press Ctrl+Shift+P to draw")
