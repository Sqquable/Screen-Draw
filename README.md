# Screen Paint

Draw on top of whatever is running — a chess board, a video, a PDF — without screenshots.

It is a real transparent window sitting above your desktop. Strokes are live vector
shapes drawn over the app underneath; nothing is captured, nothing is saved, and closing
the app removes every mark instantly.

![Palette](artifacts/palette-strip.png "width=770")

![Strokes over a board](artifacts/strokes-preview.png "width=760")

## Quick start

```bat
git clone https://github.com/YOUR-USERNAME/screen-paint.git
cd screen-paint
pip install -r requirements.txt
python app.py
```

That opens the overlay and palette straight away — no daemon needed to try it.
`run-debug.bat` does the same from a double-click and installs PyQt6 if it is
missing. For the global **Ctrl+Shift+P** shortcut, build the daemon once (see
[Launch](#launch)); it needs `g++` on your PATH.

## Launch

The normal way is the background helper: press **Ctrl+Shift+P** anywhere and the
drawing layer appears. That key is handled by a tiny native tray daemon
(`screen-paint-daemon.exe`), which also starts with Windows.

Build and install it once with `python install_daemon.py`. It compiles
`daemon.cpp`, writes `settings.ini` with your own paths, and registers the login
shortcut.

- **Tray icon** — right-click for: *Open drawing*, *Hotkey enabled* (tick to turn the
  shortcut on/off), *Change shortcut...*, *Exit*.
- **Change shortcut** opens a small dialog: hold Ctrl / Alt / Shift / Win and press any
  key. It is saved immediately and works without restarting anything. Combos the app
  already uses for itself (Ctrl+Alt+D/Z/C/P/X) are refused so drawing keys keep working.
- `Screen Paint.lnk` — start just the drawing layer by hand.
- `Screen Paint.vbs` — same launch with no console flash.
- `run-debug.bat` — visible console, useful if something misbehaves.

`Screen Paint.lnk` and `Screen Paint.vbs` are made on your own machine (they bake in
your Python path), so they are not in the repo. Right-click `app.py` → *Send to* →
*Desktop* for a shortcut, and launch without a console window with `pythonw app.py`.

Requires `PyQt6` (`pip install -r requirements.txt`).

## Starting with Windows

The tray daemon is registered at login through
`Startup\Screen Paint Daemon.lnk`, with **WindowStyle 7 (minimized)** and no arguments.
So after a restart it is already listening, but nothing opens on screen: no palette, no
window, no Python process until you press the shortcut.

`install_daemon.py` rebuilds the daemon and (re)installs that startup shortcut; delete
the shortcut to stop it starting at login.

## Using it over a chess game

1. Open your chess app or site, arrange the board.
2. Press **Ctrl+Shift+P**. The palette appears at the top, and **drawing is active**.
3. Sketch the plan: `ARROW` (already selected) for candidate moves, `BOX`/`OVAL` for weak
   squares and defended regions, `MARK` for a translucent area highlight, `ERASE` to rub
   strokes out.
4. Press **Ctrl+Alt+D** (or the `DRAW` button) to switch to `PASS`. Now your clicks go
   through to the chess app while your notes stay visible, so you can actually play the
   move you planned.
5. Press **Ctrl+Alt+D** again to keep planning.
6. Click the red **X** (or Ctrl+Alt+X) when done — the whole layer disappears and every
   drawing is discarded.

`BOX` / `OVAL` are your *areas*: translucent regions you can draw around a piece, a
diagonal, or a set of squares. They are shapes, not pixels from a screenshot.

## Tools

| Tool | Use |
| --- | --- |
| ARROW | drag start to end, arrowhead follows the drag (the default tool) |
| BOX | rectangular area with translucent fill |
| OVAL | elliptical area with translucent fill |
| MARK | wide translucent highlighter |
| ERASE | removes whole strokes: click one, or drag across several and each one it passes over goes |

Colours: white, red, orange, green, blue. Width: `-` / `+`, in steps of 2. Red is the
default so marks read on both dark boards and light apps, and every launch starts two
steps above the base width (7 px, not 3).

The look is intentionally plain: near-black panel, white text, flat strokes with no glow.

## Hotkeys

| Keys | Action |
| --- | --- |
| `Ctrl+Shift+P` | open the drawing layer (yours to change in the tray) |
| `Ctrl+Alt+D` | toggle draw mode / click-through |
| `Ctrl+Alt+Z` | undo |
| `Ctrl+Alt+C` | clear everything |
| `Ctrl+Alt+P` | show/hide palette |
| `Ctrl+Alt+X` | quit and discard |
| `Esc` | quit (when the palette has focus) |
| drag the `≡` grip | move the palette anywhere |

There is also a tray icon with the same actions.

## Background cost

The thing that stays running is the daemon, not Python. Measured on this machine while
idle with a hotkey registered:

| Metric | Value |
| --- | --- |
| Private memory | ~1.9 MB |
| Working set | ~9.6 MB |
| CPU | 0.00% |
| Threads / handles | 5 / ~150 |
| Size on disk | 238 KB |

It has no timers and no polling loop — it sleeps in `GetMessage` until you press the
shortcut. The Python drawing layer only exists while you are drawing.

## Notes

- Nothing is written to disk: no screenshots, no PNG export, no history. The strokes
  live in memory and die with the process.
- Two small logs exist for diagnosing problems: `daemon.log` (tray and launch events,
  a few lines per use) and `app-error.log` (only if the drawing layer raises). Neither
  records what you draw.
- The overlay spans all monitors and never takes keyboard focus, so your other app keeps
  typing normally.
- Exclusive-fullscreen games may render above the overlay; run them borderless/windowed.
- The overlay is only in front of your own desktop. It does not record or share anything.
- The surface is painted with alpha 1 of 255 so Windows still delivers clicks to it.
  Fully transparent pixels in a layered window are click-through by design, which is why
  an alpha-0 canvas cannot be drawn on.

## Troubleshooting

| Symptom | Fix |
| --- | --- |
| Ctrl+Shift+P does nothing | Right-click the tray icon: if *Hotkey enabled* is unticked, tick it. Otherwise pick *Change shortcut* and try another combo. |
| No tray icon at all | The daemon is not running. Start `screen-paint-daemon.exe`; it should also start at login (see above). |
| "That combination is already used" | Windows or another app owns it; the previous shortcut is kept. Choose a different one. |
| Nothing draws | You may be in `PASS`. Look at the mode button; press `Ctrl+Alt+D` until it reads `DRAW`. |
| Palette visible but clicks go to the app behind | Same cause, same fix. |
| Overlay invisible over a game | The game is exclusive-fullscreen; switch it to borderless/windowed. |
| Hotkeys do nothing | Another app owns the combo; use the palette buttons instead. |
| Two copies | The tray daemon sends "show" to the running copy; only one layer ever exists. `daemon.log` shows what each press did. |

## Files

| Path | Purpose |
| --- | --- |
| `app.py` | overlay window, drawing engine, palette, in-app hotkeys, tray |
| `daemon.cpp` | native tray daemon: global hotkey, enable/disable, shortcut capture, autostart |
| `install_daemon.py` | builds `screen-paint-daemon.exe`, writes `settings.ini`, installs the startup shortcut |
| `settings.ini` | hotkey combo, enabled flag, paths used by the daemon — generated locally, not in the repo (`settings.ini.example` shows the shape) |
| `autostart.py` | `--enable` / `--disable` / `--start` for the login shortcut on its own |
| `requirements.txt` | `PyQt6` |
| `run-debug.bat` | double-click launch with a console, installs PyQt6 if missing |
| `screen-paint.ico` | taskbar/tray icon |
| `artifacts/` | palette and stroke previews used in this README |

## Add a tool

1. Add `("line", "LINE")` to `TOOLS`.
2. Create the matching stroke dict in `Overlay.mousePressEvent`.
3. Handle its preview in `mouseMoveEvent` and its final geometry in `mouseReleaseEvent`.
4. Paint it in `paint_stroke()` and, if it should be erasable, extend `stroke_hit()`.
