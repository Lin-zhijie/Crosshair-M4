"""A Windows-only, click-through FPS crosshair overlay.

The overlay only paints a small transparent window. It does not inspect,
inject into, or otherwise communicate with a game process. The crosshair
itself never animates: every moving light effect lives in the settings
window only.
"""

from __future__ import annotations

import base64
import collections
import ctypes
import json
import math
import os
import queue
import re
import struct
import subprocess
import sys
import threading
import time
import tkinter as tk
import uuid
import zlib
from ctypes import wintypes
from pathlib import Path
from tkinter import colorchooser, messagebox, simpledialog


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
USER32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
USER32.GetWindowRect.restype = wintypes.BOOL
USER32.SystemParametersInfoW.argtypes = [wintypes.UINT, wintypes.UINT, ctypes.c_void_p, wintypes.UINT]
USER32.SystemParametersInfoW.restype = wintypes.BOOL
USER32.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
USER32.SendMessageW.restype = ctypes.c_ssize_t
USER32.SetClassLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
USER32.SetClassLongPtrW.restype = ctypes.c_ssize_t

DWMAPI = ctypes.windll.dwmapi
DWMAPI.DwmGetWindowAttribute.argtypes = [wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]
DWMAPI.DwmGetWindowAttribute.restype = ctypes.c_long

WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)


class PROPERTYKEY(ctypes.Structure):
    _fields_ = [("fmtid", ctypes.c_ubyte * 16), ("pid", wintypes.DWORD)]


class _PROPVARIANT_VALUE(ctypes.Union):
    _fields_ = [("pwszVal", ctypes.c_void_p), ("pointerValue", ctypes.c_void_p)]


class PROPVARIANT(ctypes.Structure):
    _anonymous_ = ("value",)
    _fields_ = [
        ("vt", ctypes.c_ushort),
        ("wReserved1", ctypes.c_ushort),
        ("wReserved2", ctypes.c_ushort),
        ("wReserved3", ctypes.c_ushort),
        ("value", _PROPVARIANT_VALUE),
    ]


IPropertyStore_SetValue = ctypes.WINFUNCTYPE(
    ctypes.c_long, ctypes.c_void_p, ctypes.POINTER(PROPERTYKEY), ctypes.POINTER(PROPVARIANT))
IPropertyStore_Commit = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p)
IPropertyStore_Release = ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)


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


class POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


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
GDI32.Polyline.argtypes = [wintypes.HDC, ctypes.POINTER(POINT), ctypes.c_int]
GDI32.Polyline.restype = wintypes.BOOL
GDI32.Polygon.argtypes = [wintypes.HDC, ctypes.POINTER(POINT), ctypes.c_int]
GDI32.Polygon.restype = wintypes.BOOL
USER32.FillRect.argtypes = [wintypes.HDC, ctypes.POINTER(wintypes.RECT), wintypes.HBRUSH]
USER32.FillRect.restype = ctypes.c_int

