"""Activity HUD with click-through timing and a no-activate dismiss control."""
import ctypes
from ctypes import wintypes
import sys
import time
import tkinter as tk

from activity_countdown import label

ALPHA = 0.20  # Background: 80% transparent; digits remain fully opaque.
BACKGROUND = "#142238"
TRANSPARENT = "#010203"
NORMAL_COLOR = "#FFF3A3"
WARNING_COLOR = "#FF535E"
OVERDUE_COLOR = "#FF535E"

SEGMENTS = {"0": "abcdef", "1": "bc", "2": "abdeg", "3": "abcdg", "4": "bcfg",
            "5": "acdfg", "6": "acdefg", "7": "abc", "8": "abcdefg", "9": "abcdfg", "-": "g"}


def draw_caption(canvas, text, color, width, height, font_size, scale=1.0):
    """Opaque outlined text remains readable above a pale underlying window."""
    canvas.delete("caption")
    x, y = width / 2, height / 2
    offset = max(1, round(scale))
    options = {"text": text, "font": ("Segoe UI", -round(font_size * scale)), "tags": "caption"}
    for dx, dy in ((-1, -1), (-1, 0), (-1, 1), (0, -1), (0, 1), (1, -1), (1, 0), (1, 1)):
        canvas.create_text(x + dx * offset, y + dy * offset, fill="#0D1522", **options)
    canvas.create_text(x, y, fill=color, **options)


def draw_segments(canvas, text, color, width, height):
    """Draw crisp lit segments only; unlit areas retain the transparent color key."""
    canvas.delete("digits")
    units = sum(12 if character == ":" else 32 for character in text) + max(0, len(text) - 1) * 7
    scale = min(max(1, width - 4) / max(1, units), max(1, height - 4) / 58)
    x, y = (width - units * scale) / 2, (height - 58 * scale) / 2
    shapes = {
        "a": (5, 0, 27, 0, 31, 4, 26, 7, 6, 7, 1, 4),
        "g": (6, 25, 26, 25, 31, 29, 26, 33, 6, 33, 1, 29),
        "d": (6, 51, 26, 51, 31, 54, 27, 58, 5, 58, 1, 54),
        "f": (0, 6, 7, 10, 7, 23, 0, 27),
        "b": (32, 6, 32, 27, 25, 23, 25, 10),
        "e": (0, 31, 7, 35, 7, 48, 0, 52),
        "c": (32, 31, 32, 52, 25, 48, 25, 35),
    }
    for character in text:
        if character == ":":
            for center in (19, 39):
                canvas.create_oval(x + 3 * scale, y + (center - 3) * scale,
                                   x + 9 * scale, y + (center + 3) * scale,
                                   fill=color, outline="#0D1522", width=max(1, scale), tags="digits")
            x += 19 * scale
        else:
            for segment in SEGMENTS.get(character, ""):
                points = shapes[segment]
                canvas.create_polygon(*(x + value * scale if index % 2 == 0 else y + value * scale
                                        for index, value in enumerate(points)),
                                      fill=color, outline="#0D1522", width=max(1, scale), tags="digits")
            x += 39 * scale


def overlay_geometry(work_area, scale=1.0):
    """Fit the window within the selected monitor's taskbar-excluding rectangle."""
    left, top, right, bottom = work_area
    scale = max(0.75, min(float(scale), 4.0))
    margin = max(8, round(18 * scale))
    width = min(round(286 * scale), max(1, right - left - 2 * margin))
    height = min(round(128 * scale), max(1, bottom - top - 2 * margin))
    return width, height, max(left, right - width - margin), max(top, bottom - height - margin)


