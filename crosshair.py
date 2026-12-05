"""A Windows-only, click-through FPS crosshair overlay.

The overlay only paints a small transparent window. It does not inspect,
inject into, or otherwise communicate with a game process.
"""

from __future__ import annotations

import ctypes
import json
import math
import sys
import struct
import subprocess
import tkinter as tk
import zlib
from ctypes import wintypes
from pathlib import Path
from tkinter import colorchooser, messagebox, ttk


if sys.platform != "win32":
    raise SystemExit("此程序目前只支持 Windows。")


USER32 = ctypes.windll.user32
KERNEL32 = ctypes.windll.kernel32
# Explicit pointer-sized signatures are needed on 64-bit Windows. Without
# these, ctypes' default 32-bit return type can truncate a window procedure
# address when the overlay subclasses its Tk window.
USER32.GetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int]
USER32.GetWindowLongPtrW.restype = ctypes.c_ssize_t
USER32.SetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
USER32.SetWindowLongPtrW.restype = ctypes.c_ssize_t
USER32.CallWindowProcW.argtypes = [ctypes.c_ssize_t, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
USER32.CallWindowProcW.restype = ctypes.c_ssize_t
USER32.SetLayeredWindowAttributes.argtypes = [wintypes.HWND, wintypes.COLORREF, ctypes.c_ubyte, wintypes.DWORD]
USER32.SetLayeredWindowAttributes.restype = wintypes.BOOL
KERNEL32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
KERNEL32.GetModuleHandleW.restype = wintypes.HMODULE
USER32.RegisterClassExW.argtypes = [ctypes.c_void_p]
USER32.RegisterClassExW.restype = wintypes.ATOM
USER32.CreateWindowExW.argtypes = [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR,
                                   wintypes.DWORD, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                   ctypes.c_int, wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE,
                                   wintypes.LPVOID]
USER32.CreateWindowExW.restype = wintypes.HWND
USER32.DestroyWindow.argtypes = [wintypes.HWND]
USER32.DestroyWindow.restype = wintypes.BOOL
USER32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
USER32.ShowWindow.restype = wintypes.BOOL
USER32.InvalidateRect.argtypes = [wintypes.HWND, ctypes.c_void_p, wintypes.BOOL]
USER32.UpdateWindow.argtypes = [wintypes.HWND]
USER32.UpdateWindow.restype = wintypes.BOOL
USER32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
                                ctypes.c_int, ctypes.c_int, wintypes.UINT]
USER32.SetWindowPos.restype = wintypes.BOOL
USER32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
USER32.DefWindowProcW.restype = ctypes.c_ssize_t
USER32.BeginPaint.argtypes = [wintypes.HWND, ctypes.c_void_p]
USER32.BeginPaint.restype = wintypes.HDC
USER32.EndPaint.argtypes = [wintypes.HWND, ctypes.c_void_p]
USER32.EndPaint.restype = wintypes.BOOL
USER32.GetDC.argtypes = [wintypes.HWND]
USER32.GetDC.restype = wintypes.HDC
USER32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
USER32.ReleaseDC.restype = ctypes.c_int
USER32.LoadImageW.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT, ctypes.c_int, ctypes.c_int, wintypes.UINT]
USER32.LoadImageW.restype = wintypes.HANDLE
USER32.LoadIconW.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR]
USER32.LoadIconW.restype = wintypes.HICON
USER32.ValidateRect.argtypes = [wintypes.HWND, ctypes.c_void_p]
USER32.ValidateRect.restype = wintypes.BOOL

GDI32 = ctypes.windll.gdi32
GDI32.CreateSolidBrush.argtypes = [wintypes.COLORREF]
GDI32.CreateSolidBrush.restype = wintypes.HBRUSH
GDI32.CreatePen.argtypes = [ctypes.c_int, ctypes.c_int, wintypes.COLORREF]
GDI32.CreatePen.restype = wintypes.HANDLE
GDI32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
GDI32.SelectObject.restype = wintypes.HGDIOBJ
GDI32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
GDI32.DeleteObject.restype = wintypes.BOOL
GDI32.MoveToEx.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_void_p]
GDI32.MoveToEx.restype = wintypes.BOOL
GDI32.LineTo.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int]
GDI32.LineTo.restype = wintypes.BOOL
GDI32.Ellipse.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int]
GDI32.Ellipse.restype = wintypes.BOOL
USER32.FillRect.argtypes = [wintypes.HDC, ctypes.POINTER(wintypes.RECT), wintypes.HBRUSH]
USER32.FillRect.restype = ctypes.c_int

WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)


class WNDCLASSEXW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.UINT), ("style", wintypes.UINT), ("lpfnWndProc", WNDPROC),
        ("cbClsExtra", ctypes.c_int), ("cbWndExtra", ctypes.c_int), ("hInstance", wintypes.HINSTANCE),
        ("hIcon", wintypes.HICON), ("hCursor", ctypes.c_void_p), ("hbrBackground", wintypes.HBRUSH),
        ("lpszMenuName", wintypes.LPCWSTR), ("lpszClassName", wintypes.LPCWSTR), ("hIconSm", wintypes.HICON),
    ]


class PAINTSTRUCT(ctypes.Structure):
    _fields_ = [
        ("hdc", wintypes.HDC), ("fErase", wintypes.BOOL), ("rcPaint", wintypes.RECT),
        ("fRestore", wintypes.BOOL), ("fIncUpdate", wintypes.BOOL), ("rgbReserved", ctypes.c_byte * 32),
    ]