SHELL32 = ctypes.windll.shell32
SHELL32.Shell_NotifyIconW.argtypes = [wintypes.DWORD, ctypes.POINTER(NOTIFYICONDATAW)]
SHELL32.Shell_NotifyIconW.restype = wintypes.BOOL
SHELL32.SHGetSpecialFolderPathW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int, wintypes.BOOL]
SHELL32.SHGetSpecialFolderPathW.restype = wintypes.BOOL
SHELL32.SetCurrentProcessExplicitAppUserModelID.argtypes = [wintypes.LPCWSTR]
SHELL32.SetCurrentProcessExplicitAppUserModelID.restype = ctypes.c_long
SHELL32.SHGetPropertyStoreForWindow.argtypes = [
    wintypes.HWND, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
SHELL32.SHGetPropertyStoreForWindow.restype = ctypes.c_long
USER32.CreatePopupMenu.argtypes = []
USER32.CreatePopupMenu.restype = wintypes.HMENU
USER32.AppendMenuW.argtypes = [wintypes.HMENU, wintypes.UINT, ctypes.c_size_t, wintypes.LPCWSTR]
USER32.AppendMenuW.restype = wintypes.BOOL
USER32.TrackPopupMenu.argtypes = [
    wintypes.HMENU, wintypes.UINT, ctypes.c_int, ctypes.c_int, ctypes.c_int,
    wintypes.HWND, ctypes.c_void_p]
USER32.TrackPopupMenu.restype = wintypes.BOOL
USER32.DestroyMenu.argtypes = [wintypes.HMENU]
USER32.DestroyMenu.restype = wintypes.BOOL
USER32.GetCursorPos.argtypes = [ctypes.POINTER(POINT)]
USER32.GetCursorPos.restype = wintypes.BOOL
USER32.SetForegroundWindow.argtypes = [wintypes.HWND]
USER32.SetForegroundWindow.restype = wintypes.BOOL
USER32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
USER32.PostMessageW.restype = wintypes.BOOL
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
WS_EX_TOPMOST = 0x00000008
LWA_COLORKEY = 0x00000001
WS_POPUP = 0x80000000
CS_HREDRAW = 0x0002
CS_VREDRAW = 0x0001
SW_HIDE = 0
SW_SHOW = 5
WM_PAINT = 0x000F
WM_ERASEBKGND = 0x0014
WM_NULL = 0x0000
WM_APP = 0x8000
WM_TRAY = WM_APP + 42
WM_LBUTTONDBLCLK = 0x0203
WM_RBUTTONUP = 0x0205
MF_STRING = 0x0000
MF_SEPARATOR = 0x0800
TPM_LEFTALIGN = 0x0000
TPM_RIGHTBUTTON = 0x0002
TPM_NONOTIFY = 0x0080
TPM_RETURNCMD = 0x0100
TRAY_CMD_SHOW = 1
TRAY_CMD_TOGGLE = 2
TRAY_CMD_EXIT = 3
NIM_ADD = 0x00000000
NIM_DELETE = 0x00000002
NIF_MESSAGE = 0x00000001
NIF_ICON = 0x00000002
NIF_TIP = 0x00000004
IMAGE_ICON = 1
LR_LOADFROMFILE = 0x00000010
LR_DEFAULTSIZE = 0x00000040
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOZORDER = 0x0004
SWP_NOACTIVATE = 0x0010
SWP_SHOWWINDOW = 0x0040
HWND_TOPMOST = -1
HWND_NOTOPMOST = -2
WM_SETICON = 0x0080
ICON_SMALL = 0
ICON_BIG = 1
GCLP_HICON = -14
GCLP_HICONSM = -34
WM_NCHITTEST = 0x0084
WM_MOUSEACTIVATE = 0x0021
HTTRANSPARENT = -1
MA_NOACTIVATE = 3
PS_SOLID = 0
PS_NULL = 5
CSIDL_PROGRAMS = 0x0002
CSIDL_DESKTOP = 0x0010

KEY_RGB = (1, 1, 1)
KEY_HEX = "#010101"
OVERLAY_SIZE = 400
APP_DIR = (Path(sys.executable).resolve().parent if getattr(sys, "frozen", False)
           else Path(__file__).resolve().parent)
RESOURCE_DIR = Path(getattr(sys, "_MEIPASS", APP_DIR))
CONFIG_PATH = APP_DIR / "crosshair_settings.json"

_TRACE_PATH = os.environ.get("CROSSHAIR_EXIT_TRACE")
_TRACE_T0 = time.perf_counter()


def _trace(message: str) -> None:
    if _TRACE_PATH:
        with open(_TRACE_PATH, "a", encoding="utf-8") as handle:
            handle.write(f"{time.perf_counter() - _TRACE_T0:10.6f}  {message}\n")

# The frozen build owns its taskbar window directly. The same explicit ID is
# written to the process, top-level window and Start menu shortcut so Windows
# groups all three as Crosshair-M4.
APP_USER_MODEL_ID = "LinZhijie.Crosshair-M4"

SHORTCUT_TOOL = RESOURCE_DIR / "tools" / "shortcut_tool.exe"

try:
    SHELL32.SetCurrentProcessExplicitAppUserModelID(APP_USER_MODEL_ID)
except (AttributeError, OSError):
    pass

# Default settings window: the visible frame (title bar and border included) is
# exactly 16:9 and is centred in the desktop work area.
SPI_GETWORKAREA = 0x0030
DWMWA_EXTENDED_FRAME_BOUNDS = 9
WINDOW_ASPECT = (16, 9)
WINDOW_MAX_WIDTH = 1600
WINDOW_MIN_WIDTH = 960
WINDOW_MARGIN = 24
ANIMATION_INTERVAL_MS = 100
CHANGE_COMMIT_DELAY_MS = 140
STARTUP_MAINTENANCE_DELAY_MS = 1800
# Tray commands are queued by the tray window procedure and drained by a Tk
# timer, so the callback itself never touches Tcl (see _queue_tray_command).
TRAY_POLL_INTERVAL_MS = 30

# ------------------------------------------------------------------ palette
CREAM = "#FFF4DC"
CREAM_DEEP = "#FFE7BC"
INK = "#17102B"
HEADER_BG = "#140B2E"
STAGE_DARK = "#0C0719"
STAGE_SCENE = "#0E0920"
PINK = "#FF2E93"
CYAN = "#19E3FF"
YELLOW = "#FFD93B"
PURPLE = "#8B5CFF"
MINT = "#1FE6A0"
ORANGE = "#FF7A2F"
WHITE = "#FFFFFF"
FONT_CJK = "Microsoft YaHei UI"
FONT_DISPLAY = "Impact"

# ------------------------------------------------------------------ shapes
STYLE_OPTIONS = [
    "十字", "十字 + 中心点", "中心点", "点", "圆圈", "环点", "四角", "环形十字",
    "四点", "三角", "花瓣", "星芒", "T 型", "X 型", "菱形", "箭头", "括号",
    "双环", "六边形", "闪电", "猫耳", "心形", "刀锋", "像素", "瞄准镜", "爆裂", "方框",
]

DEFAULT_SHAPE = {
    "style": "十字", "color": "#39f2a5", "length": 18, "thickness": 2,
    "gap": 7, "outline": 2, "dot": 4, "glow": 0, "opacity": 100,
}

SHAPE_LIMITS = {
    "length": (1, 80), "thickness": (1, 12), "gap": (0, 40),
    "outline": (0, 8), "dot": (1, 20), "glow": (0, 6), "opacity": (10, 100),
}

PRESETS = {
    "霓虹经典": {"category": "经典", "style": "十字", "color": "#39f2a5", "length": 18, "thickness": 2, "gap": 7, "outline": 2, "dot": 4, "glow": 0, "opacity": 100},
    "极简白点": {"category": "经典", "style": "点", "color": "#ffffff", "length": 10, "thickness": 2, "gap": 2, "outline": 1, "dot": 4, "glow": 0, "opacity": 100},
    "黄金十字": {"category": "经典", "style": "十字", "color": "#ffd23f", "length": 16, "thickness": 3, "gap": 6, "outline": 2, "dot": 4, "glow": 0, "opacity": 100},
    "激光红线": {"category": "经典", "style": "十字", "color": "#ff2e4d", "length": 22, "thickness": 1, "gap": 4, "outline": 1, "dot": 3, "glow": 0, "opacity": 100},
    "战术瞄准镜": {"category": "经典", "style": "瞄准镜", "color": "#e8f7ff", "length": 26, "thickness": 1, "gap": 8, "outline": 1, "dot": 3, "glow": 0, "opacity": 100},
    "深海蓝环": {"category": "经典", "style": "圆圈", "color": "#3fa9ff", "length": 14, "thickness": 2, "gap": 8, "outline": 2, "dot": 4, "glow": 0, "opacity": 100},
    "环点追踪": {"category": "经典", "style": "环点", "color": "#55e7ff", "length": 14, "thickness": 2, "gap": 9, "outline": 2, "dot": 5, "glow": 1, "opacity": 100},
    "赛博断线": {"category": "赛博", "style": "四角", "color": "#55e7ff", "length": 18, "thickness": 3, "gap": 9, "outline": 2, "dot": 3, "glow": 0, "opacity": 100},
    "紫电环刃": {"category": "赛博", "style": "环形十字", "color": "#d66bff", "length": 15, "thickness": 2, "gap": 6, "outline": 2, "dot": 3, "glow": 2, "opacity": 100},
    "霓虹箭头": {"category": "赛博", "style": "箭头", "color": "#ff2e93", "length": 14, "thickness": 3, "gap": 6, "outline": 2, "dot": 4, "glow": 2, "opacity": 100},
    "双重幻影": {"category": "赛博", "style": "双环", "color": "#19e3ff", "length": 16, "thickness": 2, "gap": 10, "outline": 1, "dot": 4, "glow": 2, "opacity": 100},
    "毒液绿X": {"category": "赛博", "style": "X 型", "color": "#b8ff6a", "length": 16, "thickness": 3, "gap": 6, "outline": 2, "dot": 4, "glow": 0, "opacity": 100},
    "暗夜紫菱": {"category": "赛博", "style": "菱形", "color": "#8b5cff", "length": 14, "thickness": 2, "gap": 8, "outline": 2, "dot": 3, "glow": 2, "opacity": 100},
    "蜂巢协议": {"category": "赛博", "style": "六边形", "color": "#ffd93b", "length": 16, "thickness": 2, "gap": 10, "outline": 1, "dot": 4, "glow": 1, "opacity": 100},
    "方框警戒": {"category": "赛博", "style": "方框", "color": "#ff6b35", "length": 16, "thickness": 2, "gap": 10, "outline": 2, "dot": 4, "glow": 0, "opacity": 100},
    "猫耳少女": {"category": "动漫", "style": "猫耳", "color": "#ff7ad9", "length": 16, "thickness": 2, "gap": 8, "outline": 2, "dot": 4, "glow": 0, "opacity": 100},
    "奶油甜心": {"category": "动漫", "style": "心形", "color": "#ff4d6d", "length": 12, "thickness": 2, "gap": 10, "outline": 2, "dot": 5, "glow": 0, "opacity": 100},
    "樱花十字": {"category": "动漫", "style": "十字 + 中心点", "color": "#ff9ecf", "length": 14, "thickness": 2, "gap": 5, "outline": 2, "dot": 6, "glow": 0, "opacity": 100},
    "漫画爆线": {"category": "动漫", "style": "爆裂", "color": "#fff07a", "length": 18, "thickness": 3, "gap": 8, "outline": 2, "dot": 5, "glow": 1, "opacity": 100},
    "像素方块": {"category": "动漫", "style": "像素", "color": "#7dffb0", "length": 10, "thickness": 2, "gap": 6, "outline": 2, "dot": 6, "glow": 0, "opacity": 100},
    "星芒爆裂": {"category": "动漫", "style": "星芒", "color": "#f8f8ff", "length": 15, "thickness": 2, "gap": 4, "outline": 2, "dot": 4, "glow": 2, "opacity": 100},
    "像素花瓣": {"category": "动漫", "style": "花瓣", "color": "#ff8a58", "length": 16, "thickness": 2, "gap": 5, "outline": 2, "dot": 3, "glow": 0, "opacity": 100},
    "闪电脉冲": {"category": "奇特", "style": "闪电", "color": "#ffe600", "length": 18, "thickness": 3, "gap": 8, "outline": 2, "dot": 4, "glow": 2, "opacity": 100},
    "夜之刀锋": {"category": "奇特", "style": "刀锋", "color": "#ff3355", "length": 16, "thickness": 2, "gap": 6, "outline": 2, "dot": 4, "glow": 0, "opacity": 100},
    "锁定四点": {"category": "奇特", "style": "四点", "color": "#ffe28a", "length": 17, "thickness": 2, "gap": 7, "outline": 1, "dot": 6, "glow": 0, "opacity": 100},
    "三角猎手": {"category": "奇特", "style": "三角", "color": "#ff5fcf", "length": 22, "thickness": 3, "gap": 5, "outline": 2, "dot": 3, "glow": 0, "opacity": 100},
    "括号锁定": {"category": "奇特", "style": "括号", "color": "#39f2a5", "length": 14, "thickness": 2, "gap": 10, "outline": 2, "dot": 4, "glow": 0, "opacity": 100},
    "幽灵微点": {"category": "奇特", "style": "点", "color": "#b8ff6a", "length": 10, "thickness": 2, "gap": 2, "outline": 1, "dot": 7, "glow": 0, "opacity": 100},
    "T 型猎鹰": {"category": "奇特", "style": "T 型", "color": "#19e3ff", "length": 16, "thickness": 2, "gap": 6, "outline": 2, "dot": 4, "glow": 0, "opacity": 100},
}

FILTERS = ["全部", "经典", "赛博", "动漫", "奇特"]
PREVIEW_MODES = [("scene", "场景"), ("dark", "深色"), ("cream", "奶油")]
SWATCHES = [PINK, CYAN, YELLOW, MINT, PURPLE, ORANGE, "#ffffff", "#ff2e4d"]


# ------------------------------------------------------------------ helpers
def _clamp_int(value, low, high, default):
    try:
        number = int(round(float(value)))
    except (TypeError, ValueError):
        return default
    return max(low, min(high, number))


def _clean_color(value, default):
    if isinstance(value, str):
        text = value.strip()
        if len(text) == 7 and text[0] == "#":
            try:
                int(text[1:], 16)
            except ValueError:
                return default
            return text.lower()
    return default


def clean_shape(values, fallback=None):
    """Return a validated shape dictionary built from untrusted values."""
    base = dict(DEFAULT_SHAPE)
    if isinstance(fallback, dict):
        base.update({key: fallback[key] for key in DEFAULT_SHAPE if key in fallback})
    source = values if isinstance(values, dict) else {}
    style = source.get("style")
    shape = {
        "style": style if style in STYLE_OPTIONS else base["style"],
        "color": _clean_color(source.get("color"), base["color"]),
    }
    for key, (low, high) in SHAPE_LIMITS.items():
        shape[key] = _clamp_int(source.get(key, base[key]), low, high, base[key])
    return shape


def _hex_to_rgb(value):
    text = str(value).lstrip("#")
    try:
        return tuple(int(text[index:index + 2], 16) for index in (0, 2, 4))
    except (ValueError, IndexError):
        return (57, 242, 165)


def _rgb_to_hex(rgb):
    return "#%02x%02x%02x" % tuple(max(0, min(255, int(round(channel)))) for channel in rgb)


def _rgb_to_colorref(rgb):
    red, green, blue = (max(0, min(255, int(round(channel)))) for channel in rgb)
    return red | (green << 8) | (blue << 16)


def _mix(rgb, key, amount):
    """Blend rgb toward key. Key-coloured pixels stay visible on the overlay."""
    amount = max(0.0, min(1.0, float(amount)))
    mixed = tuple(int(round(channel + (target - channel) * amount))
                  for channel, target in zip(rgb, key))
    if tuple(key) == KEY_RGB:
        mixed = tuple(max(2, channel) for channel in mixed)
    return mixed


def _set_window_app_properties(hwnd: int, launcher: Path, icon: Path) -> bool:
    """Write the shell identity and relaunch metadata onto a top-level window."""
    if not hwnd:
        return False
    store = ctypes.c_void_p()
    iid_buffer = ctypes.create_string_buffer(
        uuid.UUID("886d8eeb-8cf2-4446-8d02-cdba1dbdcf99").bytes_le, 16)
    if SHELL32.SHGetPropertyStoreForWindow(
            wintypes.HWND(hwnd), ctypes.cast(iid_buffer, ctypes.c_void_p),
            ctypes.byref(store)) != 0 or not store:
        return False

    vtable = ctypes.cast(store, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    set_value = IPropertyStore_SetValue(vtable[6])
    commit = IPropertyStore_Commit(vtable[7])
    release = IPropertyStore_Release(vtable[2])
    fmtid = uuid.UUID("9f4c2855-9f79-4b39-a8d0-e1d42de1d5f3").bytes_le
    values = (
        (2, subprocess.list2cmdline([str(launcher)])),
        (3, f"{icon},0"),
        (4, "Crosshair-M4"),
        (5, APP_USER_MODEL_ID),
    )
    buffers = []
    try:
        for pid, text in values:
            key = PROPERTYKEY()
            ctypes.memmove(key.fmtid, fmtid, len(fmtid))
            key.pid = pid
            buffer = ctypes.create_unicode_buffer(text)
            buffers.append(buffer)
            value = PROPVARIANT()
            value.vt = 31
            value.pwszVal = ctypes.cast(buffer, ctypes.c_void_p)
            if set_value(store, ctypes.byref(key), ctypes.byref(value)) != 0:
                return False
        return commit(store) == 0
    finally:
        release(store)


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


def _special_folder(csidl: int) -> Path | None:
    """Return a shell special folder such as the desktop or the Start menu programs."""
    buffer = ctypes.create_unicode_buffer(260)
    try:
        if SHELL32.SHGetSpecialFolderPathW(None, buffer, csidl, False):
            return Path(buffer.value)
    except (AttributeError, OSError):
        pass
    return None


def _work_area() -> tuple[int, int, int, int]:
    """Return the primary monitor work area as (left, top, right, bottom).

    The work area is the desktop without the taskbar, so a window centred in
    it is centred in what the user can actually see.
    """
    rect = wintypes.RECT()
    if USER32.SystemParametersInfoW(SPI_GETWORKAREA, 0, ctypes.byref(rect), 0):
        return rect.left, rect.top, rect.right, rect.bottom
    return 0, 0, USER32.GetSystemMetrics(0), USER32.GetSystemMetrics(1)


def _frame_hwnd(root: tk.Misc) -> int:
    """Return the HWND of the window manager frame that owns a Tk toplevel."""
    try:
        raw = root.wm_frame()
        if raw:
            return int(raw, 16)
    except (tk.TclError, ValueError):
        pass
    return int(root.winfo_id())


def _visible_bounds(hwnd: int) -> tuple[int, int, int, int] | None:
    """Return the rectangle a window actually occupies on screen.

    GetWindowRect includes the invisible resize border Windows 10/11 draws
    around every window, so the DWM extended frame bounds are preferred.
    """
    rect = wintypes.RECT()
    try:
        if DWMAPI.DwmGetWindowAttribute(wintypes.HWND(hwnd), DWMWA_EXTENDED_FRAME_BOUNDS,
                                        ctypes.byref(rect), ctypes.sizeof(rect)) == 0:
            return rect.left, rect.top, rect.right, rect.bottom
    except (AttributeError, OSError):
        pass
    if USER32.GetWindowRect(wintypes.HWND(hwnd), ctypes.byref(rect)):
        return rect.left, rect.top, rect.right, rect.bottom
    return None


_GEOMETRY_RE = re.compile(r"^(\d+)x(\d+)([+-]\d+)([+-]\d+)$")


def _parse_geometry(text: str) -> tuple[int, int, int, int] | None:
    """Split a Tk geometry string such as '1600x900+160+66' into (w, h, x, y)."""
    match = _GEOMETRY_RE.match(text.strip())
    if match is None:
        return None
    return tuple(int(group) for group in match.groups())  # type: ignore[return-value]


def _apply_window_icons(root: tk.Misc, icon_path: Path) -> None:
    """Give the settings window crisp small and big icons on its real top-level window.

    Tk only hands Windows one icon size, so the taskbar button and the Alt+Tab
    entry can end up with a scaled 32 px bitmap. Loading 16 px and 48 px from the
    multi-size .ico keeps the taskbar, title bar and Alt+Tab sharp.
    """
    try:
        hwnd = _frame_hwnd(root)
    except tk.TclError:
        return
    for size, kind, class_index in ((16, ICON_SMALL, GCLP_HICONSM), (48, ICON_BIG, GCLP_HICON)):
        icon = USER32.LoadImageW(None, str(icon_path), IMAGE_ICON, size, size, LR_LOADFROMFILE)
        if not icon:
            continue
        USER32.SendMessageW(hwnd, WM_SETICON, kind, icon)
        USER32.SetClassLongPtrW(hwnd, class_index, icon)


def _run_shortcut_tool(*args: str) -> str | None:
    """Run tools/shortcut_tool.exe and return its stdout, or None when it fails."""
    if not SHORTCUT_TOOL.exists():
        return None
    try:
        result = subprocess.run([str(SHORTCUT_TOOL), *args], capture_output=True, text=True,
                                timeout=15, creationflags=0x08000000)
    except (OSError, subprocess.SubprocessError):
        return None
    return result.stdout if result.returncode == 0 else None


def _own_shortcut_links() -> list[Path]:
    desktop = _special_folder(CSIDL_DESKTOP)
    if desktop is None:
        desktop = Path(os.environ.get("USERPROFILE", "")) / "Desktop"
    programs = _special_folder(CSIDL_PROGRAMS)
    if programs is None:
        programs = (Path(os.environ.get("APPDATA", "")) / "Microsoft" / "Windows"
                    / "Start Menu" / "Programs")
    return [programs / "Crosshair-M4.lnk", desktop / "Crosshair-M4.lnk"]


def _shortcut_info(link: Path) -> dict | None:
    output = _run_shortcut_tool("info", str(link))
    if output is None:
        return None
    lines = output.splitlines()
    while len(lines) < 5:
        lines.append("")
    return {"target": lines[0], "arguments": lines[1], "workdir": lines[2],
            "icon": lines[3], "app_id": lines[4]}


# ------------------------------------------------------------------ geometry
def build_shape(style: str, length: int, gap: int, dot: int, thickness: int) -> list[tuple]:
    """Return drawing primitives centred on (0, 0) for one crosshair style."""
    L = max(1, int(length))
    G = max(0, int(gap))
    T = max(1, int(thickness))
    R = max(0.5, float(dot) / 2.0)
    prims: list[tuple] = []

    def line(x1, y1, x2, y2):
        prims.append(("line", float(x1), float(y1), float(x2), float(y2)))

    def poly(points, closed=False):
        prims.append(("polyline", [(float(x), float(y)) for x, y in points], bool(closed)))

    def circle(radius):
        prims.append(("circle", 0.0, 0.0, float(radius)))

    def dot_at(x, y, radius=None, plain=False):
        prims.append(("plain_dot" if plain else "dot", float(x), float(y),
                      float(R if radius is None else radius)))

    def fill(points, plain=False):
        prims.append(("plain_fill" if plain else "polyfill",
                      [(float(x), float(y)) for x, y in points]))

    def arc(radius, start, extent):
        steps = max(8, int(abs(extent) / 8))
        points = []
        for index in range(steps + 1):
            angle = math.radians(start + extent * index / steps)
            points.append((radius * math.cos(angle), radius * math.sin(angle)))
        poly(points)

    reach = G + L

    if style in ("十字", "十字 + 中心点"):
        line(-reach, 0, -G, 0)
        line(G, 0, reach, 0)
        line(0, -reach, 0, -G)
        line(0, G, 0, reach)
    if style in ("十字 + 中心点", "中心点"):
        dot_at(0, 0)
    if style == "点":
        dot_at(0, 0, plain=True)
    if style == "圆圈":
        circle(max(2, reach))
    if style == "环点":
        circle(max(2, reach))
        dot_at(0, 0)
    if style == "四角":
        for sx, sy in ((-1, -1), (1, -1), (-1, 1), (1, 1)):
            x, y = sx * reach, sy * reach
            line(x, y, x - sx * L, y)
            line(x, y, x, y - sy * L)
    if style == "环形十字":
        radius = max(2, reach)
        circle(radius)
        arm = max(4, L // 2)
        line(-radius - G - arm, 0, -radius - G, 0)
        line(radius + G, 0, radius + G + arm, 0)
        line(0, -radius - G - arm, 0, -radius - G)
        line(0, radius + G, 0, radius + G + arm)
    if style == "四点":
        distance = G + L // 2
        for sx, sy in ((-1, -1), (1, -1), (-1, 1), (1, 1)):
            dot_at(sx * distance, sy * distance)
    if style == "三角":
        poly([(0, -reach), (-L, G + L // 2), (L, G + L // 2)], closed=True)
    if style == "花瓣":
        for sx, sy in ((-1, -1), (1, -1), (-1, 1), (1, 1)):
            line(sx * G, sy * G, sx * reach, sy * reach)
        circle(max(2, G))
    if style == "X 型":
        for sx, sy in ((-1, -1), (1, -1), (-1, 1), (1, 1)):
            line(sx * G, sy * G, sx * reach, sy * reach)
        dot_at(0, 0)
    if style == "星芒":
        for sx, sy in ((-1, 0), (1, 0), (0, -1), (0, 1), (-1, -1), (1, -1), (-1, 1), (1, 1)):
            line(sx * G, sy * G, sx * reach, sy * reach)
    if style == "T 型":
        line(-L, -G, L, -G)
        line(0, G, 0, reach)
    if style == "菱形":
        radius = max(2, reach)
        poly([(0, -radius), (radius, 0), (0, radius), (-radius, 0)], closed=True)
    if style == "箭头":
        poly([(-L, -G), (0, -reach), (L, -G)])
        line(0, G, 0, reach)
    if style == "括号":
        radius = max(2, reach)
        arc(radius, 120, 120)
        arc(radius, -60, 120)
    if style == "双环":
        circle(max(2, reach))
        circle(max(2, G + L // 2))
    if style == "六边形":
        radius = max(2, reach)
        poly([(radius * math.cos(math.radians(30 + 60 * index)),
               radius * math.sin(math.radians(30 + 60 * index))) for index in range(6)], closed=True)
    if style == "闪电":
        poly([(0.30 * L, -reach), (-0.22 * L, -0.12 * reach),
              (0.22 * L, -0.12 * reach), (-0.30 * L, reach)])
    if style == "猫耳":
        base = max(3.0, float(reach))
        ear_floor = -max(1.0, G * 0.2)
        for sx in (-1, 1):
            fill([(sx * base, ear_floor), (sx * base * 0.55, -base), (sx * base * 0.16, ear_floor)])
        dot_at(0, 0)
        whisker = max(4.0, float(L))
        for sx in (-1, 1):
            line(sx * (G + 2), 2, sx * (G + 2 + whisker), 2 + whisker * 0.35)
            line(sx * (G + 2), 2, sx * (G + 2 + whisker), 2 - whisker * 0.30)
    if style == "心形":
        radius = max(3.0, float(reach))
        points = []
        for index in range(48):
            angle = math.pi * 2 * index / 48
            x = 16 * math.sin(angle) ** 3
            y = 13 * math.cos(angle) - 5 * math.cos(2 * angle) - 2 * math.cos(3 * angle) - math.cos(4 * angle)
            points.append((x * radius / 17.0, -(y + 2.5) * radius / 17.0))
        poly(points, closed=True)
    if style == "刀锋":
        base = float(G)
        tip = float(reach)
        half = max(2.0, L * 0.26)
        for dx, dy in ((0, -1), (1, 0), (0, 1), (-1, 0)):
            px, py = -dy, dx
            fill([(dx * base + px * half, dy * base + py * half),
                  (dx * tip, dy * tip),
                  (dx * base - px * half, dy * base - py * half)])
    if style == "像素":
        block = max(3.0, T * 2.0)
        half = block / 2.0
        count = max(1, int((L + G) // block))
        fill([(-half, -half), (half, -half), (half, half), (-half, half)])
        for dx, dy in ((0, -1), (1, 0), (0, 1), (-1, 0)):
            for index in range(count):
                start = G + index * block
                end = start + block - 1
                if dx:
                    fill([(dx * start, -half), (dx * end, -half), (dx * end, half), (dx * start, half)])
                else:
                    fill([(-half, dy * start), (half, dy * start), (half, dy * end), (-half, dy * end)])
    if style == "瞄准镜":
        radius = float(reach)
        line(-radius, 0, radius, 0)
        line(0, -radius, 0, radius)
        post = max(4.0, L * 0.45)
        half = max(1.5, T * 1.5)
        for dx, dy in ((0, -1), (1, 0), (0, 1), (-1, 0)):
            inner, outer = radius - post, radius
            if dx:
                fill([(dx * inner, -half), (dx * outer, -half), (dx * outer, half), (dx * inner, half)])
            else:
                fill([(-half, dy * inner), (half, dy * inner), (half, dy * outer), (-half, dy * outer)])
        step = max(3.0, L / 4.0)
        for index in range(1, 4):
            offset = index * step
            if offset < radius - post:
                line(offset, -half, offset, half)
                line(-offset, -half, -offset, half)
        dot_at(0, 0, plain=True)
    if style == "爆裂":
        inner = float(G)
        long_reach = float(reach)
        short_reach = float(G + max(2, L // 2))
        for index in range(12):
            angle = math.radians(index * 30 - 90)
            outer = long_reach if index % 2 == 0 else short_reach
            line(inner * math.cos(angle), inner * math.sin(angle),
                 outer * math.cos(angle), outer * math.sin(angle))
    if style == "方框":
        radius = max(2, reach)
        poly([(-radius, -radius), (radius, -radius), (radius, radius), (-radius, radius)], closed=True)

    return prims


# ------------------------------------------------------------------ renderers
def _emit(backend, prims, rgb, stroke_width, fill_expand, ox, oy, scale, skip_plain):
    for prim in prims:
        kind = prim[0]
        if skip_plain and kind in ("plain_dot", "plain_fill"):
            continue
        if kind == "line":
            _, x1, y1, x2, y2 = prim
            backend.stroke([(ox + x1 * scale, oy + y1 * scale),
                            (ox + x2 * scale, oy + y2 * scale)], False, rgb, stroke_width)
        elif kind == "polyline":
            points, closed = prim[1], prim[2]
            backend.stroke([(ox + x * scale, oy + y * scale) for x, y in points], closed, rgb, stroke_width)
        elif kind == "circle":
            _, cx, cy, radius = prim
            backend.circle(ox + cx * scale, oy + cy * scale, radius * scale, rgb, stroke_width)
        elif kind in ("dot", "plain_dot"):
            _, cx, cy, radius = prim
            backend.fill_circle(ox + cx * scale, oy + cy * scale,
                                radius * scale + fill_expand, rgb)
        else:
            backend.fill_poly([(ox + x * scale, oy + y * scale) for x, y in prim[1]], rgb, fill_expand * 2.0)


def render_shape(backend, prims, color_rgb, thickness, outline, glow, opacity, ox, oy, scale=1.0):
    """Draw one static crosshair: glow halo, ink outline, then the colour pass."""
    key = backend.key
    base = _mix(color_rgb, key, 1.0 - max(0.1, min(1.0, opacity / 100.0)))
    stroke = max(1.0, thickness * scale)
    border = max(0.0, outline * scale)
    steps = max(0, int(glow))
    for step in range(steps, 0, -1):
        extra = step * 2.0 * scale
        shade = _mix(base, key, 0.5 + 0.4 * step / (steps + 1))
        _emit(backend, prims, shade, stroke + extra, extra / 2.0, ox, oy, scale, False)
    if border > 0:
        _emit(backend, prims, (0, 0, 0), stroke + border * 2.0, border, ox, oy, scale, True)
    _emit(backend, prims, base, stroke, 0.0, ox, oy, scale, False)


class _GdiBackend:
    """Draws shape primitives with GDI pens and brushes."""

    key = KEY_RGB

    def __init__(self, hdc):
        self.hdc = hdc

    def stroke(self, points, closed, rgb, width):
        pts = list(points)
        if closed and len(pts) > 2:
            pts.append(pts[0])
        if len(pts) < 2:
            return
        width = max(1.0, float(width))
        pen = GDI32.CreatePen(PS_SOLID, max(1, int(round(width))), _rgb_to_colorref(rgb))
        old_pen = GDI32.SelectObject(self.hdc, pen)
        array = (POINT * len(pts))(*[(int(round(x)), int(round(y))) for x, y in pts])
        GDI32.Polyline(self.hdc, array, len(pts))
        GDI32.SelectObject(self.hdc, old_pen)
        GDI32.DeleteObject(pen)
        if width >= 3:
            radius = width / 2.0
            for x, y in pts:
                self.fill_circle(x, y, radius, rgb)

    def circle(self, cx, cy, radius, rgb, width):
        pen = GDI32.CreatePen(PS_SOLID, max(1, int(round(width))), _rgb_to_colorref(rgb))
        old_pen = GDI32.SelectObject(self.hdc, pen)
        left, top = int(round(cx - radius)), int(round(cy - radius))
        right, bottom = max(left + 1, int(round(cx + radius))), max(top + 1, int(round(cy + radius)))
        GDI32.Ellipse(self.hdc, left, top, right, bottom)
        GDI32.SelectObject(self.hdc, old_pen)
        GDI32.DeleteObject(pen)

    def fill_circle(self, cx, cy, radius, rgb):
        brush = GDI32.CreateSolidBrush(_rgb_to_colorref(rgb))
        old_brush = GDI32.SelectObject(self.hdc, brush)
        pen = GDI32.CreatePen(PS_NULL, 0, 0)
        old_pen = GDI32.SelectObject(self.hdc, pen)
        left, top = int(round(cx - radius)), int(round(cy - radius))
        right, bottom = max(left + 1, int(round(cx + radius))), max(top + 1, int(round(cy + radius)))
        GDI32.Ellipse(self.hdc, left, top, right, bottom)
        GDI32.SelectObject(self.hdc, old_pen)
        GDI32.SelectObject(self.hdc, old_brush)
        GDI32.DeleteObject(pen)
        GDI32.DeleteObject(brush)

    def fill_poly(self, points, rgb, stroke_width=0.0):
        if len(points) < 3:
            return
        brush = GDI32.CreateSolidBrush(_rgb_to_colorref(rgb))
        old_brush = GDI32.SelectObject(self.hdc, brush)
        if stroke_width >= 1:
            pen = GDI32.CreatePen(PS_SOLID, int(round(stroke_width)), _rgb_to_colorref(rgb))
        else:
            pen = GDI32.CreatePen(PS_NULL, 0, 0)
        old_pen = GDI32.SelectObject(self.hdc, pen)
        array = (POINT * len(points))(*[(int(round(x)), int(round(y))) for x, y in points])
        GDI32.Polygon(self.hdc, array, len(points))
        GDI32.SelectObject(self.hdc, old_pen)
        GDI32.SelectObject(self.hdc, old_brush)
        GDI32.DeleteObject(pen)
        GDI32.DeleteObject(brush)


class _CanvasBackend:
    """Draws the same primitives on a Tk canvas so previews match the overlay."""

    def __init__(self, canvas, background_rgb, tag):
        self.canvas = canvas
        self.key = tuple(background_rgb)
        self.tag = tag

    def stroke(self, points, closed, rgb, width):
        pts = list(points)
        if closed and len(pts) > 2:
            pts.append(pts[0])
        if len(pts) < 2:
            return
        flat = [value for point in pts for value in point]
        self.canvas.create_line(*flat, fill=_rgb_to_hex(rgb), width=max(1.0, float(width)),
                                capstyle="round", joinstyle="round", tags=self.tag)

    def circle(self, cx, cy, radius, rgb, width):
        grow = max(1.0, float(width)) / 2.0
        self.canvas.create_oval(cx - radius - grow, cy - radius - grow,
                                cx + radius + grow, cy + radius + grow,
                                outline=_rgb_to_hex(rgb), width=max(1.0, float(width)),
                                tags=self.tag)

    def fill_circle(self, cx, cy, radius, rgb):
        self.canvas.create_oval(cx - radius, cy - radius, cx + radius, cy + radius,
                                fill=_rgb_to_hex(rgb), outline="", width=0, tags=self.tag)

    def fill_poly(self, points, rgb, stroke_width=0.0):
        if len(points) < 3:
            return
        flat = [value for point in points for value in point]
        if stroke_width >= 1:
            self.canvas.create_polygon(*flat, fill=_rgb_to_hex(rgb), outline=_rgb_to_hex(rgb),
                                       width=float(stroke_width), tags=self.tag)
        else:
            self.canvas.create_polygon(*flat, fill=_rgb_to_hex(rgb), outline="", width=0, tags=self.tag)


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
            self._class_name, "Crosshair-M4", WS_POPUP,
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

    def redraw(self):
        USER32.InvalidateRect(self.hwnd, None, True)

    def _paint(self, hdc: wintypes.HDC):
        background = GDI32.CreateSolidBrush(0x010101)
        rect = wintypes.RECT(0, 0, OVERLAY_SIZE, OVERLAY_SIZE)
        USER32.FillRect(hdc, ctypes.byref(rect), background)
        GDI32.DeleteObject(background)

        settings = self.settings
        prims = build_shape(
            settings.get("style", "十字"),
            settings.get("length", 18),
            settings.get("gap", 7),
            settings.get("dot", 4),
            settings.get("thickness", 2),
        )
        render_shape(
            _GdiBackend(hdc), prims, _hex_to_rgb(settings.get("color", "#39f2a5")),
            max(1, int(settings.get("thickness", 2))),
            max(0, int(settings.get("outline", 2))),
            max(0, int(settings.get("glow", 0))),
            int(settings.get("opacity", 100)),
            OVERLAY_SIZE // 2, OVERLAY_SIZE // 2, 1.0,
        )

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


def _dotted_background_png(width: int, height: int, background: str, dot: str) -> bytes:
    """Build the cream dotted stage as one image instead of hundreds of Canvas items."""
    background_rgba = bytes(_hex_to_rgb(background)) + b"\xff"
    dot_rgba = bytes(_hex_to_rgb(dot)) + b"\xff"
    pixels = bytearray(background_rgba * (width * height))
    for row in range(int(height // 18) + 2):
        for column in range(int(width // 18) + 2):
            center_x = column * 18 + (9 if row % 2 else 0)
            center_y = row * 18
            for offset_y in range(-2, 3):
                y = center_y + offset_y
                if not 0 <= y < height:
                    continue
                for offset_x in range(-2, 3):
                    if offset_x * offset_x + offset_y * offset_y > 4:
                        continue
                    x = center_x + offset_x
                    if 0 <= x < width:
                        index = (y * width + x) * 4
                        pixels[index:index + 4] = dot_rgba
    raw = bytearray()
    stride = width * 4
    for y in range(height):
        raw.append(0)
        raw.extend(pixels[y * stride:(y + 1) * stride])
    header = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + _png_chunk(b"IHDR", header)
            + _png_chunk(b"IDAT", zlib.compress(bytes(raw), 6))
            + _png_chunk(b"IEND", b""))


ICON_SIZES = (16, 32, 48, 64, 128, 256)


def _inside_round_tile(dx: float, dy: float, half: float, radius: float) -> bool:
    if dx > half or dy > half:
        return False
    if dx > half - radius and dy > half - radius:
        return (dx - (half - radius)) ** 2 + (dy - (half - radius)) ** 2 <= radius * radius
    return True


def _icon_sample(x: float, y: float, size: int) -> tuple[int, int, int, int]:
    """Return the RGBA colour of one icon pixel: cream tile, ink border, pink cross."""
    half = (size - 1) / 2.0
    radius = max(1.5, size * 0.22)
    border = max(1.0, size * 0.07)
    arm = size * 0.30
    gap = size * 0.10
    thick = max(1.0, size * 0.12)
    dx, dy = abs(x - half), abs(y - half)
    if not _inside_round_tile(dx, dy, half, radius):
        return (0, 0, 0, 0)
    if not _inside_round_tile(dx, dy, half - border, max(0.5, radius - border)):
        return _hex_to_rgb(INK) + (255,)
    if (dy <= thick / 2 and gap <= dx <= arm) or (dx <= thick / 2 and gap <= dy <= arm):
        return _hex_to_rgb(PINK) + (255,)
    if dx <= thick / 2 and dy <= thick / 2:
        return _hex_to_rgb(PINK) + (255,)
    return _hex_to_rgb(CREAM) + (255,)


def _icon_rgba(size: int) -> bytes:
    """Return size*size RGBA bytes, supersampled 2x for the smaller sizes."""
    scale = 2 if size <= 128 else 1
    fine = size * scale
    samples = [[_icon_sample(x, y, fine) for x in range(fine)] for y in range(fine)]
    if scale == 1:
        return b"".join(bytes(pixel) for row in samples for pixel in row)
    out = bytearray()
    for y in range(size):
        for x in range(size):
            block = [samples[y * 2 + j][x * 2 + i] for j in (0, 1) for i in (0, 1)]
            alpha = sum(pixel[3] for pixel in block)
            if alpha == 0:
                out.extend((0, 0, 0, 0))
                continue
            for channel in range(3):
                out.append(round(sum(pixel[channel] * pixel[3] for pixel in block) / alpha))
            out.append(round(alpha / 4))
    return bytes(out)


def _icon_png(size: int) -> bytes:
    rgba = _icon_rgba(size)
    raw = bytearray()
    stride = size * 4
    for y in range(size):
        raw.append(0)
        raw.extend(rgba[y * stride:(y + 1) * stride])
    png = b"\x89PNG\r\n\x1a\n"
    png += _png_chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0))
    png += _png_chunk(b"IDAT", zlib.compress(bytes(raw), 9))
    png += _png_chunk(b"IEND", b"")
    return png


def _write_icon(path: Path) -> None:
    """Write a multi-size .ico so the taskbar, Start menu and tray all show it."""
    images = [_icon_png(size) for size in ICON_SIZES]
    header = struct.pack("<HHH", 0, 1, len(images))
    offset = 6 + 16 * len(images)
    directory = bytearray()
    body = bytearray()
    for size, png in zip(ICON_SIZES, images):
        directory += struct.pack("<BBBBHHII", size % 256, size % 256, 0, 0, 1, 32, len(png), offset)
        body += png
        offset += len(png)
    path.write_bytes(bytes(header) + bytes(directory) + bytes(body))


def _ensure_icon(path: Path) -> Path:
    """Return the icon path, regenerating the file when it is missing or outdated."""
    try:
        if path.exists():
            head = path.read_bytes()[:6]
            if len(head) == 6:
                _, kind, count = struct.unpack("<HHH", head)
                if kind == 1 and count == len(ICON_SIZES):
                    return path
    except OSError:
        pass
    try:
        _write_icon(path)
    except OSError:
        pass
    return path



# ------------------------------------------------------------------ widgets
def comic_button(parent, text, command, bg=YELLOW, fg=INK, size=10, padx=12, pady=6):
    return tk.Button(
        parent, text=text, command=command, bg=bg, fg=fg,
        activebackground=CREAM, activeforeground=INK,
        relief="flat", bd=0, highlightbackground=INK, highlightthickness=2,
        font=(FONT_CJK, size, "bold"), padx=padx, pady=pady, cursor="hand2",
        disabledforeground="#8A8199",
    )


def comic_label(parent, text, size=10, fg=INK, bg=CREAM, bold=True):
    return tk.Label(parent, text=text, bg=bg, fg=fg,
                    font=(FONT_CJK, size, "bold" if bold else "normal"))


class ComicCard(tk.Frame):
    """Cream panel with a thick ink border and a hard offset shadow."""

    def __init__(self, parent, padding=12, bg=CREAM, **kwargs):
        super().__init__(parent, bg=parent.cget("bg"), **kwargs)
        self.shadow = tk.Frame(self, bg=INK)
        self.body = tk.Frame(self, bg=bg, highlightbackground=INK, highlightthickness=3,
                             bd=0, padx=padding, pady=padding)
        self.shadow.grid(row=0, column=0, rowspan=2, columnspan=2, sticky="nsew")
        self.body.grid(row=0, column=0, sticky="nsew")
        self.rowconfigure(0, weight=1)
        self.columnconfigure(0, weight=1)
        self.rowconfigure(1, minsize=5)
        self.columnconfigure(1, minsize=5)


class PresetGrid(tk.Frame):
    """Grid of clickable crosshair cards with a live thumbnail."""

    def __init__(self, parent, columns, on_pick):
        super().__init__(parent, bg=CREAM)
        self.columns = max(1, int(columns))
        self.on_pick = on_pick
        self.cards: dict[object, tuple[tk.Frame, tk.Label]] = {}
        self._selected_key = None

    def clear(self):
        for child in self.winfo_children():
            child.destroy()
        self.cards.clear()

    def fill(self, items):
        self.clear()
        for column in range(self.columns):
            self.columnconfigure(column, weight=1)
        for index, item in enumerate(items):
            self._add_card(index, item)

    def _add_card(self, index, item):
        key, title, shape = item
        row, column = divmod(index, self.columns)
        active = key == self._selected_key
        card = tk.Frame(self, bg=CREAM,
                        highlightbackground=PINK if active else INK,
                        highlightthickness=3 if active else 2, bd=0, cursor="hand2")
        card.grid(row=row, column=column, padx=5, pady=5, sticky="nsew")
        thumb = tk.Canvas(card, width=112, height=74, bg=STAGE_DARK,
                          highlightthickness=0, bd=0)
        thumb.pack(fill="x")
        thumb.bind("<Configure>",
                   lambda _event, canvas=thumb, values=shape: self._draw_thumb(canvas, values))
        self._draw_thumb(thumb, shape)
        label = tk.Label(card, text=title, bg=CREAM, fg=PINK if active else INK,
                         anchor="center", justify="center", wraplength=118,
                         font=(FONT_CJK, 9, "bold"))
        label.pack(fill="x", padx=2, pady=(4, 5))
        for widget in (card, thumb, label):
            widget.bind("<Button-1>", lambda _event, picked=key: self.on_pick(picked))
        self.cards[key] = (card, label)

    def _draw_thumb(self, thumb, shape):
        width = thumb.winfo_width() or int(thumb.cget("width"))
        height = thumb.winfo_height() or int(thumb.cget("height"))
        signature = (width, height, shape["style"], shape["color"], shape["length"],
                     shape["gap"], shape["dot"], shape["thickness"], shape["outline"],
                     shape["glow"], shape["opacity"])
        if getattr(thumb, "_draw_signature", None) == signature:
            return
        thumb._draw_signature = signature
        thumb.delete("all")
        grid_color = _rgb_to_hex(_mix(_hex_to_rgb(PURPLE), _hex_to_rgb(STAGE_DARK), 0.82))
        for x in range(0, width, 14):
            thumb.create_line(x, 0, x, height, fill=grid_color)
        for y in range(0, height, 14):
            thumb.create_line(0, y, width, y, fill=grid_color)
        prims = build_shape(shape["style"], shape["length"], shape["gap"], shape["dot"], shape["thickness"])
        render_shape(_CanvasBackend(thumb, _hex_to_rgb(STAGE_DARK), "thumb"), prims,
                     _hex_to_rgb(shape["color"]), shape["thickness"], shape["outline"],
                     shape["glow"], shape["opacity"], width / 2, height / 2, 1.0)

    def set_selected(self, key):
        self._selected_key = key
        for card_key, (card, label) in self.cards.items():
            active = card_key == key
            card.configure(highlightbackground=PINK if active else INK,
                           highlightthickness=3 if active else 2)
            label.configure(fg=PINK if active else INK)


class App:
    def __init__(self):
        self.root = tk.Tk()
        self.root.title("Crosshair-M4 // 奶油电玩实验室")
        self.root.configure(bg=CREAM_DEEP)
        self._tray_icon_path = _ensure_icon(RESOURCE_DIR / "crosshair.ico")
        try:
            self.root.iconbitmap(str(self._tray_icon_path))
        except tk.TclError:
            pass
        self.monitors = _virtual_monitors()
        self.settings = self._load_settings()
        self._applying_shape = False
        self._ui_clock = 0.0
        self._preview_scale = 2.0
        self._animation_job = None
        self._change_job = None
        self._ui_events = queue.SimpleQueue()
        self._ui_jobs = 0
        self._ui_poll_job = None
        self._tray_commands = collections.deque()
        self._tray_poll_job = None
        self._shortcut_work_lock = threading.Lock()
        self._shutting_down = False
        self._header_signature = None
        self._stage_signature = None
        self._header_dynamic_items = None
        self._stage_dynamic_items = None
        self._header_trail_palette = None
        self._header_spark_palette = None
        self._header_spark_levels = [-1] * 7
        self._header_line_color = None
        self._stage_glow_palette = None
        self._stage_background_image = None
        self._stage_background_item = None
        self._selected_preset = self.settings.get("preset")
        self._selected_custom = None
        self._stage_bg = _hex_to_rgb(STAGE_SCENE)
        self.overlay = NativeOverlay(self.settings, self.monitors)
        self._build_ui()
        self._apply_visibility()
        self._setup_tray()
        self._apply_taskbar_identity()
        self._write_python_path()
        self.root.after(250, self._apply_taskbar_identity)
        self.root.after(300, lambda: _apply_window_icons(self.root, self._tray_icon_path))
        self.root.after(300, self._keep_settings_window_normal)
        self.root.after(500, self._keep_overlay_topmost)
        self.root.after(STARTUP_MAINTENANCE_DELAY_MS, self._maintain_shortcuts)
        self.root.bind("<Map>", self._on_window_mapped, add="+")
        self.root.bind("<Unmap>", self._on_window_unmapped, add="+")
        self.root.after(150, self._schedule_animation)

    # ------------------------------------------------------------- settings
    def _load_settings(self) -> dict:
        defaults = dict(DEFAULT_SHAPE)
        defaults.update({
            "monitor": 0, "enabled": True, "preset": "霓虹经典",
            "preview_bg": "scene", "custom_presets": [],
        })
        try:
            values = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            values = {}
        if not isinstance(values, dict):
            values = {}

        settings = dict(defaults)
        settings.update(clean_shape(values))
        settings["monitor"] = _clamp_int(values.get("monitor", 0), 0, len(self.monitors) - 1, 0)
        settings["enabled"] = bool(values.get("enabled", True))
        preset = values.get("preset")
        settings["preset"] = preset if preset in PRESETS else "自定义"
        mode = values.get("preview_bg")
        settings["preview_bg"] = mode if mode in {key for key, _ in PREVIEW_MODES} else "scene"

        customs = []
        raw_customs = values.get("custom_presets")
        if isinstance(raw_customs, list):
            for item in raw_customs:
                if not isinstance(item, dict):
                    continue
                entry = clean_shape(item)
                name = str(item.get("name", "")).strip() or f"自定义 {len(customs) + 1}"
                entry["name"] = name[:40]
                customs.append(entry)
        settings["custom_presets"] = customs
        return settings

    def _save_settings(self):
        try:
            saved = {key: value for key, value in self.settings.items() if not key.startswith("_")}
            CONFIG_PATH.write_text(json.dumps(saved, ensure_ascii=False, indent=2), encoding="utf-8")
        except OSError:
            pass

    def _current_shape(self) -> dict:
        return clean_shape({key: self.settings.get(key) for key in DEFAULT_SHAPE})

    def _apply_shape(self, shape: dict):
        self._applying_shape = True
        try:
            self.settings.update(shape)
            self.style_var.set(shape["style"])
            self.color_var.set(shape["color"])
            self.color_label.configure(text=shape["color"], fg=shape["color"])
            for key, scale in self.scales.items():
                if key in shape:
                    scale.set(int(shape[key]))
        finally:
            self._applying_shape = False

    def _shape_from_ui(self) -> dict:
        shape = {key: int(float(scale.get())) for key, scale in self.scales.items()}
        shape["style"] = self.style_var.get()
        shape["color"] = self.color_var.get()
        return shape

    def _changed(self, deferred=False):
        """Persist widget values; a real difference turns the shape into a custom one."""
        if self._applying_shape:
            return
        shape = self._shape_from_ui()
        differs = any(self.settings.get(key) != value for key, value in shape.items())
        self.settings.update(shape)
        if differs:
            self.settings["preset"] = "自定义"
            self._selected_preset = None
            self._selected_custom = None
            self.preset_grid.set_selected(None)
            self.custom_grid.set_selected(None)
            self._update_custom_buttons()
        self.overlay.redraw()
        if deferred:
            self._schedule_change_commit()
        else:
            self._commit_changes()

    def _scale_changed(self, key: str):
        self._changed(deferred=True)

    def _schedule_change_commit(self):
        if self._change_job is not None:
            try:
                self.root.after_cancel(self._change_job)
            except tk.TclError:
                pass
        self._change_job = self.root.after(CHANGE_COMMIT_DELAY_MS, self._commit_changes)

    def _commit_changes(self):
        self._change_job = None
        self._refresh_preview()
        self._save_settings()

    def _flush_changes(self):
        if self._change_job is None:
            return
        try:
            self.root.after_cancel(self._change_job)
        except tk.TclError:
            pass
        self._change_job = None
        self._refresh_preview()
        self._save_settings()

    def _set_color(self, value: str):
        self.color_var.set(value)
        self.color_label.configure(text=value, fg=value)
        self._changed()

    def _choose_color(self):
        chosen = colorchooser.askcolor(color=self.color_var.get(), title="选择准星颜色")[1]
        if chosen:
            self._set_color(chosen)

    def _monitor_changed(self, _event=None):
        names = [monitor[4] for monitor in self.monitors]
        if self.monitor_var.get() in names:
            self.settings["monitor"] = names.index(self.monitor_var.get())
            self.overlay.reposition()
            self._save_settings()

    # ------------------------------------------------------------- presets
    def _pick_preset(self, name: str):
        if name not in PRESETS:
            return
        self._apply_shape(clean_shape(PRESETS[name]))
        self._changed()
        self.settings["preset"] = name
        self._selected_preset = name
        self._selected_custom = None
        self.preset_grid.set_selected(name)
        self.custom_grid.set_selected(None)
        self._update_custom_buttons()
        self._save_settings()
        self._status(f"已载入预置：{name}")

    def _set_filter(self, name: str):
        self._filter = name
        for key, button in self.filter_buttons.items():
            button.configure(bg=YELLOW if key == name else CREAM)
        items = []
        for preset_name, values in PRESETS.items():
            if name == "全部" or values.get("category") == name:
                items.append((preset_name, preset_name, clean_shape(values)))
        self.preset_grid.fill(items)
        self.preset_grid.set_selected(self._selected_preset)

    # ------------------------------------------------------- custom library
    def _custom_items(self):
        return [(index, item["name"], item)
                for index, item in enumerate(self.settings["custom_presets"])]

    def _refresh_custom_grid(self):
        self.custom_grid.fill(self._custom_items())
        self.custom_grid.set_selected(self._selected_custom)
        count = len(self.settings["custom_presets"])
        self.custom_count_label.configure(text=f"已保存 {count} 个自定义准星 · 数量不限")
        self._update_custom_buttons()

    def _update_custom_buttons(self):
        state = "normal" if self._selected_custom is not None else "disabled"
        for button in self.custom_action_buttons:
            button.configure(state=state)

    def _unique_name(self, base: str) -> str:
        names = {item["name"] for item in self.settings["custom_presets"]}
        base = base.strip() or "自定义"
        if base not in names:
            return base
        index = 2
        while f"{base} ({index})" in names:
            index += 1
        return f"{base} ({index})"

    def _valid_custom_index(self, index):
        items = self.settings["custom_presets"]
        if index is None or not (0 <= index < len(items)):
            return None
        return items[index]

    def _save_custom_new(self):
        items = self.settings["custom_presets"]
        raw = self.custom_name_var.get().strip()
        entry = self._current_shape()
        entry["name"] = self._unique_name(raw or f"自定义 {len(items) + 1}")[:40]
        items.append(entry)
        self._selected_custom = len(items) - 1
        self.custom_name_var.set("")
        self._save_settings()
        self._refresh_custom_grid()
        self._status(f"已保存为新准星：{entry['name']}")

    def _overwrite_custom(self):
        index = self._selected_custom
        item = self._valid_custom_index(index)
        if item is None:
            return
        entry = self._current_shape()
        entry["name"] = item["name"]
        self.settings["custom_presets"][index] = entry
        self._save_settings()
        self._refresh_custom_grid()
        self._status(f"已覆盖保存：{entry['name']}")

    def _apply_custom(self, index=None):
        if index is None:
            index = self._selected_custom
        item = self._valid_custom_index(index)
        if item is None:
            return
        self._apply_shape(clean_shape(item))
        self._changed()
        self.settings["preset"] = "自定义"
        self._selected_preset = None
        self._selected_custom = index
        self.preset_grid.set_selected(None)
        self.custom_grid.set_selected(index)
        self._update_custom_buttons()
        self._save_settings()
        self._status(f"已载入自定义准星：{item['name']}")

    def _pick_custom(self, index):
        self._selected_custom = index
        self._apply_custom(index)

    def _rename_custom(self):
        index = self._selected_custom
        item = self._valid_custom_index(index)
        if item is None:
            return
        answer = simpledialog.askstring("重命名准星", "新的名称：", initialvalue=item["name"],
                                       parent=self.root)
        if not answer or not answer.strip():
            return
        new_name = answer.strip()[:40]
        if new_name == item["name"]:
            return
        item["name"] = self._unique_name(new_name)
        self._save_settings()
        self._refresh_custom_grid()
        self._status(f"已重命名为：{item['name']}")

    def _duplicate_custom(self):
        index = self._selected_custom
        item = self._valid_custom_index(index)
        if item is None:
            return
        entry = dict(item)
        entry["name"] = self._unique_name(item["name"] + " 副本")
        self.settings["custom_presets"].append(entry)
        self._selected_custom = len(self.settings["custom_presets"]) - 1
        self._save_settings()
        self._refresh_custom_grid()
        self._status(f"已复制：{entry['name']}")

    def _delete_custom(self):
        index = self._selected_custom
        item = self._valid_custom_index(index)
        if item is None:
            return
        if not messagebox.askyesno("删除准星", f"确定删除「{item['name']}」吗？", parent=self.root):
            return
        del self.settings["custom_presets"][index]
        self._selected_custom = None
        self._save_settings()
        self._refresh_custom_grid()
        self._status(f"已删除：{item['name']}")

    def _status(self, message: str):
        if hasattr(self, "status_label"):
            self.status_label.configure(text=message)

    # ---------------------------------------------------------- visibility
    def _toggle(self):
        self.settings["enabled"] = bool(self.enabled_var.get())
        self._apply_visibility()
        self._update_toggle_button()
        self._save_settings()

    def _toggle_button(self):
        self.enabled_var.set(not self.enabled_var.get())
        self._toggle()

    def _update_toggle_button(self):
        active = bool(self.enabled_var.get())
        self.visible_button.configure(text="● 准星 ON" if active else "○ 准星 OFF",
                                      bg=MINT if active else CREAM_DEEP)

    def _apply_visibility(self):
        self.overlay.set_visible(bool(self.enabled_var.get()))

    def _reset(self):
        shape = clean_shape(PRESETS["霓虹经典"])
        shape["opacity"] = 100
        self._apply_shape(shape)
        self._changed()
        self.settings["preset"] = "霓虹经典"
        self._selected_preset = "霓虹经典"
        self._selected_custom = None
        self.enabled_var.set(True)
        self._toggle()
        self.preset_grid.set_selected("霓虹经典")
        self.custom_grid.set_selected(None)
        self._update_custom_buttons()
        self._save_settings()
        self._status("已恢复默认准星")

    def _keep_overlay_topmost(self):
        if self.enabled_var.get() and self.overlay.winfo_viewable():
            USER32.SetWindowPos(self.overlay.winfo_id(), HWND_TOPMOST, 0, 0, 0, 0,
                                SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_SHOWWINDOW)
        self.root.after(1000, self._keep_overlay_topmost)

    def _keep_settings_window_normal(self):
        """Keep the settings window out of the always-on-top band.

        Only the crosshair overlay belongs there: a management window that stays
        on top blocks every other window until it is minimised by hand.
        """
        try:
            frame = _frame_hwnd(self.root)
        except tk.TclError:
            return
        if USER32.GetWindowLongPtrW(frame, GWL_EXSTYLE) & WS_EX_TOPMOST:
            USER32.SetWindowPos(frame, HWND_NOTOPMOST, 0, 0, 0, 0,
                                SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE)

    # ---------------------------------------------------------------- tray
    def _setup_tray(self):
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
        self._tray_data.szTip = "Crosshair-M4"
        SHELL32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(self._tray_data))
        self._native_menu = USER32.CreatePopupMenu()
        for label, command_id in (
            ("显示设置", TRAY_CMD_SHOW),
            ("显示 / 隐藏准星", TRAY_CMD_TOGGLE),
        ):
            USER32.AppendMenuW(self._native_menu, MF_STRING, command_id, label)
        USER32.AppendMenuW(self._native_menu, MF_SEPARATOR, 0, None)
        USER32.AppendMenuW(self._native_menu, MF_STRING, TRAY_CMD_EXIT, "退出程序")
        self._tray_old_proc = USER32.GetWindowLongPtrW(self.root.winfo_id(), GWL_WNDPROC)

        @WNDPROC
        def tray_proc(hwnd, message, wparam, lparam):
            # This runs as a ctypes callback inside Tk's window procedure.
            # Only Win32 and plain Python are safe here: any Tcl call that
            # pumps messages re-enters Python with an inconsistent thread
            # state and aborts the process, so commands are queued instead.
            if message == WM_TRAY:
                event = lparam & 0xFFFF
                if event == WM_RBUTTONUP:
                    _trace("tray WM_RBUTTONUP")
                    self._show_native_tray_menu(hwnd)
                elif event == WM_LBUTTONDBLCLK:
                    self._queue_tray_command(TRAY_CMD_SHOW)
                return 0
            return USER32.CallWindowProcW(self._tray_old_proc, hwnd, message, wparam, lparam)

        self._tray_proc = tray_proc
        USER32.SetWindowLongPtrW(self.root.winfo_id(), GWL_WNDPROC, ctypes.cast(tray_proc, ctypes.c_void_p).value)
        self._schedule_tray_poll()

    def _show_native_tray_menu(self, hwnd):
        """Track a native popup menu in the tray callback.

        Tk menus run their own modal message loop and invoke Python commands
        while still nested inside the tray callback. On Python 3.13 that
        re-enters the interpreter with no thread state and aborts the process,
        which Windows then reports after a multi-second delay. A native menu
        only returns the chosen command here, and the action itself is queued
        for the Tk main loop so nothing in this callback touches Tcl.
        """
        _trace("native menu open")
        point = POINT()
        USER32.GetCursorPos(ctypes.byref(point))
        USER32.SetForegroundWindow(hwnd)
        command = USER32.TrackPopupMenu(
            self._native_menu,
            TPM_LEFTALIGN | TPM_RIGHTBUTTON | TPM_NONOTIFY | TPM_RETURNCMD,
            point.x, point.y, 0, hwnd, None,
        )
        # Let the menu finish its own teardown before anything else runs.
        USER32.PostMessageW(hwnd, WM_NULL, 0, 0)
        if command:
            self._queue_tray_command(int(command))
        _trace(f"native menu closed command={command}")

    def _queue_tray_command(self, command):
        """Hand a tray command to the Tk main loop.

        The tray callback is a ctypes window procedure, so it must not call
        into Tk: deiconify/lift/focus_force pump messages synchronously and
        re-entering Python from there kills the process with a fatal
        PyEval_RestoreThread error. Queueing keeps the callback pure Win32.
        """
        if self._shutting_down:
            return
        self._tray_commands.append(int(command))
        _trace(f"tray command queued {command}")

    def _schedule_tray_poll(self):
        if self._tray_poll_job is None and not self._shutting_down:
            self._tray_poll_job = self.root.after(TRAY_POLL_INTERVAL_MS, self._poll_tray_commands)

    def _poll_tray_commands(self):
        self._tray_poll_job = None
        try:
            while self._tray_commands and not self._shutting_down:
                self._run_tray_command(self._tray_commands.popleft())
        finally:
            self._schedule_tray_poll()

    def _run_tray_command(self, command):
        _trace(f"tray command {command}")
        if command == TRAY_CMD_SHOW:
            self.show_from_tray()
        elif command == TRAY_CMD_TOGGLE:
            self._toggle_button()
        elif command == TRAY_CMD_EXIT:
            self._exit_app()

    def show_from_tray(self):
        self.root.deiconify()
        self.root.lift()
        self.root.focus_force()
        self._keep_settings_window_normal()
        self._schedule_animation()

    def hide_to_tray(self):
        self._flush_changes()
        self._save_settings()
        self._cancel_animation()
        self.root.withdraw()

    def _on_window_mapped(self, event):
        if event.widget is self.root:
            self._schedule_animation()

    def _on_window_unmapped(self, event):
        if event.widget is self.root:
            self._cancel_animation()

    def _remove_tray(self):
        if hasattr(self, "_tray_data"):
            SHELL32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(self._tray_data))
        if getattr(self, "_native_menu", None):
            USER32.DestroyMenu(self._native_menu)
            self._native_menu = None
        if getattr(self, "_tray_hicon", None):
            USER32.DestroyIcon(self._tray_hicon)
            self._tray_hicon = None

    def _apply_taskbar_identity(self):
        try:
            launcher, _arguments, _working_dir = self._launcher_target()
            icon = launcher if getattr(sys, "frozen", False) else self._tray_icon_path
            _set_window_app_properties(self.root.winfo_id(), launcher, icon)
            frame = _frame_hwnd(self.root)
            if frame != self.root.winfo_id():
                _set_window_app_properties(frame, launcher, icon)
        except (OSError, tk.TclError, ValueError):
            pass

    def _maintain_shortcuts(self):
        """Create missing or stale shortcuts without touching taskbar pins."""
        self._start_shortcut_worker()

    def _start_shortcut_worker(self):
        if self._ui_jobs:
            return
        self._ui_jobs += 1
        self._schedule_worker_poll()

        def worker():
            message = None
            try:
                with self._shortcut_work_lock:
                    message = self._shortcut_worker_job()
            except Exception:
                message = "快捷方式维护失败，请稍后重试"
            finally:
                self._ui_events.put(("shortcut_done", message))

        threading.Thread(target=worker, name="crosshair-shortcuts-setup", daemon=True).start()

    def _shortcut_worker_job(self) -> str | None:
        if not SHORTCUT_TOOL.exists():
            raise OSError("shortcut helper is missing")
        target, arguments, working_dir = self._launcher_target()
        icon = target if getattr(sys, "frozen", False) else self._tray_icon_path
        links = self._shortcut_links()
        updated = False
        for link in links:
            info = _shortcut_info(link) if link.exists() else None
            current = (
                info is not None
                and Path(info["target"]).resolve() == target.resolve()
                and info["arguments"] == arguments
                and Path(info["workdir"]).resolve() == working_dir.resolve()
                and Path(info["icon"]).resolve() == icon.resolve()
                and info["app_id"] == APP_USER_MODEL_ID
            )
            if not current:
                link.parent.mkdir(parents=True, exist_ok=True)
                if _run_shortcut_tool(
                        "write", str(link), str(target), arguments, str(working_dir),
                        str(icon), "Crosshair-M4", APP_USER_MODEL_ID) is None:
                    raise OSError("unable to write shortcut")
                updated = True
        if updated:
            return "快捷方式已更新"
        return None

    def _schedule_worker_poll(self):
        if self._ui_poll_job is None and self._ui_jobs:
            self._ui_poll_job = self.root.after(100, self._poll_worker_events)

    def _poll_worker_events(self):
        self._ui_poll_job = None
        while True:
            try:
                kind, payload = self._ui_events.get_nowait()
            except queue.Empty:
                break
            if kind == "shortcut_done":
                self._ui_jobs = max(0, self._ui_jobs - 1)
                if payload:
                    self._status(payload)
        self._schedule_worker_poll()

    @staticmethod
    def _shortcut_links() -> list[Path]:
        return _own_shortcut_links()

    @staticmethod
    def _pythonw_path() -> Path:
        current = Path(sys.executable)
        if current.name.lower() == "pythonw.exe":
            return current
        candidate = current.with_name("pythonw.exe")
        return candidate if candidate.exists() else current

    @staticmethod
    def _launch_script() -> Path:
        launcher = APP_DIR / "crosshair.pyw"
        return launcher if launcher.exists() else APP_DIR / "crosshair.py"

    def _launcher_target(self) -> tuple[Path, str, Path]:
        """Return (target, arguments, working directory) used by the shortcuts."""
        if getattr(sys, "frozen", False):
            return Path(sys.executable).resolve(), "", APP_DIR
        launcher = APP_DIR / "Crosshair-M4.exe"
        if launcher.exists():
            return launcher, "", APP_DIR
        return self._pythonw_path(), '"' + str(self._launch_script()) + '"', APP_DIR

    def _write_python_path(self):
        """Record the interpreter so the launcher works even without PATH."""
        if getattr(sys, "frozen", False):
            return
        record = APP_DIR / "pythonw.path"
        value = str(self._pythonw_path())
        try:
            if record.exists() and record.read_text(encoding="utf-8").strip() == value:
                return
            record.write_text(value, encoding="utf-8")
        except OSError:
            pass


    def _exit_app(self):
        _trace("exit start")
        if self._shutting_down:
            _trace("exit already shutting down")
            return
        self._flush_changes()
        _trace("exit flushed")
        self._shutting_down = True
        self._cancel_animation()
        _trace("exit animation cancelled")
        for job in self.root.tk.splitlist(self.root.tk.call("after", "info")):
            try:
                self.root.after_cancel(job)
            except tk.TclError:
                pass
        self._ui_poll_job = None
        self._tray_poll_job = None
        self._tray_commands.clear()
        self._save_settings()
        _trace("exit settings saved")
        self.root.withdraw()
        _trace("exit withdrawn")
        self._remove_tray()
        _trace("exit tray removed")
        self.overlay.destroy()
        _trace("exit overlay destroyed")
        os._exit(0)

    def close(self):
        self._exit_app()

    # ----------------------------------------------------------------- UI
    def _place_default_window(self, attempt: int = 0) -> None:
        """Centre the real Windows frame, including its invisible borders."""
        root = self.root
        if not root.winfo_ismapped():
            if attempt < 2:
                root.after(50, lambda: self._place_default_window(attempt + 1))
            return
        try:
            frame = _frame_hwnd(root)
        except tk.TclError:
            return

        work_left, work_top, work_right, work_bottom = _work_area()
        work_width = work_right - work_left
        work_height = work_bottom - work_top
        max_frame_width = max(320, min(WINDOW_MAX_WIDTH, work_width - 2 * WINDOW_MARGIN))
        max_frame_height = max(180, work_height - 2 * WINDOW_MARGIN)
        target_width = min(max_frame_width,
                           int(max_frame_height * WINDOW_ASPECT[0] / WINDOW_ASPECT[1]))
        target_width = max(target_width, min(WINDOW_MIN_WIDTH, max_frame_width))
        target_height = int(round(target_width * WINDOW_ASPECT[1] / WINDOW_ASPECT[0]))

        target_left = work_left + (work_width - target_width) // 2
        target_top = work_top + (work_height - target_height) // 2
        root.minsize(min(960, max(320, target_width - 16)),
                     min(540, max(180, target_height - 40)))
        if attempt == 0:
            USER32.SetWindowPos(frame, None, target_left, target_top, target_width, target_height,
                                SWP_NOZORDER | SWP_NOACTIVATE)
        else:
            visible = _visible_bounds(frame)
            outer = wintypes.RECT()
            if visible is not None and USER32.GetWindowRect(frame, ctypes.byref(outer)):
                delta_x = (work_left + work_right - visible[0] - visible[2]) // 2
                delta_y = (work_top + work_bottom - visible[1] - visible[3]) // 2
                if delta_x or delta_y:
                    USER32.SetWindowPos(
                        frame, None, outer.left + delta_x, outer.top + delta_y,
                        outer.right - outer.left, outer.bottom - outer.top,
                        SWP_NOZORDER | SWP_NOACTIVATE)
        if attempt < 2:
            root.after(180, lambda: self._place_default_window(attempt + 1))

    def _build_ui(self):
        root = self.root
        root.resizable(True, True)
        root.protocol("WM_DELETE_WINDOW", self.hide_to_tray)
        # Provisional geometry so the window does not flash at a random size;
        # _place_default_window measures the real frame and corrects it.
        work_left, work_top, work_right, work_bottom = _work_area()
        work_width = work_right - work_left
        work_height = work_bottom - work_top
        frame_width = max(min(WINDOW_MIN_WIDTH, work_width - 2 * WINDOW_MARGIN),
                          min(WINDOW_MAX_WIDTH, work_width - 2 * WINDOW_MARGIN,
                              int((work_height - 2 * WINDOW_MARGIN) * WINDOW_ASPECT[0] / WINDOW_ASPECT[1])))
        frame_height = int(round(frame_width * WINDOW_ASPECT[1] / WINDOW_ASPECT[0]))
        client_width = max(1, frame_width - 16)
        client_height = max(1, frame_height - 40)
        root.minsize(min(960, client_width), min(540, client_height))
        root.geometry(f"{client_width}x{client_height}"
                      f"{work_left + (work_width - frame_width) // 2:+d}"
                      f"{work_top + (work_height - frame_height) // 2:+d}")
        root.after(100, self._place_default_window)

        shell = tk.Frame(root, bg=CREAM_DEEP)
        shell.pack(fill="both", expand=True)
        canvas = tk.Canvas(shell, bg=CREAM_DEEP, highlightthickness=0, bd=0)
        scrollbar = tk.Scrollbar(shell, orient="vertical", command=canvas.yview,
                                 bg=CREAM_DEEP, troughcolor=CREAM_DEEP, activebackground=PINK,
                                 highlightthickness=0, bd=0, width=14)
        canvas.configure(yscrollcommand=scrollbar.set)
        canvas.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")
        content = tk.Frame(canvas, bg=CREAM_DEEP, padx=18, pady=16)
        content_window = canvas.create_window((0, 0), window=content, anchor="nw")

        def update_scroll(_event=None):
            canvas.configure(scrollregion=canvas.bbox("all"))

        def stretch(event):
            canvas.itemconfigure(content_window, width=max(event.width, content.winfo_reqwidth()))

        content.bind("<Configure>", update_scroll)
        canvas.bind("<Configure>", stretch)
        canvas.bind_all("<MouseWheel>",
                        lambda event: canvas.yview_scroll(-int(event.delta / 120), "units"))

        self.header_canvas = tk.Canvas(content, height=128, bg=HEADER_BG,
                                       highlightthickness=3, highlightbackground=INK, bd=0)
        self.header_canvas.pack(fill="x")
        self.header_canvas.bind("<Configure>", lambda _event: self._draw_header_static())

        body = tk.Frame(content, bg=CREAM_DEEP)
        body.pack(fill="both", expand=True, pady=(14, 0))
        body.columnconfigure(0, weight=0, minsize=456)
        body.columnconfigure(1, weight=1)
        left = tk.Frame(body, bg=CREAM_DEEP, width=456)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 18))
        right = tk.Frame(body, bg=CREAM_DEEP)
        right.grid(row=0, column=1, sticky="nsew")

        self._build_stage(left)
        self._build_controls(left)
        self._build_tune(left)
        self._build_library(right)

        footer = tk.Frame(content, bg=CREAM_DEEP)
        footer.pack(fill="x", pady=(16, 0))
        comic_button(footer, "恢复默认", self._reset, bg=CREAM).pack(side="left")
        comic_button(footer, "隐藏到托盘", self.hide_to_tray, bg=CREAM).pack(side="left", padx=8)
        comic_button(footer, "退出程序", self._exit_app, bg=PINK, fg=WHITE).pack(side="left")
        self.status_label = tk.Label(footer, text="就绪", bg=CREAM_DEEP, fg=INK,
                                     font=(FONT_CJK, 9, "bold"), anchor="e")
        self.status_label.pack(side="right")

        note = tk.Label(
            content,
            text="准星窗口不激活、不拦截游戏输入；准星本体没有任何动效，界面里的光效只属于预览。独占全屏模式可能看不到外置层。",
            bg=CREAM_DEEP, fg=INK, font=(FONT_CJK, 9), anchor="w", justify="left")
        note.pack(fill="x", pady=(10, 0))

        self._draw_header_static()
        self._draw_stage_static()
        self._refresh_custom_grid()
        self._update_toggle_button()

    def _build_stage(self, parent):
        card = ComicCard(parent, padding=10)
        card.pack(fill="x")
        self.stage_canvas = tk.Canvas(card.body, width=428, height=300, bg=STAGE_SCENE,
                                      highlightthickness=3, highlightbackground=INK, bd=0)
        self.stage_canvas.pack(fill="x")
        self.stage_canvas.bind("<Configure>", lambda _event: self._draw_stage_static())
        row = tk.Frame(card.body, bg=CREAM)
        row.pack(fill="x", pady=(8, 0))
        comic_label(row, "预览背景", size=9).pack(side="left")
        self.mode_buttons = {}
        for key, title in PREVIEW_MODES:
            button = comic_button(row, title, lambda picked=key: self._set_preview_bg(picked),
                                  bg=CREAM, size=9, padx=10, pady=4)
            button.pack(side="left", padx=(6, 0))
            self.mode_buttons[key] = button
        comic_label(row, "放大 2×", size=9, fg=PINK).pack(side="right")
        self._update_mode_buttons()

    def _build_controls(self, parent):
        card = ComicCard(parent, padding=10)
        card.pack(fill="x", pady=(12, 0))
        row = tk.Frame(card.body, bg=CREAM)
        row.pack(fill="x")
        self.enabled_var = tk.BooleanVar(value=bool(self.settings.get("enabled", True)))
        self.visible_button = comic_button(row, "● 准星 ON", self._toggle_button,
                                           bg=MINT, size=11, padx=16, pady=8)
        self.visible_button.pack(side="left")
        monitor_box = tk.Frame(row, bg=CREAM)
        monitor_box.pack(side="right")
        comic_label(monitor_box, "显示器", size=9).pack(side="left", padx=(0, 6))
        index = int(self.settings.get("monitor", 0))
        self.monitor_var = tk.StringVar(value=self.monitors[index][4])
        menu = tk.OptionMenu(monitor_box, self.monitor_var, *[monitor[4] for monitor in self.monitors],
                             command=self._monitor_changed)
        self._style_option_menu(menu)
        menu.pack(side="left")

    @staticmethod
    def _style_option_menu(menu):
        menu.configure(bg=CREAM, fg=INK, activebackground=YELLOW, activeforeground=INK,
                       highlightbackground=INK, highlightthickness=2, relief="flat", bd=0,
                       font=(FONT_CJK, 9, "bold"), anchor="w", padx=8, pady=4)
        menu["menu"].configure(bg=CREAM, fg=INK, activebackground=PINK, activeforeground=WHITE,
                               borderwidth=0, font=(FONT_CJK, 9, "bold"))

    def _build_tune(self, parent):
        card = ComicCard(parent, padding=12)
        card.pack(fill="x", pady=(12, 0))
        comic_label(card.body, "FINE TUNE // 精细调校", size=9, fg=PINK).pack(anchor="w", pady=(0, 8))

        style_row = tk.Frame(card.body, bg=CREAM)
        style_row.pack(fill="x", pady=(0, 6))
        comic_label(style_row, "准星样式", size=10).pack(side="left")
        self.style_var = tk.StringVar(value=self.settings.get("style", "十字"))
        style_menu = tk.OptionMenu(style_row, self.style_var, *STYLE_OPTIONS,
                                   command=lambda _value=None: self._changed())
        self._style_option_menu(style_menu)
        style_menu.pack(side="right")

        color_row = tk.Frame(card.body, bg=CREAM)
        color_row.pack(fill="x", pady=(0, 8))
        comic_label(color_row, "颜色", size=10).pack(side="left")
        self.color_var = tk.StringVar(value=self.settings.get("color", "#39f2a5"))
        self.color_label = tk.Label(color_row, text=self.color_var.get(), bg=CREAM,
                                    fg=self.color_var.get(), font=(FONT_CJK, 9, "bold"))
        self.color_label.pack(side="left", padx=(8, 0))
        comic_button(color_row, "自选颜色", self._choose_color, bg=CREAM, size=9,
                     padx=10, pady=3).pack(side="right")

        swatches = tk.Frame(card.body, bg=CREAM)
        swatches.pack(fill="x", pady=(0, 10))
        for value in SWATCHES:
            button = tk.Button(swatches, bg=value, relief="flat", bd=0, width=3, height=1,
                               highlightbackground=INK, highlightthickness=2, cursor="hand2",
                               command=lambda picked=value: self._set_color(picked))
            button.pack(side="left", padx=(0, 5))

        self.scales: dict[str, tk.Scale] = {}
        specs = [("length", "长度", 1, 80), ("thickness", "线宽", 1, 12), ("gap", "间隙", 0, 40),
                 ("outline", "描边", 0, 8), ("dot", "中心点", 1, 20), ("glow", "静态辉光", 0, 6),
                 ("opacity", "不透明度", 10, 100)]
        for key, title, low, high in specs:
            row = tk.Frame(card.body, bg=CREAM)
            row.pack(fill="x")
            comic_label(row, title, size=10).pack(side="left")
            scale = tk.Scale(row, from_=low, to=high, orient="horizontal", showvalue=True,
                             resolution=1, command=lambda _value, k=key: self._scale_changed(k),
                             bg=CREAM, fg=INK, troughcolor=CREAM_DEEP, activebackground=PINK,
                             highlightthickness=0, bd=0, sliderrelief="flat", width=12, length=300,
                             font=(FONT_CJK, 8, "bold"))
            scale.set(int(self.settings.get(key, low)))
            scale.pack(side="right")
            self.scales[key] = scale

    def _build_library(self, parent):
        tabs = tk.Frame(parent, bg=CREAM_DEEP)
        tabs.pack(fill="x")
        self.tab_buttons = {}
        for key, title in (("presets", "内置预置"), ("custom", "我的准星库")):
            button = comic_button(tabs, title, lambda picked=key: self._show_tab(picked),
                                  bg=CREAM, size=11, padx=16, pady=8)
            button.pack(side="left", padx=(0, 8))
            self.tab_buttons[key] = button

        self.presets_frame = tk.Frame(parent, bg=CREAM_DEEP)
        self.custom_frame = tk.Frame(parent, bg=CREAM_DEEP)

        filters = tk.Frame(self.presets_frame, bg=CREAM_DEEP)
        filters.pack(fill="x", pady=(12, 6))
        comic_label(filters, "筛选", size=9, bg=CREAM_DEEP).pack(side="left", padx=(0, 8))
        self.filter_buttons = {}
        for name in FILTERS:
            button = comic_button(filters, name, lambda picked=name: self._set_filter(picked),
                                  bg=CREAM, size=9, padx=10, pady=4)
            button.pack(side="left", padx=(0, 6))
            self.filter_buttons[name] = button
        preset_card = ComicCard(self.presets_frame, padding=8)
        preset_card.pack(fill="x")
        self.preset_grid = PresetGrid(preset_card.body, columns=4, on_pick=self._pick_preset)
        self.preset_grid.pack(fill="x")

        bar = ComicCard(self.custom_frame, padding=10)
        bar.pack(fill="x", pady=(12, 0))
        entry_row = tk.Frame(bar.body, bg=CREAM)
        entry_row.pack(fill="x")
        comic_label(entry_row, "名称", size=10).pack(side="left")
        self.custom_name_var = tk.StringVar()
        entry = tk.Entry(entry_row, textvariable=self.custom_name_var, bg=WHITE, fg=INK,
                         relief="flat", highlightbackground=INK, highlightthickness=2,
                         font=(FONT_CJK, 10), width=18)
        entry.pack(side="left", padx=(8, 8))
        comic_button(entry_row, "＋ 保存为新准星", self._save_custom_new, bg=MINT,
                     size=10).pack(side="left")
        action_row = tk.Frame(bar.body, bg=CREAM)
        action_row.pack(fill="x", pady=(8, 0))
        self.custom_action_buttons = []
        actions = [("载入", self._apply_custom, CYAN, INK), ("覆盖保存", self._overwrite_custom, YELLOW, INK),
                   ("重命名", self._rename_custom, CREAM, INK), ("复制", self._duplicate_custom, CREAM, INK),
                   ("删除", self._delete_custom, PINK, WHITE)]
        for title, command, background, foreground in actions:
            button = comic_button(action_row, title, command, bg=background, fg=foreground,
                                  size=9, padx=10, pady=4)
            button.pack(side="left", padx=(0, 6))
            self.custom_action_buttons.append(button)
        self.custom_count_label = comic_label(bar.body, "", size=9, fg=PINK)
        self.custom_count_label.pack(anchor="w", pady=(8, 0))

        custom_card = ComicCard(self.custom_frame, padding=8)
        custom_card.pack(fill="x", pady=(10, 0))
        self.custom_grid = PresetGrid(custom_card.body, columns=4, on_pick=self._pick_custom)
        self.custom_grid.pack(fill="x")

        self._show_tab("presets")
        self._set_filter("全部")

    def _show_tab(self, key: str):
        self._tab = key
        for name, frame in (("presets", self.presets_frame), ("custom", self.custom_frame)):
            if name == key:
                frame.pack(fill="x")
            else:
                frame.pack_forget()
        for name, button in self.tab_buttons.items():
            button.configure(bg=YELLOW if name == key else CREAM)

    def _set_preview_bg(self, mode: str):
        self.settings["preview_bg"] = mode
        self._update_mode_buttons()
        self._draw_stage_static(force=True)
        self._save_settings()

    def _update_mode_buttons(self):
        current = self.settings.get("preview_bg", "scene")
        for key, button in self.mode_buttons.items():
            button.configure(bg=YELLOW if key == current else CREAM)

    # ------------------------------------------------------------- drawing
    def _draw_header_static(self):
        canvas = self.header_canvas
        width = max(320, canvas.winfo_width())
        height = max(110, canvas.winfo_height())
        signature = (width, height)
        if signature == self._header_signature:
            return
        self._header_signature = signature
        canvas.delete("stat")
        background = _hex_to_rgb(HEADER_BG)
        if self._header_trail_palette is None:
            self._header_trail_palette = [
                (_rgb_to_hex(_mix(_hex_to_rgb(color), background, 0.74)),
                 _rgb_to_hex(_mix(_hex_to_rgb(color), background, 0.5)))
                for color in (PINK, CYAN, YELLOW)
            ]
            self._header_spark_palette = [
                _rgb_to_hex(_mix((255, 255, 255), background, 0.25 + 0.5 * (1 - index / 8)))
                for index in range(9)
            ]
            self._header_line_color = _rgb_to_hex(
                _mix(_hex_to_rgb(PURPLE), background, 0.5))
        for row in range(5):
            for column in range(16):
                x = width - 18 - column * 14 - (row % 2) * 7
                y = 14 + row * 13
                radius = max(0.8, 5.2 - column * 0.3)
                if x > width - 8:
                    continue
                canvas.create_oval(x - radius, y - radius, x + radius, y + radius,
                                   fill=PINK if (row + column) % 2 else PURPLE,
                                   outline="", tags="stat")
        canvas.create_text(30, 36, text="CROSSHAIR-M4", anchor="w", font=(FONT_DISPLAY, 34),
                           fill=PINK, tags="stat")
        canvas.create_text(26, 32, text="CROSSHAIR-M4", anchor="w", font=(FONT_DISPLAY, 34),
                           fill=CREAM, tags="stat")
        canvas.create_text(28, 70, text="奶油电玩 · 准星实验室", anchor="w",
                           font=(FONT_CJK, 15, "bold"), fill=CYAN, tags="stat")
        canvas.create_text(28, 96, text="外置准星 · 点击穿透 · 准星本体静止 · 界面光效自由发挥",
                           anchor="w", font=(FONT_CJK, 9), fill=CREAM_DEEP, tags="stat")
        canvas.create_rectangle(width - 150, 82, width - 22, 110, fill=YELLOW,
                                outline=INK, width=2, tags="stat")
        canvas.create_text(width - 86, 96, text="LIVE // 10", font=(FONT_DISPLAY, 12),
                           fill=INK, tags="stat")
        canvas.tag_raise("stat")

    def _ensure_header_dynamic_items(self):
        if self._header_dynamic_items is not None:
            return self._header_dynamic_items
        canvas = self.header_canvas
        trails = []
        for shade, core in self._header_trail_palette:
            trails.append((
                canvas.create_polygon(0, 0, 0, 0, 0, 0, 0, 0,
                                      fill=shade, outline="", tags="dyn"),
                canvas.create_polygon(0, 0, 0, 0, 0, 0, 0, 0,
                                      fill=core, outline="", tags="dyn"),
            ))
        sparks = [
            canvas.create_text(0, 0, text="✦", font=(FONT_CJK, 12),
                               fill=self._header_spark_palette[0], tags="dyn")
            for _ in range(7)
        ]
        baseline = canvas.create_line(0, 0, 0, 0, fill=self._header_line_color,
                                      width=2, tags="dyn")
        runner = canvas.create_line(0, 0, 0, 0, fill=CYAN, width=3, tags="dyn")
        self._header_dynamic_items = (trails, sparks, baseline, runner)
        canvas.tag_lower("dyn")
        return self._header_dynamic_items

    def _draw_header_dynamic(self):
        canvas = self.header_canvas
        width = max(320, canvas.winfo_width())
        height = max(110, canvas.winfo_height())
        trails, sparks, baseline, runner = self._ensure_header_dynamic_items()
        clock = self._ui_clock
        for items, speed, offset in zip(trails, (1.0, 0.7, 1.3), (0.0, 2.1, 4.2)):
            x = ((clock * speed * 70 + offset * 150) % (width + 260)) - 130
            canvas.coords(items[0], x, 0, x + 46, 0, x + 46 - 70, height, x - 70, height)
            canvas.coords(items[1], x + 17, 0, x + 26, 0,
                          x + 26 - 70, height, x + 17 - 70, height)
        for index, item in enumerate(sparks):
            x = (index * 97 + 40) % max(1, width - 40) + 20
            y = 16 + (index * 53) % max(1, height - 40)
            level = 0.5 + 0.5 * math.sin(clock * 2 + index * 1.7)
            palette_index = min(8, max(0, int(level * 8)))
            canvas.coords(item, x, y)
            if self._header_spark_levels[index] != palette_index:
                self._header_spark_levels[index] = palette_index
                canvas.itemconfigure(item, fill=self._header_spark_palette[palette_index])
        canvas.coords(baseline, 26, 114, width - 26, 114)
        runner_position = 26 + ((clock * 90) % max(1, width - 90))
        canvas.coords(runner, runner_position, 114, runner_position + 40, 114)

    def _draw_stage_static(self, force=False):
        canvas = self.stage_canvas
        width = canvas.winfo_width()
        height = canvas.winfo_height()
        if width <= 1:
            width = int(canvas.cget("width"))
        if height <= 1:
            height = int(canvas.cget("height"))
        width = max(220, width)
        height = max(160, height)
        mode = self.settings.get("preview_bg", "scene")
        signature = (width, height, mode)
        if not force and signature == self._stage_signature:
            return
        self._stage_signature = signature
        canvas.delete("stat")
        background = {"scene": STAGE_SCENE, "dark": STAGE_DARK, "cream": CREAM}.get(mode, STAGE_SCENE)
        canvas.configure(bg=background)
        self._stage_bg = _hex_to_rgb(background)
        strength = 0.55 if mode == "cream" else 0.34
        self._stage_glow_palette = []
        for color in (PINK, CYAN, PURPLE):
            base = _hex_to_rgb(color)
            self._stage_glow_palette.append([
                _rgb_to_hex(_mix(base, self._stage_bg,
                                 1.0 - strength * (0.2 + layer * 0.17)))
                for layer in range(5)
            ])
        if self._stage_dynamic_items is not None:
            for items, palette in zip(self._stage_dynamic_items, self._stage_glow_palette):
                for item, shade in zip(items, palette):
                    canvas.itemconfigure(item, fill=shade)
        if mode == "cream":
            png = _dotted_background_png(width, height, CREAM, CREAM_DEEP)
            self._stage_background_image = tk.PhotoImage(
                master=canvas, data=base64.b64encode(png), format="png")
            self._stage_background_item = canvas.create_image(
                0, 0, image=self._stage_background_image, anchor="nw", tags="stat")
            if self._stage_dynamic_items is None:
                canvas.tag_lower(self._stage_background_item)
            else:
                canvas.tag_lower(self._stage_background_item, "dyn")
            text_color = INK
        else:
            self._stage_background_image = None
            self._stage_background_item = None
            grid = _rgb_to_hex(_mix(_hex_to_rgb(PURPLE), self._stage_bg, 0.8))
            for x in range(0, width, 28):
                canvas.create_line(x, 0, x, height, fill=grid, tags="stat")
            for y in range(0, height, 28):
                canvas.create_line(0, y, width, y, fill=grid, tags="stat")
            text_color = CREAM
            if mode == "scene":
                horizon = height * 0.66
                canvas.create_line(0, horizon, width, horizon,
                                   fill=_rgb_to_hex(_mix(_hex_to_rgb(CYAN), self._stage_bg, 0.55)),
                                   width=2, tags="stat")
                for index in range(16):
                    angle = math.radians(index * 22.5 + 8)
                    canvas.create_line(
                        width / 2 + math.cos(angle) * width * 0.40,
                        height / 2 + math.sin(angle) * height * 0.42,
                        width / 2 + math.cos(angle) * width * 0.75,
                        height / 2 + math.sin(angle) * height * 0.80,
                        fill=_rgb_to_hex(_mix(_hex_to_rgb(PINK), self._stage_bg, 0.6)),
                        width=2, tags="stat")
        canvas.create_text(12, 10, text="LIVE PREVIEW // 准星静止 · 放大 2×", anchor="nw",
                           font=(FONT_CJK, 9, "bold"), fill=text_color, tags="stat")
        canvas.tag_raise("stat")
        self._refresh_preview()

    def _ensure_stage_dynamic_items(self):
        if self._stage_dynamic_items is not None:
            return self._stage_dynamic_items
        canvas = self.stage_canvas
        self._stage_dynamic_items = [
            [
                canvas.create_oval(0, 0, 0, 0, fill=shade, outline="", tags="dyn")
                for shade in palette
            ]
            for palette in self._stage_glow_palette
        ]
        canvas.tag_lower("dyn")
        if self._stage_background_item is not None:
            canvas.tag_lower(self._stage_background_item, "dyn")
        return self._stage_dynamic_items

    def _draw_stage_dynamic(self):
        canvas = self.stage_canvas
        if self._stage_glow_palette is None:
            return
        width = max(220, canvas.winfo_width())
        height = max(160, canvas.winfo_height())
        scale = width / 428.0
        clock = self._ui_clock
        items = self._ensure_stage_dynamic_items()
        for layer_items, speed_x, speed_y, phase in zip(
                items, (0.9, 1.1, 0.6), (1.3, 0.8, 1.7), (0.0, 2.0, 4.0)):
            cx = width * (0.5 + 0.34 * math.sin(clock * speed_x + phase))
            cy = height * (0.5 + 0.30 * math.cos(clock * speed_y + phase * 1.7))
            for layer, item in enumerate(layer_items):
                radius = (96 - layer * 16) * scale
                canvas.coords(item, cx - radius, cy - radius * 0.8,
                              cx + radius, cy + radius * 0.8)

    def _refresh_preview(self):
        if not hasattr(self, "stage_canvas"):
            return
        canvas = self.stage_canvas
        canvas.delete("crosshair")
        width = canvas.winfo_width()
        height = canvas.winfo_height()
        if width <= 1 or height <= 1:
            return
        settings = self.settings
        prims = build_shape(settings.get("style", "十字"), settings.get("length", 18),
                            settings.get("gap", 7), settings.get("dot", 4),
                            settings.get("thickness", 2))
        render_shape(_CanvasBackend(canvas, self._stage_bg, "crosshair"), prims,
                     _hex_to_rgb(settings.get("color", "#39f2a5")),
                     max(1, int(settings.get("thickness", 2))),
                     max(0, int(settings.get("outline", 2))),
                     max(0, int(settings.get("glow", 0))),
                     int(settings.get("opacity", 100)),
                     width / 2, height / 2, self._preview_scale)
        canvas.tag_raise("crosshair")

    def _schedule_animation(self):
        if self._shutting_down or self._animation_job is not None:
            return
        try:
            if not self.root.winfo_ismapped() or self.root.state() == "iconic":
                return
        except tk.TclError:
            return
        self._animation_job = self.root.after(ANIMATION_INTERVAL_MS, self._animate_ui)

    def _cancel_animation(self):
        if self._animation_job is None:
            return
        try:
            self.root.after_cancel(self._animation_job)
        except tk.TclError:
            pass
        self._animation_job = None

    def _animate_ui(self):
        self._animation_job = None
        if self._shutting_down:
            return
        try:
            if not self.root.winfo_ismapped() or self.root.state() == "iconic":
                return
        except tk.TclError:
            return
        self._ui_clock += ANIMATION_INTERVAL_MS / 1000.0
        try:
            self._draw_header_dynamic()
            self._draw_stage_dynamic()
        except tk.TclError:
            return
        self._animation_job = self.root.after(ANIMATION_INTERVAL_MS, self._animate_ui)

    def run(self):
        self.root.mainloop()


if __name__ == "__main__":
    try:
        App().run()
    except tk.TclError as exc:
        messagebox.showerror("Crosshair-M4", f"无法启动图形界面：{exc}")