class _WindowsPlatform:
    """Use native no-activate/click-through flags, without changing process DPI mode."""
    def __init__(self):
        self.user32 = ctypes.WinDLL("user32", use_last_error=True) if sys.platform == "win32" else None
        if self.user32 is None:
            return
        library = self.user32
        self.get_style = getattr(library, "GetWindowLongPtrW", library.GetWindowLongW)
        self.set_style = getattr(library, "SetWindowLongPtrW", library.SetWindowLongW)
        self.get_style.argtypes = (wintypes.HWND, ctypes.c_int)
        self.get_style.restype = ctypes.c_ssize_t
        self.set_style.argtypes = (wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t)
        self.set_style.restype = ctypes.c_ssize_t
        library.GetAncestor.argtypes = (wintypes.HWND, wintypes.UINT)
        library.GetAncestor.restype = wintypes.HWND
        library.MonitorFromWindow.argtypes = (wintypes.HWND, wintypes.DWORD)
        library.MonitorFromWindow.restype = wintypes.HANDLE
        library.GetMonitorInfoW.argtypes = (wintypes.HANDLE, ctypes.c_void_p)
        library.GetMonitorInfoW.restype = wintypes.BOOL
        library.SetWindowPos.argtypes = (wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
                                        ctypes.c_int, ctypes.c_int, wintypes.UINT)
        library.SetWindowPos.restype = wintypes.BOOL
        library.SetLayeredWindowAttributes.argtypes = (wintypes.HWND, wintypes.DWORD, wintypes.BYTE, wintypes.DWORD)
        library.SetLayeredWindowAttributes.restype = wintypes.BOOL
        if hasattr(library, "GetDpiForWindow"):
            library.GetDpiForWindow.argtypes = (wintypes.HWND,)
            library.GetDpiForWindow.restype = wintypes.UINT

    def handle(self, window):
        handle = window.winfo_id()
        return self.user32.GetAncestor(handle, 2) or handle

    def configure(self, window, alpha=ALPHA, color_key=None, click_through=True):
        if self.user32 is None:
            return False  # Never expose an input-blocking fallback HUD.
        handle = self.handle(window)
        style = self.get_style(handle, -20)
        wanted = (style | 0x80000 | 0x08000000 | 0x80) & ~0x40000
        wanted = wanted | 0x20 if click_through else wanted & ~0x20
        ctypes.set_last_error(0)
        result = self.set_style(handle, -20, wanted)
        if result == 0 and ctypes.get_last_error():
            return False
        key = 0
        if color_key is not None:
            red, green, blue = (int(color_key[index:index + 2], 16) for index in (1, 3, 5))
            key = red | (green << 8) | (blue << 16)
        return bool(self.user32.SetLayeredWindowAttributes(handle, key, round(alpha * 255),
                                                           3 if color_key is not None else 2))

    def placement(self, root):
        if self.user32 is None:
            return None

        class MonitorInfo(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT),
                        ("rcWork", wintypes.RECT), ("dwFlags", wintypes.DWORD)]

        handle = self.handle(root)
        monitor = self.user32.MonitorFromWindow(handle, 2)
        info = MonitorInfo()
        info.cbSize = ctypes.sizeof(info)
        if not monitor or not self.user32.GetMonitorInfoW(monitor, ctypes.byref(info)):
            return None
        rectangle = info.rcWork
        dpi = self.user32.GetDpiForWindow(handle) if hasattr(self.user32, "GetDpiForWindow") else 96
        return (rectangle.left, rectangle.top, rectangle.right, rectangle.bottom), (dpi or 96) / 96.0

    def show(self, window, geometry):
        if self.user32 is None:
            return False
        width, height, left, top = geometry
        return bool(self.user32.SetWindowPos(self.handle(window), wintypes.HWND(-1), left, top, width, height,
                                             0x0010 | 0x0040 | 0x0200))