class NOTIFYICONDATAW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD), ("hWnd", wintypes.HWND), ("uID", wintypes.UINT),
        ("uFlags", wintypes.UINT), ("uCallbackMessage", wintypes.UINT), ("hIcon", wintypes.HICON),
        ("szTip", wintypes.WCHAR * 128), ("dwState", wintypes.DWORD), ("dwStateMask", wintypes.DWORD),
        ("szInfo", wintypes.WCHAR * 256), ("uTimeout", wintypes.UINT),
        ("szInfoTitle", wintypes.WCHAR * 64), ("dwInfoFlags", wintypes.DWORD),
        ("guidItem", ctypes.c_byte * 16), ("hBalloonIcon", wintypes.HICON),
    ]


SHELL32 = ctypes.windll.shell32
SHELL32.Shell_NotifyIconW.argtypes = [wintypes.DWORD, ctypes.POINTER(NOTIFYICONDATAW)]
SHELL32.Shell_NotifyIconW.restype = wintypes.BOOL
USER32.DestroyIcon.argtypes = [wintypes.HICON]
USER32.DestroyIcon.restype = wintypes.BOOL
USER32.SetProcessDPIAware.argtypes = []
USER32.SetProcessDPIAware.restype = wintypes.BOOL

try:
    USER32.SetProcessDPIAware()
except AttributeError:
    pass

GWL_EXSTYLE = -20
GWL_WNDPROC = -4
WS_EX_LAYERED = 0x00080000
WS_EX_TRANSPARENT = 0x00000020
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_NOACTIVATE = 0x08000000
LWA_COLORKEY = 0x00000001
WS_POPUP = 0x80000000
CS_HREDRAW = 0x0002
CS_VREDRAW = 0x0001
CW_USEDEFAULT = -2147483648
SW_HIDE = 0
SW_SHOW = 5
WM_PAINT = 0x000F
WM_ERASEBKGND = 0x0014
WM_DESTROY = 0x0002
WM_APP = 0x8000
WM_TRAY = WM_APP + 42
WM_LBUTTONDBLCLK = 0x0203
WM_RBUTTONUP = 0x0205
NIM_ADD = 0x00000000
NIM_DELETE = 0x00000002
NIM_SETVERSION = 0x00000004
NIF_MESSAGE = 0x00000001
NIF_ICON = 0x00000002
NIF_TIP = 0x00000004
IMAGE_ICON = 1
LR_LOADFROMFILE = 0x00000010
LR_DEFAULTSIZE = 0x00000040
HWND_MESSAGE = -3
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOACTIVATE = 0x0010
SWP_SHOWWINDOW = 0x0040
HWND_TOPMOST = -1
WM_NCHITTEST = 0x0084
WM_MOUSEACTIVATE = 0x0021
HTTRANSPARENT = -1
MA_NOACTIVATE = 3

TRANSPARENT_KEY = "#010101"
OVERLAY_SIZE = 320
CONFIG_PATH = Path(__file__).with_name("crosshair_settings.json")

PRESETS = {
    "霓虹经典": {"style": "十字", "color": "#39f2a5", "length": 18, "thickness": 2, "gap": 7, "outline": 2, "dot": 4},
    "赛博断线": {"style": "四角", "color": "#55e7ff", "length": 18, "thickness": 3, "gap": 9, "outline": 2, "dot": 3},
    "紫电环刃": {"style": "环形十字", "color": "#d66bff", "length": 15, "thickness": 2, "gap": 6, "outline": 2, "dot": 3},
    "锁定四点": {"style": "四点", "color": "#ffe28a", "length": 17, "thickness": 2, "gap": 7, "outline": 1, "dot": 6},
    "三角猎手": {"style": "三角", "color": "#ff5fcf", "length": 22, "thickness": 3, "gap": 5, "outline": 2, "dot": 3},
    "像素花瓣": {"style": "花瓣", "color": "#ff8a58", "length": 16, "thickness": 2, "gap": 5, "outline": 2, "dot": 3},
    "星芒爆裂": {"style": "星芒", "color": "#f8f8ff", "length": 15, "thickness": 2, "gap": 4, "outline": 2, "dot": 4},
    "幽灵微点": {"style": "点", "color": "#b8ff6a", "length": 10, "thickness": 2, "gap": 2, "outline": 1, "dot": 7},
}
STYLE_OPTIONS = ["十字", "十字 + 中心点", "中心点", "点", "圆圈", "四角", "环形十字", "四点", "三角", "花瓣", "星芒"]


def _virtual_monitors() -> list[tuple[int, int, int, int, str]]:
    """Return monitor rectangles as (left, top, right, bottom, label)."""
    monitors: list[tuple[int, int, int, int, str]] = []
    callback_type = ctypes.WINFUNCTYPE(
        wintypes.BOOL,
        wintypes.HMONITOR,
        wintypes.HDC,
        ctypes.POINTER(wintypes.RECT),
        wintypes.LPARAM,
    )

    def callback(_monitor, _dc, rect_ptr, _data):
        rect = rect_ptr.contents
        monitors.append((rect.left, rect.top, rect.right, rect.bottom, f"显示器 {len(monitors) + 1}"))
        return True

    USER32.EnumDisplayMonitors(None, None, callback_type(callback), 0)
    if not monitors:
        width = USER32.GetSystemMetrics(0)
        height = USER32.GetSystemMetrics(1)
        monitors.append((0, 0, width, height, "显示器 1"))
    return monitors


