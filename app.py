"""
Screen Paint " a live annotation layer for your desktop.

A fully transparent, always-on-top window that sits over whatever is on screen.
You draw vector strokes on it (no screenshots, nothing saved). Toggle to
click-through when you need to use the app underneath. Closing it erases everything.

Tools: arrow, pen, box area, oval area, highlighter, object eraser.
Arrow is the default tool; freehand pen is one click away. Every launch starts a
couple of width steps above base.
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import sys

from PyQt6.QtCore import (QAbstractNativeEventFilter, QPoint, QPointF, QRectF,
                          QSize, Qt, QTimer, pyqtSignal)
from PyQt6.QtGui import (QColor, QFont, QGuiApplication, QIcon, QPainter,
                         QPainterPath, QPen, QPixmap, QPolygonF)
from PyQt6.QtNetwork import QLocalServer, QLocalSocket
from PyQt6.QtWidgets import (QApplication, QMenu, QSystemTrayIcon, QWidget)

APP_NAME = "Screen Paint"
PIPE_NAME = "screen-paint-overlay"

# Temporary, opt-in diagnostics: set SCREEN_PAINT_TRACE=1 to record the launch
# path in app-trace.log. Off by default so normal runs write nothing to disk.
def trace(message: str):
    import os
    import time
    from pathlib import Path

    if os.environ.get("SCREEN_PAINT_TRACE") != "1":
        return
    try:
        with open(Path(__file__).with_name("app-trace.log"), "a", encoding="utf-8") as fh:
            fh.write(f"{time.strftime('%H:%M:%S')} {message}\n")
    except Exception:
        pass

user32 = ctypes.windll.user32

GWL_EXSTYLE = -20
WS_EX_TRANSPARENT = 0x00000020
WS_EX_LAYERED = 0x00080000
WS_EX_TOOLWINDOW = 0x00000080
WM_HOTKEY = 0x0312

MOD_ALT = 0x0001
MOD_CONTROL = 0x0002

# Windows hit-tests layered windows by alpha: a fully transparent pixel lets the
# click fall through to the app underneath. Painting the surface with alpha 1
# keeps it invisible while still catching the mouse.
SURFACE_ALPHA = 1

# ---- neutral theme: near-black surfaces, white text, muted borders
BG = QColor(18, 18, 20, 238)
BORDER = QColor(255, 255, 255, 30)
TEXT = QColor(236, 236, 240)
TEXT_MUTED = QColor(138, 138, 146)
TEXT_FAINT = QColor(138, 138, 146, 165)
HOVER_FILL = QColor(255, 255, 255, 17)
ACTIVE_FILL = QColor(255, 255, 255, 36)
ACTIVE_LINE = QColor(255, 255, 255, 78)
DANGER = QColor(229, 72, 77)

TOOLS = [
    ("arrow", "ARROW"),
    ("pen", "PEN"),
    ("box", "BOX"),
    ("oval", "OVAL"),
    ("high", "MARK"),
    ("erase", "ERASE"),
]

SWATCHES = [
    QColor(255, 255, 255),
    QColor(229, 72, 77),
    QColor(255, 169, 77),
    QColor(81, 207, 102),
    QColor(77, 171, 247),
]
DEFAULT_COLOR_INDEX = 1  # red: readable over dark boards and light apps

# Stroke width: the `-` / `+` buttons step by WIDTH_STEP. Each launch starts
# DEFAULT_WIDTH, which is deliberately a couple of steps above BASE_WIDTH.
BASE_WIDTH = 3
WIDTH_STEP = 2
DEFAULT_WIDTH = BASE_WIDTH + 2 * WIDTH_STEP
DEFAULT_TOOL = "arrow"


def virtual_rect():
    rects = [s.geometry() for s in QGuiApplication.screens()]
    if not rects:
        return QRectF(0, 0, 1280, 720)
    left = min(r.left() for r in rects)
    top = min(r.top() for r in rects)
    right = max(r.right() for r in rects)
    bottom = max(r.bottom() for r in rects)
    return QRectF(left, top, right - left + 1, bottom - top + 1)


# --------------------------------------------------------------------- win32
def set_click_through(hwnd: int, enabled: bool):
    style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
    if enabled:
        style |= WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOOLWINDOW
    else:
        style &= ~WS_EX_TRANSPARENT
    user32.SetWindowLongW(hwnd, GWL_EXSTYLE, style)


class HotkeyFilter(QAbstractNativeEventFilter):
    def __init__(self, callback):
        super().__init__()
        self.callback = callback

    def nativeEventFilter(self, event_type, message):
        if bytes(event_type) == b"windows_generic_MSG":
            msg = wt.MSG.from_address(int(message))
            if msg.message == WM_HOTKEY:
                self.callback(int(msg.wParam))
                return True, 0
        return False, 0


def register_hotkeys(hwnd: int) -> list[int]:
    combos = {
        1: (MOD_CONTROL | MOD_ALT, ord("D")),   # draw / pass-through
        2: (MOD_CONTROL | MOD_ALT, ord("Z")),   # undo
        3: (MOD_CONTROL | MOD_ALT, ord("C")),   # clear
        4: (MOD_CONTROL | MOD_ALT, ord("P")),   # palette on/off
        5: (MOD_CONTROL | MOD_ALT, ord("X")),   # quit
    }
    ok = []
    for hotkey_id, (mods, vk) in combos.items():
        if user32.RegisterHotKey(hwnd, hotkey_id, mods, vk):
            ok.append(hotkey_id)
    return ok


def unregister_hotkeys(hwnd: int):
    for hotkey_id in range(1, 6):
        user32.UnregisterHotKey(hwnd, hotkey_id)


# ------------------------------------------------------------------- helpers
def stroke_path(points) -> QPainterPath:
    """Smooth polyline through the sampled points (quadratic midpoint curves)."""
    path = QPainterPath()
    if not points:
        return path
    path.moveTo(points[0])
    if len(points) == 1:
        path.lineTo(points[0] + QPointF(0.01, 0.01))
        return path
    if len(points) == 2:
        path.lineTo(points[1])
        return path
    for i in range(1, len(points) - 1):
        a, b = points[i], points[i + 1]
        mid = QPointF((a.x() + b.x()) / 2, (a.y() + b.y()) / 2)
        path.quadTo(a, mid)
    path.lineTo(points[-1])
    return path


def dist_to_segment(pt: QPointF, a: QPointF, b: QPointF) -> float:
    ax, ay, bx, by, px, py = a.x(), a.y(), b.x(), b.y(), pt.x(), pt.y()
    dx, dy = bx - ax, by - ay
    if dx == 0 and dy == 0:
        return ((px - ax) ** 2 + (py - ay) ** 2) ** 0.5
    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / (dx * dx + dy * dy)))
    cx, cy = ax + t * dx, ay + t * dy
    return ((px - cx) ** 2 + (py - cy) ** 2) ** 0.5


def paint_stroke(p: QPainter, s: dict):
    tool = s["tool"]
    color: QColor = s["color"]
    width = s["width"]

    if tool in ("pen", "high"):
        pts = s["points"]
        if not pts:
            return
        path = stroke_path(pts)
        if tool == "high":
            pen = QPen(QColor(color.red(), color.green(), color.blue(), 62), width,
                       Qt.PenStyle.SolidLine, Qt.PenCapStyle.FlatCap, Qt.PenJoinStyle.RoundJoin)
            p.setPen(pen)
            p.drawPath(path)
            return
        p.setPen(QPen(color, width, Qt.PenStyle.SolidLine,
                      Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        p.drawPath(path)

    elif tool == "arrow":
        a, b = s["a"], s["b"]
        p.setPen(QPen(color, width, Qt.PenStyle.SolidLine,
                      Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        p.drawLine(a, b)

        angle = QPointF(b.x() - a.x(), b.y() - a.y())
        length = max((angle.x() ** 2 + angle.y() ** 2) ** 0.5, 1.0)
        ux, uy = angle.x() / length, angle.y() / length
        head = max(12.0, width * 3.6)
        left = QPointF(b.x() - ux * head - uy * head * 0.5,
                       b.y() - uy * head + ux * head * 0.5)
        right = QPointF(b.x() - ux * head + uy * head * 0.5,
                        b.y() - uy * head - ux * head * 0.5)
        p.setBrush(color)
        p.setPen(Qt.PenStyle.NoPen)
        p.drawPolygon(QPolygonF([b, left, right]))

    elif tool in ("box", "oval"):
        rect: QRectF = s["rect"]
        fill = QColor(color)
        fill.setAlpha(26)
        p.setBrush(fill)
        p.setPen(QPen(color, width, Qt.PenStyle.SolidLine))
        p.drawRect(rect) if tool == "box" else p.drawEllipse(rect)


def stroke_hit(s: dict, pt: QPointF, tolerance: float = 9.0) -> bool:
    tool = s["tool"]
    reach = tolerance + s["width"] / 2
    if tool in ("pen", "high"):
        pts = s["points"]
        if len(pts) == 1:
            return (pt - pts[0]).manhattanLength() < reach
        return any(dist_to_segment(pt, a, b) < reach for a, b in zip(pts, pts[1:]))
    if tool == "arrow":
        return dist_to_segment(pt, s["a"], s["b"]) < reach
    if tool in ("box", "oval"):
        rect: QRectF = s["rect"]
        outer = rect.adjusted(-reach, -reach, reach, reach)
        inner = rect.adjusted(reach, reach, -reach, -reach)
        if tool == "oval":
            cx, cy = outer.center().x(), outer.center().y()
            rx, ry = outer.width() / 2, outer.height() / 2
            norm = ((pt.x() - cx) / max(rx, 1e-3)) ** 2 + ((pt.y() - cy) / max(ry, 1e-3)) ** 2
            return 0.82 < norm < 1.25
        return outer.contains(pt) and not inner.contains(pt)
    return False


# ------------------------------------------------------------------- overlay
class Overlay(QWidget):
    changed = pyqtSignal(int)

    def __init__(self):
        super().__init__(None,
                         Qt.WindowType.FramelessWindowHint
                         | Qt.WindowType.WindowStaysOnTopHint
                         | Qt.WindowType.Tool
                         | Qt.WindowType.WindowDoesNotAcceptFocus
                         | Qt.WindowType.NoDropShadowWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, False)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.setWindowTitle(APP_NAME)

        self.setGeometry(virtual_rect().toRect())

        self.strokes: list[dict] = []
        self.current: dict | None = None
        self.cache: QPixmap | None = None

        self.tool = DEFAULT_TOOL
        self.color = QColor(SWATCHES[DEFAULT_COLOR_INDEX])
        self.pen_width = DEFAULT_WIDTH

        self.click_through = False
        self._press = None
        self._dirty_cache = True

    # ---- configuration
    def set_tool(self, tool: str):
        self.tool = tool
        self.setCursor(Qt.CursorShape.PointingHandCursor if tool == "erase"
                       else Qt.CursorShape.CrossCursor)

    def set_color(self, color: QColor):
        self.color = QColor(color)

    def set_width(self, width: int):
        self.pen_width = max(1, min(60, width))

    def set_click_through(self, enabled: bool):
        self.click_through = enabled
        set_click_through(int(self.winId()), enabled)
        if enabled:
            self.setCursor(Qt.CursorShape.ArrowCursor)
        else:
            self.set_tool(self.tool)
        self.raise_()

    # ---- editing
    def undo(self):
        if self.current:
            self.current = None
        elif self.strokes:
            self.strokes.pop()
        self._dirty_cache = True
        self.update()
        self.changed.emit(len(self.strokes))

    def _erase_at(self, pos: QPointF):
        """Remove the topmost stroke under the point. Returns True if one went."""
        for stroke in reversed(self.strokes):
            if stroke_hit(stroke, pos):
                self.strokes.remove(stroke)
                self._dirty_cache = True
                self.update()
                self.changed.emit(len(self.strokes))
                return True
        return False

    def clear(self):
        self.strokes.clear()
        self.current = None
        self._dirty_cache = True
        self.update()
        self.changed.emit(0)

    @property
    def count(self):
        return len(self.strokes) + (1 if self.current else 0)

    # ---- rendering
    def _rebuild_cache(self):
        dpr = self.devicePixelRatioF() or 1.0
        pm = QPixmap(QSize(int(self.width() * dpr), int(self.height() * dpr)))
        pm.setDevicePixelRatio(dpr)
        pm.fill(QColor(0, 0, 0, SURFACE_ALPHA))
        painter = QPainter(pm)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        for stroke in self.strokes:
            paint_stroke(painter, stroke)
        painter.end()
        self.cache = pm
        self._dirty_cache = False

    def paintEvent(self, event):
        if self._dirty_cache:
            self._rebuild_cache()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        # keep the whole surface hit-testable, not just the painted strokes
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
        p.fillRect(self.rect(), QColor(0, 0, 0, SURFACE_ALPHA))
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
        if self.cache is not None:
            p.drawPixmap(0, 0, self.cache)
        if self.current:
            paint_stroke(p, self.current)
        p.end()

    # ---- input
    def mousePressEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton:
            return
        pos = event.position()
        if self.tool == "erase":
            self._erase_at(pos)
            self._erase_last = pos
            return

        self._press = pos
        if self.tool in ("pen", "high"):
            self.current = {"tool": self.tool, "color": QColor(self.color),
                            "width": self.pen_width, "points": [pos]}
        elif self.tool == "arrow":
            self.current = {"tool": "arrow", "color": QColor(self.color),
                            "width": self.pen_width, "a": pos, "b": pos}
        else:
            self.current = {"tool": self.tool, "color": QColor(self.color),
                            "width": self.pen_width, "rect": QRectF(pos, pos)}
        self.update()

    def mouseMoveEvent(self, event):
        pos = event.position()
        if self.tool == "erase":
            # dragging the eraser rubs out every stroke it passes over
            start = getattr(self, "_erase_last", None)
            if start is not None:
                step = max(4.0, (pos - start).manhattanLength() / 8)
                steps = max(1, int((pos - start).manhattanLength() / step))
                for i in range(1, steps + 1):
                    t = i / steps
                    point = QPointF(start.x() + (pos.x() - start.x()) * t,
                                    start.y() + (pos.y() - start.y()) * t)
                    self._erase_at(point)
            else:
                self._erase_at(pos)
            self._erase_last = pos
            return

        if self.current is None:
            return

        if self.tool in ("pen", "high"):
            points = self.current["points"]
            if event.modifiers() & Qt.KeyboardModifier.ShiftModifier and self._press is not None:
                self.current["points"] = [self._press, pos]
            else:
                last = points[-1]
                if (pos - last).manhattanLength() >= 1.5:
                    points.append(pos)
        elif self.tool == "arrow":
            self.current["b"] = pos
        else:
            self.current["rect"] = QRectF(self._press, pos).normalized()
        self.update()

    def mouseReleaseEvent(self, event):
        self._erase_last = None
        if self.current is None:
            return
        stroke = self.current
        self.current = None
        self._press = None

        meaningful = True
        if stroke["tool"] in ("pen", "high"):
            meaningful = len(stroke["points"]) > 1
        elif stroke["tool"] == "arrow":
            meaningful = (stroke["b"] - stroke["a"]).manhattanLength() > 6
        else:
            meaningful = stroke["rect"].width() > 3 and stroke["rect"].height() > 3

        if meaningful:
            self.strokes.append(stroke)
            self._dirty_cache = True
            self.changed.emit(len(self.strokes))
        self.update()


# ------------------------------------------------------------------- palette
class Palette(QWidget):
    action = pyqtSignal(str)

    W, H = 800, 86

    def __init__(self):
        super().__init__(None,
                         Qt.WindowType.FramelessWindowHint
                         | Qt.WindowType.WindowStaysOnTopHint
                         | Qt.WindowType.Tool
                         | Qt.WindowType.NoDropShadowWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, False)
        hits, edge = self._layout()
        self.W = int(edge + 12)
        self.setFixedSize(self.W, self.H)
        self.setWindowTitle(APP_NAME)
        self.setMouseTracking(True)
        self.tool = DEFAULT_TOOL
        self.color_index = DEFAULT_COLOR_INDEX
        self.pen_width = DEFAULT_WIDTH
        self.mode = "draw"
        self.hover = None
        self.drag_from = None

    # ---- geometry of every button
    def _layout(self):
        hits = [(QRectF(10, 14, 24, 34), "grip")]
        x = 42.0
        for key, label in TOOLS:
            width = max(44.0, 16 + len(label) * 6.8)
            hits.append((QRectF(x, 14, width, 34), f"tool:{key}"))
            x += width + 5
        x += 3
        for index in range(len(SWATCHES)):
            hits.append((QRectF(x, 22, 22, 22), f"color:{index}"))
            x += 30
        x += 4
        hits.append((QRectF(x, 14, 26, 34), "width:-"))
        hits.append((QRectF(x + 30, 14, 26, 34), "width:+"))
        x += 60
        x += 8
        hits.append((QRectF(x, 14, 48, 34), "undo"))
        x += 52
        hits.append((QRectF(x, 14, 46, 34), "clear"))
        x += 54
        hits.append((QRectF(x, 12, 66, 38), "mode"))
        x += 74
        hits.append((QRectF(x, 12, 34, 38), "exit"))
        x += 34
        return hits, x

    def _hits(self):
        return self._layout()[0]

    def _hit_at(self, pos):
        for rect, action in self._hits():
            if rect.contains(pos):
                return action
        return None

    # ---- painting
    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        body = QRectF(0.5, 0.5, self.W - 1, self.H - 1)
        p.setPen(QPen(BORDER, 1))
        p.setBrush(BG)
        p.drawRoundedRect(body, 10, 10)

        label_font = QFont("Segoe UI", 8)
        label_font.setWeight(QFont.Weight.DemiBold)
        label_font.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 0.8)
        p.setFont(label_font)

        for rect, action in self._hits():
            self._paint_button(p, rect, action, label_font)

        hint_font = QFont("Segoe UI", 7)
        hint_font.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 1.1)
        p.setFont(hint_font)
        p.setPen(TEXT_FAINT)
        p.drawText(QRectF(12, 56, self.W - 24, 22),
                   Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                   "CTRL+ALT+D DRAW / PASS-THROUGH   |   CTRL+ALT+Z UNDO   |   "
                   "CTRL+ALT+C CLEAR   |   CTRL+ALT+X QUIT")

        p.end()

    def _paint_button(self, p: QPainter, rect: QRectF, action: str, font: QFont):
        hovered = self.hover == action
        active = (
            action == f"tool:{self.tool}"
            or action == f"color:{self.color_index}"
            or (action == "mode")
        )

        if action == "grip":
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(255, 255, 255, 95 if hovered else 58))
            for i in range(3):
                y = rect.top() + 10 + i * 7
                p.drawRoundedRect(QRectF(rect.left() + 8, y, 8, 1.6), 1, 1)
            return

        if action == "exit":
            hover_tint = QColor(DANGER)
            hover_tint.setAlpha(70 if hovered else 0)
            p.setBrush(hover_tint)
            p.setPen(QPen(QColor(255, 255, 255, 26), 1))
            p.drawRoundedRect(rect, 7, 7)
            p.setPen(QPen(QColor(231, 148, 152) if hovered else TEXT_MUTED, 1.7))
            inset = 12.0
            p.drawLine(QPointF(rect.left() + inset, rect.top() + inset),
                       QPointF(rect.right() - inset, rect.bottom() - inset))
            p.drawLine(QPointF(rect.right() - inset, rect.top() + inset),
                       QPointF(rect.left() + inset, rect.bottom() - inset))
            return

        if action == "mode":
            draw_mode = self.mode == "draw"
            fill = QColor(ACTIVE_FILL if draw_mode else QColor(255, 255, 255, 0))
            if hovered:
                fill = QColor(255, 255, 255, 52 if draw_mode else 17)
            p.setBrush(fill)
            p.setPen(QPen(ACTIVE_LINE if draw_mode else QColor(255, 255, 255, 26), 1))
            p.drawRoundedRect(rect, 7, 7)
            p.setPen(TEXT if draw_mode else TEXT_MUTED)
            small = QFont(font)
            small.setPointSize(8)
            p.setFont(small)
            p.drawText(rect, Qt.AlignmentFlag.AlignCenter,
                       "DRAW" if draw_mode else "PASS")
            return

        if action.startswith("color:"):
            index = int(action.split(":")[1])
            color = SWATCHES[index]
            selected = index == self.color_index
            p.setPen(QPen(QColor(255, 255, 255, 210 if selected else 60),
                          1.6 if selected else 1.0))
            p.setBrush(QColor(color.red(), color.green(), color.blue(),
                              255 if selected else 205))
            p.drawEllipse(rect.adjusted(1.5, 1.5, -1.5, -1.5))
            if selected:
                p.setPen(QPen(QColor(24, 24, 26, 200), 1.5))
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawEllipse(rect.adjusted(6.5, 6.5, -6.5, -6.5))
            return

        background = QColor(255, 255, 255, 0)
        if active and action.startswith("tool:"):
            background = ACTIVE_FILL
        elif hovered:
            background = HOVER_FILL
        p.setBrush(background)
        p.setPen(QPen(ACTIVE_LINE if active else QColor(255, 255, 255, 24), 1))
        p.drawRoundedRect(rect, 7, 7)

        p.setPen(TEXT if active else QColor(178, 178, 186))
        p.setFont(font)
        text = {
            "undo": "UNDO", "clear": "CLEAR", "width:+": "+",
        }.get(action)
        if text is None and action.startswith("tool:"):
            key = action.split(":")[1]
            text = dict(TOOLS)[key]
        if action == "width:-":
            p.setPen(QPen(TEXT, 1.8))
            p.drawLine(QPointF(rect.center().x() - 6, rect.center().y()),
                       QPointF(rect.center().x() + 6, rect.center().y()))
            return
        p.drawText(rect, Qt.AlignmentFlag.AlignCenter, text or "")

    # ---- interaction
    def mousePressEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton:
            return
        action = self._hit_at(event.position())
        if action == "grip":
            self.drag_from = event.globalPosition().toPoint() - self.pos()
            return
        if action:
            self.action.emit(action)

    def mouseMoveEvent(self, event):
        if self.drag_from is not None:
            self.move(event.globalPosition().toPoint() - self.drag_from)
            return
        hover = self._hit_at(event.position())
        if hover != self.hover:
            self.hover = hover
            self.setCursor(Qt.CursorShape.PointingHandCursor if hover and hover != "grip"
                           else Qt.CursorShape.OpenHandCursor if hover == "grip"
                           else Qt.CursorShape.ArrowCursor)
            self.update()

    def mouseReleaseEvent(self, event):
        self.drag_from = None

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self.action.emit("exit")
            return
        super().keyPressEvent(event)

    def leaveEvent(self, event):
        self.hover = None
        self.update()

    def sync(self, overlay: Overlay, mode: str):
        self.tool = overlay.tool
        self.pen_width = overlay.pen_width
        self.mode = mode
        self.color_index = next(
            (i for i, c in enumerate(SWATCHES) if c.rgb() == overlay.color.rgb()), self.color_index)
        self.update()


# ---------------------------------------------------------------------- app
def build_icon() -> QIcon:
    pm = QPixmap(64, 64)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.setPen(QPen(QColor(255, 255, 255, 34), 1.5))
    p.setBrush(QColor(22, 22, 25, 245))
    p.drawRoundedRect(QRectF(3, 3, 58, 58), 14, 14)
    p.setPen(QPen(QColor(238, 238, 242), 4.5, Qt.PenStyle.SolidLine,
                  Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
    p.drawLine(QPointF(15, 44), QPointF(30, 22))
    p.drawLine(QPointF(30, 22), QPointF(48, 40))
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(229, 72, 77))
    p.drawEllipse(QPointF(48, 40), 4, 4)
    p.end()
    return QIcon(pm)


def main() -> int:
    import os

    test_mode = os.environ.get("SCREEN_PAINT_TEST") == "1"
    trace(f"main start pid={os.getpid()} test={test_mode}")

    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    trace("QApplication ready")

    app.setQuitOnLastWindowClosed(False)

    icon = build_icon()
    app.setWindowIcon(icon)

    # single instance: ask the running copy to surface its palette
    probe = QLocalSocket()
    probe.connectToServer(PIPE_NAME)
    if probe.waitForConnected(250):
        probe.write(b"show")
        probe.flush()
        probe.waitForBytesWritten(250)
        probe.disconnectFromServer()
        trace("probe: another instance is live -> handing off 'show' and exiting 0")
        probe.abort()
        return 0
    probe.abort()

    server = QLocalServer()
    QLocalServer.removeServer(PIPE_NAME)
    listening = server.listen(PIPE_NAME)
    trace(f"server listening={listening}")


    overlay = Overlay()
    if test_mode:
        overlay.setGeometry(80, 80, 700, 460)
    palette = Palette()
    palette.setWindowIcon(icon)

    screen = QGuiApplication.primaryScreen().availableGeometry()
    palette.move(int(screen.center().x() - palette.W / 2), screen.top() + 26)
    if test_mode:
        palette.move(120, 560)

    state = {"mode": "draw"}

    def sync():
        palette.sync(overlay, state["mode"])

    def set_mode(mode: str):
        state["mode"] = mode
        overlay.set_click_through(mode == "pass")
        sync()
        palette.raise_()
        tray.setToolTip(f"{APP_NAME} - {'click-through' if mode == 'pass' else 'drawing'}")
        trace(f"mode={mode}")

    def on_action(action: str):
        trace(f"palette action '{action}'")
        if action.startswith("tool:"):
            overlay.set_tool(action.split(":")[1])
        elif action.startswith("color:"):
            overlay.set_color(SWATCHES[int(action.split(":")[1])])
        elif action == "width:+":
            overlay.set_width(overlay.pen_width + WIDTH_STEP)
        elif action == "width:-":
            overlay.set_width(overlay.pen_width - WIDTH_STEP)
        elif action == "undo":
            overlay.undo()
        elif action == "clear":
            overlay.clear()
        elif action == "mode":
            set_mode("pass" if state["mode"] == "draw" else "draw")
        elif action == "exit":
            app.quit()
        sync()

    palette.action.connect(on_action)

    def on_hotkey(hotkey_id: int):
        trace(f"hotkey id={hotkey_id}")
        if hotkey_id == 1:
            set_mode("pass" if state["mode"] == "draw" else "draw")
        elif hotkey_id == 2:
            overlay.undo()
            sync()
        elif hotkey_id == 3:
            overlay.clear()
            sync()
        elif hotkey_id == 4:
            palette.setVisible(not palette.isVisible())
        elif hotkey_id == 5:
            app.quit()

    hotkey_filter = HotkeyFilter(on_hotkey)
    app.installNativeEventFilter(hotkey_filter)

    tray = QSystemTrayIcon(icon, app)
    tray.setToolTip(APP_NAME)
    menu = QMenu()
    menu.addAction("Show palette", lambda: (palette.show(), palette.raise_()))
    menu.addAction("Drawing mode", lambda: set_mode("draw"))
    menu.addAction("Click-through", lambda: set_mode("pass"))
    menu.addSeparator()
    menu.addAction("Undo", overlay.undo)
    menu.addAction("Clear all", overlay.clear)
    menu.addSeparator()
    menu.addAction("Close and discard", app.quit)
    tray.setContextMenu(menu)
    tray.show()

    # second instance asks us to surface
    def on_new_connection():
        while server.hasPendingConnections():
            conn = server.nextPendingConnection()
            trace(f"new connection {conn}")
            if conn:
                conn.readyRead.connect(lambda c=conn: palette.show() or palette.raise_())
                conn.disconnected.connect(conn.deleteLater)

    server.newConnection.connect(on_new_connection)

    overlay.show()
    palette.show()
    QTimer.singleShot(0, lambda: set_mode("draw"))
    QTimer.singleShot(120, lambda: report_hotkeys())
    QTimer.singleShot(60, sync)
    if not test_mode:
        QTimer.singleShot(700, lambda: tray.showMessage(
            APP_NAME,
            "Drawing is active. Press Ctrl+Alt+D to click through to the app underneath.",
            QSystemTrayIcon.MessageIcon.Information, 6000))

    def report_hotkeys():
        registered = register_hotkeys(int(palette.winId()))
        if test_mode:
            print("hotkeys registered:", registered)
            print("palette geometry:", palette.geometry())
            print("overlay geometry:", overlay.geometry())
            QTimer.singleShot(600, probe_click_through)

    def probe_click_through():
        set_mode("pass")
        print("mode=pass, click_through flag:", overlay.click_through)
        QTimer.singleShot(600, finish_probe)

    def finish_probe():
        set_mode("draw")
        print("mode=draw, click_through flag:", overlay.click_through)
        print("visible overlay:", overlay.isVisible(), "palette:", palette.isVisible())
        QTimer.singleShot(300, app.quit)

    def cleanup():
        trace("aboutToQuit -> cleanup")
        try:
            unregister_hotkeys(int(palette.winId()))
        except Exception:
            pass
        tray.hide()
        QLocalServer.removeServer(PIPE_NAME)

    app.aboutToQuit.connect(cleanup)

    trace(f"exec start overlay={overlay.isVisible()} palette={palette.isVisible()}")
    code = app.exec()
    trace(f"exec returned {code}")
    return code



if __name__ == "__main__":
    import traceback

    def _log_error(text: str):
        from pathlib import Path as _Path

        log_path = _Path(__file__).with_name("app-error.log")
        with open(log_path, "a", encoding="utf-8") as fh:
            import time as _time

            fh.write(f"\n--- {_time.strftime('%Y-%m-%d %H:%M:%S')} ---\n")
            fh.write(text)

    def _excepthook(exc_type, exc, tb):
        _log_error("".join(traceback.format_exception(exc_type, exc, tb)))
        sys.__excepthook__(exc_type, exc, tb)

    sys.excepthook = _excepthook

    try:
        code = main()
    except SystemExit:
        raise
    except BaseException:
        _log_error(traceback.format_exc())
        raise
    trace(f"main finished code={code}")
    sys.exit(code)
