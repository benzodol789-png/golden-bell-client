"""Noninteractive activity HUD; no sockets, popups, focus requests or audio."""
import ctypes
from ctypes import wintypes
import sys
import time
import tkinter as tk

from activity_countdown import label

ALPHA = 0.66


def overlay_geometry(work_area, scale=1.0):
    """Fit the window within the selected monitor's taskbar-excluding rectangle."""
    left, top, right, bottom = work_area
    scale = max(0.75, min(float(scale), 4.0))
    margin = max(8, round(18 * scale))
    width = min(round(268 * scale), max(1, right - left - 2 * margin))
    height = min(round(104 * scale), max(1, bottom - top - 2 * margin))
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

    def configure(self, window, alpha=ALPHA):
        if self.user32 is None:
            return False  # Never expose an input-blocking fallback HUD.
        handle = self.handle(window)
        style = self.get_style(handle, -20)
        # Layered + transparent hit-testing + no activation + no taskbar entry.
        wanted = (style | 0x80000 | 0x20 | 0x08000000 | 0x80) & ~0x40000
        ctypes.set_last_error(0)
        result = self.set_style(handle, -20, wanted)
        if result == 0 and ctypes.get_last_error():
            return False
        return bool(self.user32.SetLayeredWindowAttributes(handle, 0, round(alpha * 255), 2))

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
        self.scale = None
        self.last_text = None
        self.native = _WindowsPlatform()
        self.window = tk.Toplevel(root, takefocus=False)
        self.window.withdraw()
        self.window.overrideredirect(True)
        self.window.configure(background="#172033")
        self.window.attributes("-alpha", ALPHA)
        self.window.attributes("-topmost", True)
        self.window.protocol("WM_DELETE_WINDOW", self.clear)
        self.heading = tk.Label(self.window, text="", background="#172033", foreground="#D4DBE7",
                                takefocus=False, anchor="center")
        self.heading.pack(fill="x", pady=(8, 0))
        self.counter = tk.Label(self.window, text="", background="#172033", foreground="#F1F5F9",
                                takefocus=False, anchor="center")
        self.counter.pack(fill="x")
        self.detail = tk.Label(self.window, text="", background="#172033", foreground="#D4DBE7",
                               takefocus=False, anchor="center")
        self.detail.pack(fill="x")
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
        if self.visible:
            self.window.withdraw()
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

    def refresh(self):
        if self.closed:
            return
        try:
            now = time.monotonic()
            view = self.model.view(now)
            if not view["visible"]:
                self._hide()
                return
            if not self.visible or self.last_layout_at is None or now - self.last_layout_at >= 1:
                placement = self.native.placement(self.root)
                if placement is None:
                    self._hide()
                    return
                work_area, scale = placement
                geometry = overlay_geometry(work_area, scale)
                if scale != self.scale:
                    self.heading.configure(font=("Segoe UI", -round(15 * scale)))
                    self.counter.configure(font=("Segoe UI", -round(34 * scale), "bold"))
                    self.detail.configure(font=("Segoe UI", -round(12 * scale)))
                    self.scale = scale
                if geometry != self.geometry:
                    self.window.geometry(f"{geometry[0]}x{geometry[1]}{geometry[2]:+d}{geometry[3]:+d}")
                    self.geometry = geometry
                self.window.update_idletasks()
                if not self.native.configure(self.window):
                    self._hide()
                    return
                if not self.visible:
                    self.window.deiconify()
                if not self.native.show(self.window, geometry):
                    self.window.withdraw()
                    self.visible = False
                    return
                self.visible, self.last_layout_at = True, now
            color = "#FCA5A5" if view["over"] else "#FDE68A" if view["warning"] else "#F1F5F9"
            detail = ("กำลังเทียบเวลา" if view["phase"] == "syncing" else
                      "เกินเวลาจริง" if view["over"] else "เหลือเวลา" if view["seconds"] else "กำลังครบเวลาจริง")
            text = (view["activity"], label(view), detail, color)
            if text != self.last_text:
                self.heading.configure(text=text[0])
                self.counter.configure(text=text[1], foreground=text[3])
                self.detail.configure(text=text[2])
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
        try:
            self.window.destroy()
        except tk.TclError:
            pass