class NativeOverlay:
    """Native color-keyed layered window that exposes only painted pixels."""

    _class_name = "CrosshairNativeOverlay"

    def __init__(self, settings: dict, monitors: list[tuple[int, int, int, int, str]]):
        self.settings = settings
        self.monitors = monitors
        self._visible = False
        self._hinstance = KERNEL32.GetModuleHandleW(None)
        self._wnd_proc = WNDPROC(self._window_proc)
        window_class = WNDCLASSEXW(
            ctypes.sizeof(WNDCLASSEXW), CS_HREDRAW | CS_VREDRAW, self._wnd_proc, 0, 0,
            self._hinstance, None, None, None, None, self._class_name, None,
        )
        USER32.RegisterClassExW(ctypes.byref(window_class))
        self.hwnd = USER32.CreateWindowExW(
            WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE,
            self._class_name, "FPS Crosshair", WS_POPUP,
            0, 0, OVERLAY_SIZE, OVERLAY_SIZE, None, None, self._hinstance, None,
        )
        if not self.hwnd:
            raise OSError("无法创建准星窗口")
        USER32.SetLayeredWindowAttributes(self.hwnd, 0x010101, 0, LWA_COLORKEY)
        self.reposition()

    def winfo_id(self):
        return self.hwnd

    def winfo_viewable(self):
        return self._visible

    def reposition(self):
        index = max(0, min(int(self.settings.get("monitor", 0)), len(self.monitors) - 1))
        left, top, right, bottom, _ = self.monitors[index]
        x = left + ((right - left) - OVERLAY_SIZE) // 2
        y = top + ((bottom - top) - OVERLAY_SIZE) // 2
        flags = SWP_NOACTIVATE | (SWP_SHOWWINDOW if self._visible else 0)
        USER32.SetWindowPos(self.hwnd, HWND_TOPMOST, x, y, OVERLAY_SIZE, OVERLAY_SIZE, flags)

    def set_visible(self, visible: bool):
        self._visible = bool(visible)
        USER32.ShowWindow(self.hwnd, SW_SHOW if self._visible else SW_HIDE)
        if self._visible:
            self.reposition()
            self.redraw()

    @staticmethod
    def _colorref(value: str, opacity: int) -> int:
        try:
            value = value.lstrip("#")
            red, green, blue = int(value[0:2], 16), int(value[2:4], 16), int(value[4:6], 16)
        except (ValueError, IndexError):
            red, green, blue = 0, 255, 102
        scale = max(0.1, min(1.0, opacity / 100.0))
        red = round(red * scale + 1 * (1 - scale))
        green = round(green * scale + 1 * (1 - scale))
        blue = round(blue * scale + 1 * (1 - scale))
        return red | (green << 8) | (blue << 16)

    @staticmethod
    def _dim_color(color: int, factor: float) -> int:
        factor = max(0.08, min(1.0, factor))
        red = round((color & 0xFF) * factor)
        green = round(((color >> 8) & 0xFF) * factor)
        blue = round(((color >> 16) & 0xFF) * factor)
        return red | (green << 8) | (blue << 16)

    def redraw(self):
        USER32.InvalidateRect(self.hwnd, None, True)
        USER32.UpdateWindow(self.hwnd)

    def _paint(self, hdc: wintypes.HDC):
        settings = self.settings
        background = GDI32.CreateSolidBrush(0x010101)
        rect = wintypes.RECT(0, 0, OVERLAY_SIZE, OVERLAY_SIZE)
        USER32.FillRect(hdc, ctypes.byref(rect), background)
        GDI32.DeleteObject(background)

        color = self._colorref(settings.get("color", "#00ff66"), int(settings.get("opacity", 100)))
        thickness = max(1, int(settings.get("thickness", 2)))
        length = max(1, int(settings.get("length", 18)))
        gap = max(0, int(settings.get("gap", 7)))
        outline = max(0, int(settings.get("outline", 2)))
        dot = max(1, int(settings.get("dot", 4)))
        style = settings.get("style", "十字")
        cx = cy = OVERLAY_SIZE // 2
        pulse = float(settings.get("_pulse", 1.0))
        effect = bool(settings.get("effect", True))

        def line(x1, y1, x2, y2):
            if effect:
                self._draw_line(hdc, x1, y1, x2, y2, self._dim_color(color, 0.18 + pulse * 0.12),
                                thickness + 5 + round(pulse * 2))
            if outline:
                self._draw_line(hdc, x1, y1, x2, y2, 0x000000, thickness + outline * 2)
            self._draw_line(hdc, x1, y1, x2, y2, color, thickness)

        if style in ("十字", "十字 + 中心点"):
            line(cx - gap - length, cy, cx - gap, cy)
            line(cx + gap, cy, cx + gap + length, cy)
            line(cx, cy - gap - length, cx, cy - gap)
            line(cx, cy + gap, cx, cy + gap + length)
        if style in ("十字 + 中心点", "中心点"):
            self._draw_dot(hdc, cx, cy, dot, color, outline)
        if style == "点":
            self._draw_dot(hdc, cx, cy, dot, color, 0)
        if style == "圆圈":
            radius = max(2, length + gap)
            if outline:
                self._draw_ellipse(hdc, cx - radius, cy - radius, cx + radius, cy + radius, 0x000000, outline * 2)
            self._draw_ellipse(hdc, cx - radius, cy - radius, cx + radius, cy + radius, color, thickness)
        if style == "四角":
            offset = gap + length
            for sx, sy in ((-1, -1), (1, -1), (-1, 1), (1, 1)):
                x, y = cx + sx * offset, cy + sy * offset
                line(x, y, x - sx * length, y)
                line(x, y, x, y - sy * length)
        if style == "环形十字":
            radius = max(2, length + gap)
            self._draw_ellipse(hdc, cx - radius, cy - radius, cx + radius, cy + radius, color, thickness)
            arm = max(4, length // 2)
            line(cx - radius - gap - arm, cy, cx - radius - gap, cy)
            line(cx + radius + gap, cy, cx + radius + gap + arm, cy)
            line(cx, cy - radius - gap - arm, cx, cy - radius - gap)
            line(cx, cy + radius + gap, cx, cy + radius + gap + arm)
        if style == "四点":
            distance = gap + length // 2
            for sx, sy in ((-1, -1), (1, -1), (-1, 1), (1, 1)):
                self._draw_dot(hdc, cx + sx * distance, cy + sy * distance, dot, color, outline)
        if style == "三角":
            top = (cx, cy - gap - length)
            left = (cx - length, cy + gap + length // 2)
            right = (cx + length, cy + gap + length // 2)
            line(*top, *left)
            line(*left, *right)
            line(*right, *top)
        if style == "花瓣":
            for sx, sy in ((-1, -1), (1, -1), (-1, 1), (1, 1)):
                line(cx + sx * gap, cy + sy * gap,
                     cx + sx * (gap + length), cy + sy * (gap + length))
        if style == "星芒":
            for sx, sy in ((-1, 0), (1, 0), (0, -1), (0, 1), (-1, -1), (1, -1), (-1, 1), (1, 1)):
                line(cx + sx * gap, cy + sy * gap,
                     cx + sx * (gap + length), cy + sy * (gap + length))

    @staticmethod
    def _draw_line(hdc, x1, y1, x2, y2, color, width):
        pen = GDI32.CreatePen(0, max(1, width), color)
        old = GDI32.SelectObject(hdc, pen)
        GDI32.MoveToEx(hdc, x1, y1, None)
        GDI32.LineTo(hdc, x2, y2)
        GDI32.SelectObject(hdc, old)
        GDI32.DeleteObject(pen)

    @staticmethod
    def _draw_ellipse(hdc, left, top, right, bottom, color, width):
        pen = GDI32.CreatePen(0, max(1, width), color)
        old = GDI32.SelectObject(hdc, pen)
        GDI32.Ellipse(hdc, left, top, right, bottom)
        GDI32.SelectObject(hdc, old)
        GDI32.DeleteObject(pen)

    @staticmethod
    def _draw_dot(hdc, cx, cy, diameter, color, outline):
        radius = diameter / 2
        brush = GDI32.CreateSolidBrush(color)
        pen = GDI32.CreatePen(0, max(1, outline), 0x000000 if outline else color)
        old_brush = GDI32.SelectObject(hdc, brush)
        old_pen = GDI32.SelectObject(hdc, pen)
        GDI32.Ellipse(hdc, round(cx - radius), round(cy - radius), round(cx + radius), round(cy + radius))
        GDI32.SelectObject(hdc, old_pen)
        GDI32.SelectObject(hdc, old_brush)
        GDI32.DeleteObject(pen)
        GDI32.DeleteObject(brush)

    def _window_proc(self, hwnd, message, wparam, lparam):
        if message == WM_NCHITTEST:
            return HTTRANSPARENT
        if message == WM_MOUSEACTIVATE:
            return MA_NOACTIVATE
        if message == WM_ERASEBKGND:
            return 1
        if message == WM_PAINT:
            paint = PAINTSTRUCT()
            hdc = USER32.BeginPaint(hwnd, ctypes.byref(paint))
            if hdc:
                self._paint(hdc)
            USER32.EndPaint(hwnd, ctypes.byref(paint))
            return 0
        return USER32.DefWindowProcW(hwnd, message, wparam, lparam)

    def destroy(self):
        if self.hwnd:
            USER32.DestroyWindow(self.hwnd)
            self.hwnd = None


def _png_chunk(kind: bytes, data: bytes) -> bytes:
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)


def _ensure_icon(path: Path) -> Path:
    if path.exists():
        return path
    pixels = bytearray()
    for y in range(32):
        pixels.append(0)
        for x in range(32):
            distance = ((x - 15.5) ** 2 + (y - 15.5) ** 2) ** 0.5
            if distance > 15:
                pixels.extend((10, 15, 21, 0))
            elif abs(x - 15.5) <= 1.5 or abs(y - 15.5) <= 1.5:
                pixels.extend((39, 217, 149, 255))
            else:
                pixels.extend((10, 15, 21, 255))
    png = b"\x89PNG\r\n\x1a\n"
    png += _png_chunk(b"IHDR", struct.pack(">IIBBBBB", 32, 32, 8, 6, 0, 0, 0))
    png += _png_chunk(b"IDAT", zlib.compress(bytes(pixels), 9))
    png += _png_chunk(b"IEND", b"")
    ico = struct.pack("<HHH", 0, 1, 1)
    ico += struct.pack("<BBBBHHII", 32, 32, 0, 0, 1, 32, len(png), 22)
    try:
        path.write_bytes(ico + png)
    except OSError:
        pass
    return path


class App:
    def __init__(self):
        self.root = tk.Tk()
        self.root.title("FPS 外置准星")
        self.root.resizable(False, False)
        self.root.protocol("WM_DELETE_WINDOW", self.hide_to_tray)
        self.monitors = _virtual_monitors()
        self.settings = self._load_settings()
        self._applying_preset = False
        self.overlay = NativeOverlay(self.settings, self.monitors)
        self._build_ui()
        self._apply_visibility()
        self._setup_tray()
        self._ensure_shortcuts()
        self._pulse_phase = 0.0
        self.root.after(100, self._keep_overlay_topmost)
        self.root.after(60, self._animate_effects)

    def _setup_tray(self):
        self._tray_icon_path = _ensure_icon(Path(__file__).with_name("crosshair.ico"))
        self._tray_hicon = USER32.LoadImageW(
            None, str(self._tray_icon_path), IMAGE_ICON, 32, 32, LR_LOADFROMFILE | LR_DEFAULTSIZE
        )
        self._tray_data = NOTIFYICONDATAW()
        self._tray_data.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
        self._tray_data.hWnd = self.root.winfo_id()
        self._tray_data.uID = 1
        self._tray_data.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
        self._tray_data.uCallbackMessage = WM_TRAY
        self._tray_data.hIcon = self._tray_hicon
        self._tray_data.szTip = "FPS 外置准星"
        SHELL32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(self._tray_data))
        self._tray_old_proc = USER32.GetWindowLongPtrW(self.root.winfo_id(), GWL_WNDPROC)

        @WNDPROC
        def tray_proc(hwnd, message, wparam, lparam):
            if message == WM_TRAY:
                event = lparam & 0xFFFF
                if event == WM_RBUTTONUP:
                    self._show_tray_menu()
                elif event == WM_LBUTTONDBLCLK:
                    self.show_from_tray()
                return 0
            return USER32.CallWindowProcW(self._tray_old_proc, hwnd, message, wparam, lparam)

        self._tray_proc = tray_proc
        USER32.SetWindowLongPtrW(self.root.winfo_id(), GWL_WNDPROC, ctypes.cast(tray_proc, ctypes.c_void_p).value)

    def _show_tray_menu(self):
        if getattr(self, "_tray_menu", None):
            self._tray_menu.destroy()
        menu = tk.Menu(self.root, tearoff=0, bg="#111821", fg="#e6edf5",
                       activebackground="#27d995", activeforeground="#08110f",
                       borderwidth=0, relief="flat")
        menu.add_command(label="显示设置", command=self.show_from_tray)
        menu.add_command(label="显示 / 隐藏准星", command=self._toggle_button)
        menu.add_separator()
        menu.add_command(label="退出程序", command=self._exit_app)
        self._tray_menu = menu
        menu.tk_popup(self.root.winfo_pointerx(), self.root.winfo_pointery())

    def show_from_tray(self):
        self.root.deiconify()
        self.root.lift()
        self.root.focus_force()

    def hide_to_tray(self):
        self._save_settings()
        self.root.withdraw()

    def _remove_tray(self):
        if hasattr(self, "_tray_data"):
            SHELL32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(self._tray_data))
        if getattr(self, "_tray_hicon", None):
            USER32.DestroyIcon(self._tray_hicon)
            self._tray_hicon = None

    def _ensure_shortcuts(self):
        helper = Path(__file__).with_name("create_shortcuts.vbs")
        launcher = Path(__file__).with_name("run_crosshair.vbs")
        if not helper.exists() or not launcher.exists():
            return
        try:
            subprocess.Popen(
                ["wscript.exe", str(helper), str(launcher), str(self._tray_icon_path)],
                creationflags=0x08000000,
                close_fds=True,
            )
        except OSError:
            pass

    def _exit_app(self):
        self._save_settings()
        self._remove_tray()
        self.overlay.destroy()
        self.root.destroy()

    def close(self):
        self._exit_app()

    def _load_settings(self) -> dict:
        defaults = {
            "color": "#00ff66", "opacity": 100, "style": "十字",
            "length": 18, "thickness": 2, "gap": 7, "outline": 2, "dot": 4,
            "monitor": 0, "enabled": True, "preset": "霓虹经典", "effect": True,
        }
        try:
            values = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
            if isinstance(values, dict):
                defaults.update(values)
        except (OSError, ValueError):
            pass
        return defaults

    def _preset_changed(self, name: str):
        if name in PRESETS:
            self._apply_preset(name)

    def _apply_preset(self, name: str):
        values = PRESETS[name]
        self._applying_preset = True
        self.settings.update(values)
        self.settings["preset"] = name
        self.preset_var.set(name)
        self.style_var.set(values["style"])
        self.color_var.set(values["color"])
        self.color_label.configure(text=values["color"], fg=values["color"])
        for key, scale in self.scales.items():
            if key in values:
                scale.set(values[key])
        self._changed()
        self._applying_preset = False

    def _animate_effects(self):
        self._pulse_phase = (self._pulse_phase + 0.16) % (math.pi * 2)
        pulse = 0.5 + 0.5 * math.sin(self._pulse_phase)
        self.settings["_pulse"] = pulse
        if self.settings.get("effect", True):
            self.overlay.redraw()
            self._refresh_preview()
        self.root.after(60, self._animate_effects)

    def _save_settings(self):
        try:
            saved = {key: value for key, value in self.settings.items() if not key.startswith("_")}
            CONFIG_PATH.write_text(json.dumps(saved, ensure_ascii=False, indent=2), encoding="utf-8")
        except OSError:
            pass

    def _build_ui(self):
        root = self.root
        root.geometry("620x760")
        root.minsize(520, 520)
        root.resizable(True, True)
        root.configure(bg="#090812")
        style = ttk.Style(root)
        style.theme_use("clam")
        style.configure("Panel.TFrame", background="#111022")
        style.configure("Title.TLabel", background="#111022", foreground="#ffe7a3",
                        font=("Microsoft YaHei UI", 21, "bold"))
        style.configure("Sub.TLabel", background="#111022", foreground="#8de8ff",
                        font=("Microsoft YaHei UI", 9))
        style.configure("Section.TLabel", background="#111022", foreground="#ff65d8",
                        font=("Microsoft YaHei UI", 9, "bold"))
        style.configure("Text.TLabel", background="#111022", foreground="#ffe7a3",
                        font=("Microsoft YaHei UI", 9))
        style.configure("Accent.TButton", background="#ff65d8", foreground="#180b20",
                        borderwidth=0, padding=(14, 8), font=("Segoe UI", 9, "bold"))
        style.map("Accent.TButton", background=[("active", "#ffe7a3")])
        style.configure("Dark.TButton", background="#24203a", foreground="#ffe7a3",
                        borderwidth=0, padding=(12, 8), font=("Segoe UI", 9))
        style.map("Dark.TButton", background=[("active", "#38305a")])
        style.configure("Dark.TCombobox", fieldbackground="#24203a", background="#24203a",
                        foreground="#e6edf5", selectbackground="#27d995", selectforeground="#08110f")
        style.map("Dark.TCombobox", fieldbackground=[("readonly", "#202b38"), ("!disabled", "#202b38")],
                  foreground=[("readonly", "#e6edf5"), ("!disabled", "#e6edf5")],
                  selectbackground=[("readonly", "#202b38")], selectforeground=[("readonly", "#e6edf5")])
        style.configure("Glow.TCheckbutton", background="#111022", foreground="#ffe7a3",
                        font=("Microsoft YaHei UI", 9, "bold"))
        style.map("Glow.TCheckbutton", background=[("active", "#111821")],
                  foreground=[("active", "#ff65d8")])
        shell = ttk.Frame(root, style="Panel.TFrame")
        shell.pack(fill="both", expand=True)
        scroll_canvas = tk.Canvas(shell, bg="#111022", highlightthickness=0, bd=0)
        scrollbar = ttk.Scrollbar(shell, orient="vertical", command=scroll_canvas.yview)
        scroll_canvas.configure(yscrollcommand=scrollbar.set)
        scroll_canvas.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")
        main = ttk.Frame(scroll_canvas, padding=22, style="Panel.TFrame")
        content_window = scroll_canvas.create_window((0, 0), window=main, anchor="nw")

        def update_scroll_region(_event=None):
            scroll_canvas.configure(scrollregion=scroll_canvas.bbox("all"))

        def stretch_content(event):
            scroll_canvas.itemconfigure(content_window, width=max(event.width, main.winfo_reqwidth()))

        main.bind("<Configure>", update_scroll_region)
        scroll_canvas.bind("<Configure>", stretch_content)

        def wheel_scroll(event):
            scroll_canvas.yview_scroll(-int(event.delta / 120), "units")

        scroll_canvas.bind_all("<MouseWheel>", wheel_scroll)
        main.columnconfigure(1, weight=1)
        ttk.Label(main, text="✦ NEON ARCADE LAB // CROSSHAIR ✦", style="Section.TLabel").grid(row=0, column=0, columnspan=3, sticky="w")
        ttk.Label(main, text="FPS 外置准星", style="Title.TLabel").grid(row=1, column=0, columnspan=3, sticky="w", pady=(2, 0))
        ttk.Label(main, text="漫画感瞄准实验室  ·  霓虹脉冲  ·  电竞显示层", style="Sub.TLabel").grid(row=2, column=0, columnspan=3, sticky="w", pady=(3, 18))

        preview = tk.Canvas(main, width=420, height=110, bg="#070611", highlightthickness=2,
                            highlightbackground="#ff65d8", bd=0)
        preview.grid(row=3, column=0, columnspan=3, sticky="ew", pady=(0, 16))
        preview.create_text(14, 14, text="LIVE PREVIEW // 60 FPS", anchor="nw", fill="#65ffe4", font=("Segoe UI", 8, "bold"))
        self.preview_canvas = preview
        preview.bind("<Configure>", lambda _event: self._refresh_preview())

        self.enabled_var = tk.BooleanVar(value=bool(self.settings.get("enabled", True)))
        self.visible_button = ttk.Button(main, text="●  准星已开启", style="Accent.TButton", command=self._toggle_button)
        self.visible_button.grid(row=4, column=0, sticky="w", pady=(0, 14))

        ttk.Label(main, text="PRESET // LOADOUT", style="Section.TLabel").grid(row=5, column=0, columnspan=3, sticky="w", pady=(0, 5))
        self.preset_var = tk.StringVar(value=self.settings.get("preset", "霓虹经典"))
        if self.preset_var.get() not in PRESETS:
            self.preset_var.set("霓虹经典")
        preset_box = self._dark_option_menu(main, self.preset_var, list(PRESETS) + ["自定义"], self._preset_changed)
        preset_box.grid(row=6, column=0, columnspan=3, sticky="ew", pady=(0, 14))

        ttk.Label(main, text="DISPLAY", style="Section.TLabel").grid(row=7, column=0, columnspan=3, sticky="w", pady=(0, 5))
        ttk.Label(main, text="显示器", style="Text.TLabel").grid(row=8, column=0, sticky="w", pady=4)
        monitor_index = max(0, min(int(self.settings.get("monitor", 0)), len(self.monitors) - 1))
        self.settings["monitor"] = monitor_index
        self.monitor_var = tk.StringVar(value=self.monitors[monitor_index][4])
        monitor_names = [m[4] for m in self.monitors]
        monitor_box = self._dark_option_menu(main, self.monitor_var, monitor_names, self._monitor_changed)
        monitor_box.grid(row=8, column=1, columnspan=2, sticky="ew", pady=4)

        ttk.Label(main, text="准星样式", style="Text.TLabel").grid(row=9, column=0, sticky="w", pady=4)
        self.style_var = tk.StringVar(value=self.settings.get("style", "十字"))
        style_box = self._dark_option_menu(main, self.style_var,
                                           STYLE_OPTIONS,
                                           lambda _value=None: self._changed())
        style_box.grid(row=9, column=1, columnspan=2, sticky="ew", pady=4)

        ttk.Label(main, text="颜色", style="Text.TLabel").grid(row=10, column=0, sticky="w", pady=4)
        color_frame = ttk.Frame(main, style="Panel.TFrame")
        color_frame.grid(row=10, column=1, columnspan=2, sticky="w", pady=4)
        self.color_var = tk.StringVar(value=self.settings.get("color", "#00ff66"))
        self.color_label = tk.Label(color_frame, text=self.color_var.get(),
                                    bg="#111022", fg=self.color_var.get(),
                                    font=("Microsoft YaHei UI", 9),
                                    borderwidth=0, highlightthickness=0)
        self.color_label.pack(side="left")
        ttk.Button(color_frame, text="选择颜色", style="Dark.TButton", command=self._choose_color).pack(side="left", padx=(8, 0))
        self.effect_var = tk.BooleanVar(value=bool(self.settings.get("effect", True)))
        effect_box = ttk.Checkbutton(main, text="启用动态光效  //  NEON PULSE", style="Glow.TCheckbutton",
                                     variable=self.effect_var, command=self._effect_changed)
        effect_box.grid(row=11, column=0, columnspan=3, sticky="w", pady=(4, 10))

        self.scales: dict[str, tk.Scale] = {}
        specs = [("length", "长度", 1, 80), ("thickness", "线宽", 1, 12),
                 ("gap", "间隙", 0, 40), ("outline", "描边", 0, 8),
                 ("dot", "中心点", 1, 20), ("opacity", "不透明度", 10, 100)]
        for row, (key, label, low, high) in enumerate(specs, start=6):
            actual_row = row + 6
            ttk.Label(main, text=label, style="Text.TLabel").grid(row=actual_row, column=0, sticky="w")
            scale = tk.Scale(main, from_=low, to=high, orient="horizontal", length=285,
                             showvalue=True, resolution=1, command=lambda _value, k=key: self._scale_changed(k),
                             bg="#111022", fg="#ffe7a3", troughcolor="#24203a", activebackground="#ff65d8",
                             highlightthickness=0, bd=0, font=("Microsoft YaHei UI", 8))
            scale.set(int(self.settings.get(key, low)))
            scale.grid(row=actual_row, column=1, columnspan=2, sticky="ew")
            self.scales[key] = scale

        help_text = "准星窗口不会激活，也不会拦截游戏输入。独占全屏模式可能不显示外置层。"
        ttk.Label(main, text=help_text, style="Sub.TLabel", justify="left").grid(row=19, column=0, columnspan=3, sticky="w", pady=(14, 12))
        buttons = ttk.Frame(main)
        buttons.configure(style="Panel.TFrame")
        buttons.grid(row=20, column=0, columnspan=3, sticky="w")
        ttk.Button(buttons, text="恢复默认", style="Dark.TButton", command=self._reset).pack(side="left")
        ttk.Button(buttons, text="隐藏到托盘", style="Dark.TButton", command=self.hide_to_tray).pack(side="left", padx=8)
        self._refresh_preview()

    @staticmethod
    def _dark_option_menu(parent, variable, values, command):
        widget = tk.OptionMenu(parent, variable, *values, command=command)
        widget.configure(bg="#24203a", fg="#ffe7a3", activebackground="#ff65d8",
                         activeforeground="#180b20", highlightthickness=0, bd=0,
                         relief="flat", anchor="w", font=("Microsoft YaHei UI", 9))
        widget["menu"].configure(bg="#24203a", fg="#ffe7a3", activebackground="#ff65d8",
                                  activeforeground="#180b20", borderwidth=0,
                                  font=("Microsoft YaHei UI", 9))
        return widget

    @staticmethod
    def _dim_hex(value: str, factor: float) -> str:
        try:
            value = value.lstrip("#")
            rgb = [int(value[index:index + 2], 16) for index in (0, 2, 4)]
        except (ValueError, IndexError):
            rgb = [57, 242, 165]
        return "#%02x%02x%02x" % tuple(max(1, min(255, round(channel * factor))) for channel in rgb)

    def _scale_changed(self, key: str):
        self.settings[key] = int(float(self.scales[key].get()))
        self._changed()

    def _changed(self):
        self.settings["style"] = self.style_var.get()
        self.settings["color"] = self.color_var.get()
        self.settings["effect"] = self.effect_var.get()
        if not self._applying_preset:
            self.settings["preset"] = "自定义"
            self.preset_var.set("自定义")
        self.overlay.redraw()
        self._refresh_preview()
        self._save_settings()

    def _effect_changed(self):
        self.settings["effect"] = self.effect_var.get()
        self._save_settings()
        self.overlay.redraw()
        self._refresh_preview()

    def _refresh_preview(self):
        if not hasattr(self, "preview_canvas"):
            return
        canvas = self.preview_canvas
        canvas.update_idletasks()
        canvas.delete("crosshair")
        cx = canvas.winfo_width() / 2
        cy = canvas.winfo_height() / 2
        color = self.settings.get("color", "#00ff66")
        thickness = max(1, int(self.settings.get("thickness", 2)))
        length = max(1, int(self.settings.get("length", 18)))
        gap = max(0, int(self.settings.get("gap", 7)))
        outline = max(0, int(self.settings.get("outline", 2)))
        style = self.settings.get("style", "十字")
        pulse = float(self.settings.get("_pulse", 1.0))
        effect = bool(self.settings.get("effect", True))

        def line(x1, y1, x2, y2):
            if effect:
                canvas.create_line(x1, y1, x2, y2, fill=self._dim_hex(color, 0.18 + pulse * 0.12),
                                   width=thickness + 5 + round(pulse * 2), tags="crosshair")
            if outline:
                canvas.create_line(x1, y1, x2, y2, fill="#000000",
                                   width=thickness + outline * 2, tags="crosshair")
            canvas.create_line(x1, y1, x2, y2, fill=color,
                               width=thickness, tags="crosshair")

        if style in ("十字", "十字 + 中心点"):
            line(cx - gap - length, cy, cx - gap, cy)
            line(cx + gap, cy, cx + gap + length, cy)
            line(cx, cy - gap - length, cx, cy - gap)
            line(cx, cy + gap, cx, cy + gap + length)
        if style in ("十字 + 中心点", "中心点", "点"):
            radius = max(1, int(self.settings.get("dot", 4))) / 2
            canvas.create_oval(cx - radius, cy - radius, cx + radius, cy + radius,
                               fill=color, outline=color, tags="crosshair")
        if style == "圆圈":
            radius = max(2, length + gap)
            canvas.create_oval(cx - radius, cy - radius, cx + radius, cy + radius,
                               outline=color, width=thickness, tags="crosshair")
        if style == "四角":
            offset = gap + length
            for sx, sy in ((-1, -1), (1, -1), (-1, 1), (1, 1)):
                x, y = cx + sx * offset, cy + sy * offset
                line(x, y, x - sx * length, y)
                line(x, y, x, y - sy * length)
        if style == "环形十字":
            radius = max(2, length + gap)
            canvas.create_oval(cx - radius, cy - radius, cx + radius, cy + radius,
                               outline=color, width=thickness, tags="crosshair")
            arm = max(4, length // 2)
            line(cx - radius - gap - arm, cy, cx - radius - gap, cy)
            line(cx + radius + gap, cy, cx + radius + gap + arm, cy)
            line(cx, cy - radius - gap - arm, cx, cy - radius - gap)
            line(cx, cy + radius + gap, cx, cy + radius + gap + arm)
        if style == "四点":
            distance = gap + length // 2
            radius = max(1, int(self.settings.get("dot", 4))) / 2
            for sx, sy in ((-1, -1), (1, -1), (-1, 1), (1, 1)):
                x, y = cx + sx * distance, cy + sy * distance
                canvas.create_oval(x - radius, y - radius, x + radius, y + radius,
                                   fill=color, outline=color, tags="crosshair")
        if style == "三角":
            top = (cx, cy - gap - length)
            left = (cx - length, cy + gap + length // 2)
            right = (cx + length, cy + gap + length // 2)
            line(*top, *left)
            line(*left, *right)
            line(*right, *top)
        if style == "花瓣":
            for sx, sy in ((-1, -1), (1, -1), (-1, 1), (1, 1)):
                line(cx + sx * gap, cy + sy * gap,
                     cx + sx * (gap + length), cy + sy * (gap + length))
        if style == "星芒":
            for sx, sy in ((-1, 0), (1, 0), (0, -1), (0, 1), (-1, -1), (1, -1), (-1, 1), (1, 1)):
                line(cx + sx * gap, cy + sy * gap,
                     cx + sx * (gap + length), cy + sy * (gap + length))

    def _choose_color(self):
        chosen = colorchooser.askcolor(color=self.color_var.get(), title="选择准星颜色")[1]
        if chosen:
            self.color_var.set(chosen)
            self.color_label.configure(text=chosen, fg=chosen)
            self._changed()

    def _monitor_changed(self, _event=None):
        self.settings["monitor"] = [m[4] for m in self.monitors].index(self.monitor_var.get())
        self.overlay.reposition()
        self._save_settings()

    def _toggle(self):
        self.settings["enabled"] = self.enabled_var.get()
        self._apply_visibility()
        self.visible_button.configure(
            text="●  准星已开启" if self.enabled_var.get() else "○  准星已隐藏",
            style="Accent.TButton" if self.enabled_var.get() else "Dark.TButton")
        self._save_settings()

    def _toggle_button(self):
        self.enabled_var.set(not self.enabled_var.get())
        self._toggle()

    def _apply_visibility(self):
        self.overlay.set_visible(bool(self.enabled_var.get()))

    def _reset(self):
        defaults = PRESETS["霓虹经典"].copy()
        defaults.update({"opacity": 100, "enabled": True, "effect": True})
        self.settings.update(defaults)
        self.enabled_var.set(True)
        self.effect_var.set(True)
        self.preset_var.set("霓虹经典")
        self.style_var.set(defaults["style"])
        self.color_var.set(defaults["color"])
        self.color_label.configure(text=defaults["color"], fg=defaults["color"])
        for key, scale in self.scales.items():
            scale.set(defaults[key])
        self._changed()
        self.settings["preset"] = "霓虹经典"
        self.preset_var.set("霓虹经典")
        self._save_settings()
        self._apply_visibility()
        self._toggle()

    def _keep_overlay_topmost(self):
        if self.enabled_var.get() and self.overlay.winfo_viewable():
            hwnd = self.overlay.winfo_id()
            USER32.SetWindowPos(hwnd, HWND_TOPMOST, 0, 0, 0, 0,
                                SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_SHOWWINDOW)
        self.root.after(1000, self._keep_overlay_topmost)

    def run(self):
        self.root.mainloop()


if __name__ == "__main__":
    try:
        App().run()
    except tk.TclError as exc:
        messagebox.showerror("FPS 外置准星", f"无法启动图形界面：{exc}")