class ActivityOverlay:
    """All methods run on Tk's thread; receive time must be captured before queuing."""
    def __init__(self, root, model):
        self.root, self.model = root, model
        self.closed, self.visible = False, False
        self.after_id = None
        self.last_layout_at = None
        self.geometry = None
        self.dismiss_geometry = None
        self.scale = None
        self.last_text = None
        self.dismissed_event_id = None
        self.display_text = ""
        self.native = _WindowsPlatform()
        self.background = tk.Toplevel(root, takefocus=False)
        self.background.withdraw()
        self.background.overrideredirect(True)
        self.background.configure(background=BACKGROUND)
        self.background.attributes("-alpha", ALPHA)
        self.background.attributes("-topmost", True)
        self.background.protocol("WM_DELETE_WINDOW", self.clear)
        self.window = tk.Toplevel(root, takefocus=False)
        self.window.withdraw()
        self.window.overrideredirect(True)
        self.window.configure(background=TRANSPARENT)
        self.transparency_ready = False
        if sys.platform == "win32":
            try:
                self.window.attributes("-transparentcolor", TRANSPARENT)
                self.transparency_ready = True
            except tk.TclError:
                pass
        self.window.attributes("-alpha", 1.0)
        self.window.attributes("-topmost", True)
        self.window.protocol("WM_DELETE_WINDOW", self.clear)
        self.heading = tk.Canvas(self.window, background=TRANSPARENT, takefocus=False, highlightthickness=0,
                                 borderwidth=0)
        self.heading.pack(fill="x", pady=(9, 3))
        self.counter = tk.Canvas(self.window, background=TRANSPARENT, takefocus=False, highlightthickness=0,
                                 borderwidth=0)
        self.counter.pack(fill="x")
        self.detail = tk.Canvas(self.window, background=TRANSPARENT, takefocus=False, highlightthickness=0,
                                borderwidth=0)
        self.detail.pack(fill="x", pady=(3, 0))
        self.dismiss_window = tk.Toplevel(root, takefocus=False)
        self.dismiss_window.withdraw()
        self.dismiss_window.overrideredirect(True)
        self.dismiss_window.configure(background="#24354D")
        self.dismiss_window.attributes("-alpha", 1.0)
        self.dismiss_window.attributes("-topmost", True)
        self.dismiss_window.protocol("WM_DELETE_WINDOW", self.dismiss)
        self.dismiss_button = tk.Button(
            self.dismiss_window, text="×", command=self.dismiss, takefocus=False,
            borderwidth=0, relief="flat", font=("Segoe UI", 13, "bold"),
            foreground="#FFFFFF", background="#24354D",
            activeforeground="#FFFFFF", activebackground="#324964")
        self.dismiss_button.pack(fill="both", expand=True)
        self._schedule()

    def _schedule(self):
        if not self.closed and self.after_id is None:
            self.after_id = self.root.after(100, self._tick)

    def _tick(self):
        self.after_id = None
        try:
            self.refresh()
        finally:
            self._schedule()

    def _hide(self):
        for window in (self.dismiss_window, self.window, self.background):
            try:
                window.withdraw()
            except tk.TclError:
                pass
        self.visible = False

    def receive(self, payload, received_mono=None):
        if self.closed:
            return False
        accepted = self.model.accept(payload, time.monotonic() if received_mono is None else received_mono)
        if accepted:
            self.refresh()
        return accepted

    def clear(self):
        self.model.clear()
        self._hide()
        self.last_text = None

    def dismiss(self):
        view = self.model.view(time.monotonic())
        event_id = view.get("event_id")
        if event_id:
            self.dismissed_event_id = event_id
        self._hide()

    def refresh(self):
        if self.closed:
            return
        try:
            if not self.transparency_ready:
                self._hide()
                return
            now = time.monotonic()
            view = self.model.view(now)
            if not view["visible"]:
                if view["phase"] == "idle":
                    self.dismissed_event_id = None
                self._hide()
                return
            event_id = view.get("event_id")
            if event_id == self.dismissed_event_id:
                self._hide()
                return
            if self.dismissed_event_id is not None:
                self.dismissed_event_id = None
                self.last_text = None
            if not self.visible or self.last_layout_at is None or now - self.last_layout_at >= 1:
                placement = self.native.placement(self.root)
                if placement is None:
                    self._hide()
                    return
                work_area, scale = placement
                geometry = overlay_geometry(work_area, scale)
                scale_changed = scale != self.scale
                if scale_changed:
                    self.heading.configure(height=round(23 * scale))
                    self.detail.configure(height=round(18 * scale))
                    self.scale = scale
                    self.last_text = None
                if geometry != self.geometry or scale_changed:
                    for window in (self.background, self.window):
                        window.geometry(f"{geometry[0]}x{geometry[1]}{geometry[2]:+d}{geometry[3]:+d}")
                    button_size = max(1, min(round(28 * scale), geometry[0], geometry[1]))
                    button_margin = min(max(2, round(6 * scale)),
                                        max(0, geometry[0] - button_size),
                                        max(0, geometry[1] - button_size))
                    button_geometry = (button_size, button_size,
                                       geometry[2] + geometry[0] - button_size - button_margin,
                                       geometry[3] + button_margin)
                    self.dismiss_window.geometry(
                        f"{button_size}x{button_size}{button_geometry[2]:+d}{button_geometry[3]:+d}")
                    self.dismiss_geometry = button_geometry
                    self.counter.configure(height=max(1, min(round(64 * scale), geometry[1] - round(54 * scale))))
                    self.geometry = geometry
                    self.last_text = None
                self.background.update_idletasks()
                self.window.update_idletasks()
                self.dismiss_window.update_idletasks()
                if (not self.native.configure(self.background, alpha=ALPHA)
                        or not self.native.configure(self.window, alpha=1.0, color_key=TRANSPARENT)
                        or not self.native.configure(self.dismiss_window, alpha=1.0, click_through=False)):
                    self._hide()
                    return
                for window in (self.background, self.window, self.dismiss_window):
                    if not self.visible:
                        window.deiconify()
                    window_geometry = self.dismiss_geometry if window is self.dismiss_window else geometry
                    if not self.native.show(window, window_geometry):
                        self._hide()
                        return
                self.visible, self.last_layout_at = True, now
            color = OVERDUE_COLOR if view["over"] else WARNING_COLOR if view["warning"] else NORMAL_COLOR
            detail = ("กำลังเทียบเวลา" if view["phase"] == "syncing" else
                      "เกินเวลาจริง" if view["over"] else "เหลือเวลา" if view["seconds"] else "กำลังครบเวลาจริง")
            text = (view["activity"], label(view), detail, color)
            if text != self.last_text:
                draw_caption(self.heading, text[0], "#DBE4F1", self.geometry[0], round(23 * self.scale),
                             15, self.scale)
                draw_segments(self.counter, text[1], text[3], self.geometry[0],
                              max(1, min(round(64 * self.scale), self.geometry[1] - round(54 * self.scale))))
                draw_caption(self.detail, text[2], "#B7C7DD", self.geometry[0], round(18 * self.scale),
                             12, self.scale)
                self.display_text = text[1]
                self.last_text = text
        except (tk.TclError, OSError, AttributeError):
            self._hide()

    def close(self):
        if self.closed:
            return
        self.closed = True
        if self.after_id is not None:
            try:
                self.root.after_cancel(self.after_id)
            except tk.TclError:
                pass
            self.after_id = None
        self.visible = False
        for window in (self.dismiss_window, self.window, self.background):
            try:
                window.destroy()
            except tk.TclError:
                pass
