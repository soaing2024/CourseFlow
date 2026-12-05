"""Shell integration: file dialogs, clipboard, tray, hotkeys, notifications.

All of it is plain ``ctypes`` against ``comdlg32`` / ``shell32`` / ``user32``.
No COM objects are created by hand, so there is no vtable to get wrong: the
classic dialogs are function calls, and the tray is three ``Shell_NotifyIcon``
calls plus a hidden message window.
"""

from __future__ import annotations

import ctypes
import os
import sys
from ctypes import POINTER, WINFUNCTYPE, byref, c_int, c_uint, c_void_p, c_wchar_p, sizeof
from ctypes import wintypes
from typing import Callable, Iterable, Sequence

from . import _win32 as w32
from ._win32 import HWND, RECT, gdi32, kernel32, user32

comdlg32 = ctypes.WinDLL("comdlg32", use_last_error=True)
shell32 = ctypes.WinDLL("shell32", use_last_error=True)

LRESULT = ctypes.c_ssize_t
HANDLE = wintypes.HANDLE

HWND_MESSAGE = wintypes.HWND(-3)
WM_APP = 0x8000
WM_COMMAND = 0x0111
WM_LBUTTONUP = 0x0202
WM_RBUTTONUP = 0x0205
WM_LBUTTONDBLCLK = 0x0203
WM_NULL = 0x0000
WM_CLOSE = 0x0010

# ---------------------------------------------------------------- prototypes
_OpenFileNameW = getattr(comdlg32, "GetOpenFileNameW")
_OpenFileNameW.restype = wintypes.BOOL
_SaveFileNameW = getattr(comdlg32, "GetSaveFileNameW")
_SaveFileNameW.restype = wintypes.BOOL

SHBrowseForFolderW = getattr(shell32, "SHBrowseForFolderW")
SHBrowseForFolderW.restype = c_void_p
SHGetPathFromIDListW = getattr(shell32, "SHGetPathFromIDListW")
SHGetPathFromIDListW.restype = wintypes.BOOL
Shell_NotifyIconW = getattr(shell32, "Shell_NotifyIconW")
Shell_NotifyIconW.restype = wintypes.BOOL

CreatePopupMenu = getattr(user32, "CreatePopupMenu")
CreatePopupMenu.restype = HANDLE
AppendMenuW = getattr(user32, "AppendMenuW")
AppendMenuW.restype = wintypes.BOOL
DestroyMenu = getattr(user32, "DestroyMenu")
TrackPopupMenu = getattr(user32, "TrackPopupMenu")
TrackPopupMenu.restype = wintypes.BOOL
GetCursorPos = getattr(user32, "GetCursorPos")
GetCursorPos.restype = wintypes.BOOL
RegisterHotKey = getattr(user32, "RegisterHotKey")
RegisterHotKey.restype = wintypes.BOOL
UnregisterHotKey = getattr(user32, "UnregisterHotKey")
UnregisterHotKey.restype = wintypes.BOOL
RegisterWindowMessageW = getattr(user32, "RegisterWindowMessageW")
RegisterWindowMessageW.restype = c_uint
GetDC = getattr(user32, "GetDC")
GetDC.restype = HANDLE
ReleaseDC = getattr(user32, "ReleaseDC")
CreateDIBSection = getattr(gdi32, "CreateDIBSection")
CreateDIBSection.restype = HANDLE
CreateBitmap = getattr(gdi32, "CreateBitmap")
CreateBitmap.restype = HANDLE
CreateIconIndirect = getattr(user32, "CreateIconIndirect")
CreateIconIndirect.restype = HANDLE
DestroyIcon = getattr(user32, "DestroyIcon")
LoadIconW = getattr(user32, "LoadIconW")
LoadIconW.restype = HANDLE
CreateMutexW = getattr(kernel32, "CreateMutexW")
CreateMutexW.restype = HANDLE
GetLastError = kernel32.GetLastError
GlobalAlloc = getattr(kernel32, "GlobalAlloc")
GlobalAlloc.restype = HANDLE
GlobalLock = getattr(kernel32, "GlobalLock")
GlobalLock.restype = c_void_p
GlobalUnlock = getattr(kernel32, "GlobalUnlock")
GlobalFree = getattr(kernel32, "GlobalFree")
SetForegroundWindow = getattr(user32, "SetForegroundWindow")
PostMessageW = getattr(user32, "PostMessageW")
Sleep = getattr(kernel32, "Sleep")

GMEM_MOVEABLE = 0x0002
CF_UNICODETEXT = 13
ERROR_ALREADY_EXISTS = 183
IDI_APPLICATION = 32512
DIB_RGB_COLORS = 0
HWND_BROADCAST = wintypes.HWND(0xFFFF)

# ---------------------------------------------------------------- structures
LPARAM = ctypes.c_ssize_t


class OPENFILENAMEW(ctypes.Structure):
    _fields_ = [
        ("lStructSize", wintypes.DWORD),
        ("hwndOwner", HWND),
        ("hInstance", HANDLE),
        ("lpstrFilter", wintypes.LPCWSTR),
        ("lpstrCustomFilter", wintypes.LPWSTR),
        ("nMaxCustFilter", wintypes.DWORD),
        ("nFilterIndex", wintypes.DWORD),
        ("lpstrFile", wintypes.LPWSTR),
        ("nMaxFile", wintypes.DWORD),
        ("lpstrFileTitle", wintypes.LPWSTR),
        ("nMaxFileTitle", wintypes.DWORD),
        ("lpstrInitialDir", wintypes.LPCWSTR),
        ("lpstrTitle", wintypes.LPCWSTR),
        ("Flags", wintypes.DWORD),
        ("nFileOffset", wintypes.WORD),
        ("nFileExtension", wintypes.WORD),
        ("lpstrDefExt", wintypes.LPCWSTR),
        ("lCustData", LPARAM),
        ("lpfnHook", c_void_p),
        ("lpTemplateName", wintypes.LPCWSTR),
        ("pvReserved", c_void_p),
        ("dwReserved", wintypes.DWORD),
        ("FlagsEx", wintypes.DWORD),
    ]


OFN_OVERWRITEPROMPT = 0x00000002
OFN_HIDEREADONLY = 0x00000004
OFN_NOCHANGEDIR = 0x00000008
OFN_ALLOWMULTISELECT = 0x00000200
OFN_PATHMUSTEXIST = 0x00000800
OFN_FILEMUSTEXIST = 0x00001000
OFN_EXPLORER = 0x00080000


class BROWSEINFOW(ctypes.Structure):
    _fields_ = [
        ("hwndOwner", HWND),
        ("pidlRoot", c_void_p),
        ("pszDisplayName", wintypes.LPWSTR),
        ("lpszTitle", wintypes.LPCWSTR),
        ("ulFlags", c_uint),
        ("lpfn", c_void_p),
        ("lParam", LPARAM),
        ("iImage", c_int),
    ]


BIF_RETURNONLYFSDIRS = 0x00000001
BIF_NEWDIALOGSTYLE = 0x00000040


class NOTIFYICONDATAW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("hWnd", HWND),
        ("uID", c_uint),
        ("uFlags", c_uint),
        ("uCallbackMessage", c_uint),
        ("hIcon", HANDLE),
        ("szTip", wintypes.WCHAR * 128),
        ("dwState", wintypes.DWORD),
        ("dwStateMask", wintypes.DWORD),
        ("szInfo", wintypes.WCHAR * 256),
        ("uVersion", c_uint),
        ("szInfoTitle", wintypes.WCHAR * 64),
        ("dwInfoFlags", wintypes.DWORD),
        ("guidItem", wintypes.BYTE * 16),
        ("hBalloonIcon", HANDLE),
    ]
NIM_ADD = 0
NIM_MODIFY = 1
NIM_DELETE = 2
NIF_MESSAGE = 0x00000001
NIF_ICON = 0x00000002
NIF_TIP = 0x00000004
NIF_INFO = 0x00000010
NIIF_INFO = 0x00000001
NIIF_USER = 0x00000004

MF_STRING = 0x00000000
MF_SEPARATOR = 0x00000800
TPM_LEFTALIGN = 0x0000
TPM_BOTTOMALIGN = 0x0000
TPM_RETURNCMD = 0x0100
TPM_RIGHTBUTTON = 0x0002


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD),
        ("biWidth", ctypes.c_long),
        ("biHeight", ctypes.c_long),
        ("biPlanes", wintypes.WORD),
        ("biBitCount", wintypes.WORD),
        ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD),
        ("biXPelsPerMeter", ctypes.c_long),
        ("biYPelsPerMeter", ctypes.c_long),
        ("biClrUsed", wintypes.DWORD),
        ("biClrImportant", wintypes.DWORD),
    ]


class BITMAPINFO(ctypes.Structure):
    _fields_ = [("bmiHeader", BITMAPINFOHEADER), ("bmiColors", wintypes.DWORD * 3)]


class ICONINFO(ctypes.Structure):
    _fields_ = [
        ("fIcon", wintypes.BOOL),
        ("xHotspot", wintypes.DWORD),
        ("yHotspot", wintypes.DWORD),
        ("hbmMask", HANDLE),
        ("hbmColor", HANDLE),
    ]


# ctypes defaults restype to c_int, which silently truncates every HANDLE on
# 64-bit.  Declare signatures explicitly for everything that returns a pointer
# or takes a string.
def _declare_signatures() -> None:
    sig = [
        (user32.OpenClipboard, wintypes.BOOL, [HWND]),
        (user32.CloseClipboard, wintypes.BOOL, []),
        (user32.EmptyClipboard, wintypes.BOOL, []),
        (user32.GetClipboardData, HANDLE, [c_uint]),
        (user32.SetClipboardData, HANDLE, [c_uint, HANDLE]),
        (AppendMenuW, wintypes.BOOL, [HANDLE, c_uint, ctypes.c_size_t, wintypes.LPCWSTR]),
        (TrackPopupMenu, wintypes.BOOL, [HANDLE, c_uint, c_int, c_int, c_int, HWND, c_void_p]),
        (DestroyMenu, wintypes.BOOL, [HANDLE]),
        (GetCursorPos, wintypes.BOOL, [POINTER(wintypes.POINT)]),
        (RegisterHotKey, wintypes.BOOL, [HWND, c_int, c_uint, c_uint]),
        (UnregisterHotKey, wintypes.BOOL, [HWND, c_int]),
        (RegisterWindowMessageW, c_uint, [wintypes.LPCWSTR]),
        (GetDC, HANDLE, [HWND]),
        (ReleaseDC, c_int, [HWND, HANDLE]),
        (CreateDIBSection, HANDLE, [HANDLE, c_void_p, c_uint, POINTER(c_void_p), HANDLE, wintypes.DWORD]),
        (CreateBitmap, HANDLE, [c_int, c_int, c_uint, c_uint, c_void_p]),
        (CreateIconIndirect, HANDLE, [POINTER(ICONINFO)]),
        (DestroyIcon, wintypes.BOOL, [HANDLE]),
        (LoadIconW, HANDLE, [HANDLE, c_void_p]),
        (CreateMutexW, HANDLE, [c_void_p, wintypes.BOOL, wintypes.LPCWSTR]),
        (GlobalAlloc, HANDLE, [c_uint, ctypes.c_size_t]),
        (GlobalLock, c_void_p, [HANDLE]),
        (GlobalUnlock, wintypes.BOOL, [HANDLE]),
        (GlobalFree, HANDLE, [HANDLE]),
        (SetForegroundWindow, wintypes.BOOL, [HWND]),
        (PostMessageW, wintypes.BOOL, [HWND, c_uint, ctypes.c_size_t, ctypes.c_ssize_t]),
        (Sleep, None, [wintypes.DWORD]),
        (Shell_NotifyIconW, wintypes.BOOL, [wintypes.DWORD, POINTER(NOTIFYICONDATAW)]),
        (SHBrowseForFolderW, c_void_p, [POINTER(BROWSEINFOW)]),
        (SHGetPathFromIDListW, wintypes.BOOL, [c_void_p, wintypes.LPWSTR]),
        (_OpenFileNameW, wintypes.BOOL, [POINTER(OPENFILENAMEW)]),
        (_SaveFileNameW, wintypes.BOOL, [POINTER(OPENFILENAMEW)]),
    ]
    for fn, restype, argtypes in sig:
        fn.restype = restype
        fn.argtypes = argtypes


_declare_signatures()


# ------------------------------------------------------------------ clipboard
def get_clipboard_text() -> str:
    """Read Unicode text from the system clipboard ("" when unavailable)."""
    for _ in range(8):
        if user32.OpenClipboard(None):
            break
        Sleep(10)
    else:
        return ""
    try:
        handle = user32.GetClipboardData(CF_UNICODETEXT)
        if not handle:
            return ""
        ptr = GlobalLock(handle)
        if not ptr:
            return ""
        try:
            return ctypes.wstring_at(ptr)
        finally:
            GlobalUnlock(handle)
    finally:
        user32.CloseClipboard()


def set_clipboard_text(text: str) -> bool:
    """Replace the clipboard with ``text``."""
    for _ in range(8):
        if user32.OpenClipboard(None):
            break
        Sleep(10)
    else:
        return False
    try:
        user32.EmptyClipboard()
        size = (len(text) + 1) * sizeof(ctypes.c_wchar)
        handle = GlobalAlloc(GMEM_MOVEABLE, size)
        if not handle:
            return False
        ptr = GlobalLock(handle)
        if not ptr:
            GlobalFree(handle)
            return False
        ctypes.memmove(c_void_p(ptr), ctypes.cast(c_wchar_p(text), c_void_p), size)
        GlobalUnlock(handle)
        if not user32.SetClipboardData(CF_UNICODETEXT, handle):
            GlobalFree(handle)
            return False
        return True  # clipboard owns the memory now
    finally:
        user32.CloseClipboard()


# --------------------------------------------------------------- file dialogs
def _filter_string(filters: Sequence[tuple[str, str]] | None) -> str:
    if not filters:
        return "所有文件\0*.*\0\0"
    parts = []
    for label, pattern in filters:
        parts.append(f"{label}\0{pattern}")
    return "\0".join(parts) + "\0\0"


def open_file(
    filters: Sequence[tuple[str, str]] | None = None,
    *,
    multiple: bool = False,
    initial: str = "",
    title: str = "打开文件",
    owner: int = 0,
) -> list[str]:
    """Show the system open dialog.  Returns ``[]`` when the user cancels."""
    buffer = ctypes.create_unicode_buffer(65536)
    ofn = OPENFILENAMEW()
    ofn.lStructSize = sizeof(OPENFILENAMEW)
    ofn.hwndOwner = owner or None
    ofn.lpstrFilter = _filter_string(filters)
    ofn.lpstrFile = ctypes.cast(buffer, wintypes.LPWSTR)
    ofn.nMaxFile = len(buffer)
    ofn.lpstrTitle = title
    if initial:
        ofn.lpstrInitialDir = initial
    flags = OFN_EXPLORER | OFN_FILEMUSTEXIST | OFN_PATHMUSTEXIST | OFN_NOCHANGEDIR
    if multiple:
        flags |= OFN_ALLOWMULTISELECT
    ofn.Flags = flags

    if not _OpenFileNameW(byref(ofn)):
        return []
    return _split_multi(buffer, multiple)


def save_file(
    filters: Sequence[tuple[str, str]] | None = None,
    *,
    default_name: str = "",
    initial: str = "",
    title: str = "保存文件",
    default_ext: str = "",
    owner: int = 0,
) -> str | None:
    buffer = ctypes.create_unicode_buffer(65536)
    if default_name:
        buffer.value = default_name
    ofn = OPENFILENAMEW()
    ofn.lStructSize = sizeof(OPENFILENAMEW)
    ofn.hwndOwner = owner or None
    ofn.lpstrFilter = _filter_string(filters)
    ofn.lpstrFile = ctypes.cast(buffer, wintypes.LPWSTR)
    ofn.nMaxFile = len(buffer)
    ofn.lpstrTitle = title
    if initial:
        ofn.lpstrInitialDir = initial
    if default_ext:
        ofn.lpstrDefExt = default_ext.lstrip(".")
    ofn.Flags = OFN_EXPLORER | OFN_PATHMUSTEXIST | OFN_OVERWRITEPROMPT | OFN_NOCHANGEDIR

    if not _SaveFileNameW(byref(ofn)):
        return None
    return buffer.value or None


def pick_folder(
    *,
    initial: str = "",
    title: str = "选择文件夹",
    owner: int = 0,
) -> str | None:
    """Classic folder picker (``SHBrowseForFolder``): works on every build."""
    display = ctypes.create_unicode_buffer(260)
    info = BROWSEINFOW()
    info.hwndOwner = owner or None
    info.pszDisplayName = ctypes.cast(display, wintypes.LPWSTR)
    info.lpszTitle = title
    info.ulFlags = BIF_RETURNONLYFSDIRS | BIF_NEWDIALOGSTYLE
    pidl = SHBrowseForFolderW(byref(info))
    if not pidl:
        return None
    try:
        path = ctypes.create_unicode_buffer(1024)
        if SHGetPathFromIDListW(pidl, path):
            return path.value or None
        return None
    finally:
        ctypes.windll.ole32.CoTaskMemFree(c_void_p(pidl))


def _split_multi(buffer, multiple: bool) -> list[str]:
    raw = buffer[:]
    # Single selection arrives as one NUL-terminated path.
    if not multiple or "\0" not in raw[1:].rstrip("\0"):
        first = raw.split("\0", 1)[0]
        return [first] if first else []
    parts = [p for p in raw.split("\0") if p]
    if len(parts) <= 1:
        return parts
    folder = parts[0]
    return [folder + "\\" + name for name in parts[1:]]


# ------------------------------------------------------------ message window
_HIDDEN_CLASS = "LumoMessageWindow"


class MessageWindow:
    """A hidden window used for tray callbacks, hotkeys and broadcasts."""

    _count = 0
    _instances: list["MessageWindow"] = []

    def __init__(self) -> None:
        MessageWindow._count += 1
        self._class = f"{_HIDDEN_CLASS}{MessageWindow._count}"
        self._handlers: dict[int, Callable[[int, int], None]] = {}
        self._wndproc_ref = w32._WNDPROC(self._wndproc)
        self._hinstance = w32.GetModuleHandleW(None)

        wc = w32.WNDCLASSEXW()
        wc.cbSize = sizeof(w32.WNDCLASSEXW)
        wc.lpfnWndProc = self._wndproc_ref
        wc.hInstance = self._hinstance
        wc.lpszClassName = self._class
        if not w32.RegisterClassExW(byref(wc)):
            raise OSError(f"RegisterClassExW failed: {ctypes.get_last_error()}")

        self.hwnd = w32.CreateWindowExW(
            0, self._class, "", 0, 0, 0, 0, 0, HWND_MESSAGE, None, self._hinstance, None
        )
        if not self.hwnd:
            raise OSError("message-only window creation failed")
        MessageWindow._instances.append(self)

    def hook(self, message: int, fn: Callable[[int, int], None]) -> None:
        self._handlers[message] = fn

    def _wndproc(self, hwnd, msg, wparam, lparam):
        fn = self._handlers.get(msg)
        if fn is not None:
            try:
                fn(wparam, lparam)
            except Exception:  # pragma: no cover
                import traceback

                traceback.print_exc()
            return 0
        return w32.DefWindowProcW(hwnd, msg, wparam, lparam)

    def close(self) -> None:
        if self.hwnd:
            w32.DestroyWindow(self.hwnd)
            self.hwnd = 0


# ---------------------------------------------------------------------- tray
WM_TRAY = WM_APP + 10
MENU_BASE = 4000


def make_icon(rgb: tuple[int, int, int] = (94, 234, 212), size: int = 32) -> int:
    """Draw a rounded square icon in ``rgb`` and return an HICON."""
    bmi = BITMAPINFO()
    header = bmi.bmiHeader
    header.biSize = sizeof(BITMAPINFOHEADER)
    header.biWidth = size
    header.biHeight = -size  # top-down
    header.biPlanes = 1
    header.biBitCount = 32
    header.biCompression = 0  # BI_RGB

    bits = c_void_p()
    hdc = GetDC(None)
    bitmap = CreateDIBSection(hdc, byref(bmi), DIB_RGB_COLORS, byref(bits), None, 0)
    ReleaseDC(None, hdc)
    if not bitmap or not bits:
        return 0

    r, g, b = rgb
    radius = size * 0.30
    pixels = (ctypes.c_ubyte * (size * size * 4)).from_address(bits.value)
    for y in range(size):
        for x in range(size):
            # distance to the nearest rounded-rect edge
            dx = max(radius - x, x - (size - 1 - radius), 0)
            dy = max(radius - y, y - (size - 1 - radius), 0)
            dist = (dx * dx + dy * dy) ** 0.5
            alpha = 255 if dist <= radius - 0.5 else 0
            if 0 < radius - dist < 1.2:  # cheap anti-alias on the rim
                alpha = int(255 * max(0.0, min(1.0, radius - dist)))
            i = (y * size + x) * 4
            pixels[i + 0] = b
            pixels[i + 1] = g
            pixels[i + 2] = r
            pixels[i + 3] = alpha

    mask = CreateBitmap(size, size, 1, 1, None)
    info = ICONINFO(1, 0, 0, mask, bitmap)
    icon = CreateIconIndirect(byref(info))
    if mask:
        gdi32.DeleteObject(mask)
    if bitmap:
        gdi32.DeleteObject(bitmap)
    return icon


def icon_from_rgba(rgba: bytes, width: int, height: int) -> int:
    """Turn raw RGBA pixels into an HICON."""
    bmi = BITMAPINFO()
    header = bmi.bmiHeader
    header.biSize = sizeof(BITMAPINFOHEADER)
    header.biWidth = width
    header.biHeight = -height  # top-down, same order as PNG
    header.biPlanes = 1
    header.biBitCount = 32
    header.biCompression = 0

    bits = c_void_p()
    hdc = GetDC(None)
    bitmap = CreateDIBSection(hdc, byref(bmi), DIB_RGB_COLORS, byref(bits), None, 0)
    ReleaseDC(None, hdc)
    if not bitmap or not bits:
        return 0

    # 32bpp DIBs are BGRA; reorder with slices so big icons stay fast.
    pixel_count = width * height * 4
    bgra = bytearray(rgba[:pixel_count].ljust(pixel_count, b"\0"))
    bgra[0::4], bgra[2::4] = bgra[2::4], bgra[0::4]
    ctypes.memmove(c_void_p(bits.value), bytes(bgra), pixel_count)

    mask = CreateBitmap(width, height, 1, 1, None)
    info = ICONINFO(1, 0, 0, mask, bitmap)
    icon = CreateIconIndirect(byref(info))
    if mask:
        gdi32.DeleteObject(mask)
    if bitmap:
        gdi32.DeleteObject(bitmap)
    return icon


def icon_from_file(path: str, size: int = 0) -> int:
    """Load an .ico or .png into an HICON (0 on failure).

    ``size`` centre-crops and scales to a square, which is what tray icons and
    title bars want.
    """
    if not path or not os.path.isfile(path):
        return 0
    if path.lower().endswith(".ico"):
        handle = w32.load_icon_file(path, size)
        if handle:
            return handle
    try:
        from . import _image

        width, height, rgba = _image.load_png(path, size or 0)
        return icon_from_rgba(rgba, width, height)
    except Exception:
        return 0


class Tray:
    """A notification-area icon with a right-click menu and balloon tips."""

    def __init__(
        self,
        tooltip: str = "Lumo",
        icon_rgb: tuple[int, int, int] = (94, 234, 212),
        window: MessageWindow | None = None,
        icon_path: str | None = None,
    ) -> None:
        self._window = window or MessageWindow()
        self._owns_window = window is None
        self._icon = (icon_from_file(icon_path, 32) if icon_path else 0) \
            or make_icon(icon_rgb) or LoadIconW(None, c_void_p(IDI_APPLICATION))
        self._owns_icon = bool(self._icon)
        self._items: list[tuple[str, Callable[[], None] | None]] = []
        self._default: Callable[[], None] | None = None
        self.tooltip = tooltip
        self._added = False
        self._window.hook(WM_TRAY, self._on_message)
        self._add()

    # -- notifications --------------------------------------------------
    def _data(self) -> NOTIFYICONDATAW:
        nid = NOTIFYICONDATAW()
        nid.cbSize = sizeof(NOTIFYICONDATAW)
        nid.hWnd = self._window.hwnd
        nid.uID = 1
        nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
        nid.uCallbackMessage = WM_TRAY
        nid.hIcon = self._icon
        nid.szTip = self.tooltip[:127]
        return nid

    def _add(self) -> bool:
        self._added = bool(Shell_NotifyIconW(NIM_ADD, byref(self._data())))
        return self._added

    def menu(self, items: Iterable[tuple[str, Callable[[], None] | None]]) -> "Tray":
        """``items`` is (label, callback); a label of ``"-"`` draws a separator."""
        self._items = list(items)
        return self

    def on_activate(self, fn: Callable[[], None]) -> "Tray":
        """Called on double-click."""
        self._default = fn
        return self

    def notify(self, title: str, message: str) -> bool:
        """Balloon/toast notification through the tray icon.

        ``NIIF_USER`` with a custom balloon icon is only honoured on some
        builds; plain ``NIIF_INFO`` works everywhere, so try it first.
        """
        for flags, with_icon in ((NIIF_INFO, False), (NIIF_USER, True)):
            nid = self._data()
            nid.uFlags = NIF_INFO | NIF_ICON | NIF_TIP | NIF_MESSAGE
            nid.szInfo = message[:255]
            nid.szInfoTitle = title[:63]
            nid.dwInfoFlags = flags
            if with_icon:
                nid.hBalloonIcon = self._icon
            if Shell_NotifyIconW(NIM_MODIFY, byref(nid)):
                return True
        return False

    def set_tooltip(self, text: str) -> None:
        self.tooltip = text
        if self._added:
            Shell_NotifyIconW(NIM_MODIFY, byref(self._data()))

    def remove(self) -> None:
        if self._added:
            Shell_NotifyIconW(NIM_DELETE, byref(self._data()))
            self._added = False

    # -- internals ------------------------------------------------------
    def _on_message(self, wparam, lparam) -> None:
        event = int(lparam) & 0xFFFF
        if event in (WM_RBUTTONUP, WM_LBUTTONUP):
            self._show_menu()
        elif event == WM_LBUTTONDBLCLK:
            if self._default:
                self._default()

    def _show_menu(self) -> None:
        if not self._items:
            if self._default:
                self._default()
            return
        menu = CreatePopupMenu()
        for index, (label, _fn) in enumerate(self._items):
            if label == "-":
                AppendMenuW(menu, MF_SEPARATOR, 0, None)
            else:
                AppendMenuW(menu, MF_STRING, MENU_BASE + index, label)
        point = wintypes.POINT()
        GetCursorPos(byref(point))
        # Required dance: foreground the owner so the menu dismisses properly.
        SetForegroundWindow(self._window.hwnd)
        chosen = TrackPopupMenu(
            menu, TPM_RETURNCMD | TPM_RIGHTBUTTON | TPM_LEFTALIGN | TPM_BOTTOMALIGN,
            point.x, point.y, 0, self._window.hwnd, None,
        )
        PostMessageW(self._window.hwnd, WM_NULL, 0, 0)
        DestroyMenu(menu)
        if chosen:
            index = int(chosen) - MENU_BASE
            if 0 <= index < len(self._items):
                fn = self._items[index][1]
                if fn:
                    fn()

    def close(self) -> None:
        self.remove()
        if self._owns_icon and self._icon:
            DestroyIcon(self._icon)
            self._icon = 0
        if self._owns_window:
            self._window.close()


# ------------------------------------------------------------------- hotkeys
MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008
WM_HOTKEY = 0x0312

_VK_NAMES = {
    "backspace": 0x08, "tab": 0x09, "enter": 0x0D, "return": 0x0D,
    "esc": 0x1B, "escape": 0x1B, "space": 0x20, "spacebar": 0x20,
    "pageup": 0x21, "pagedown": 0x22, "end": 0x23, "home": 0x24,
    "left": 0x25, "up": 0x26, "right": 0x27, "down": 0x28,
    "insert": 0x2D, "delete": 0x2E, "del": 0x2E,
    "printscreen": 0x2C, "pause": 0x13, "capslock": 0x14,
    "`": 0xC0, "-": 0xBD, "=": 0xBB, "[": 0xDB, "]": 0xDD,
    "\\": 0xDC, ";": 0xBA, "'": 0xDE, ",": 0xBC, ".": 0xBE, "/": 0xBF,
}


def parse_hotkey(spec: str) -> tuple[int, int]:
    """``"Ctrl+Shift+A"`` -> ``(modifiers, virtual_key)``."""
    mods = 0
    key = ""
    for part in str(spec).replace(" ", "").split("+"):
        if not part:
            continue
        low = part.lower()
        if low in ("ctrl", "control"):
            mods |= MOD_CONTROL
        elif low == "shift":
            mods |= MOD_SHIFT
        elif low in ("alt", "menu"):
            mods |= MOD_ALT
        elif low in ("win", "super", "meta", "cmd"):
            mods |= MOD_WIN
        else:
            key = low
    if not key:
        raise ValueError(f"快捷键缺少主键：{spec!r}")
    if len(key) == 1 and (key.isalnum() or not key.isascii()):
        vk = ord(key.upper())
    elif key.startswith("f") and key[1:].isdigit() and 1 <= int(key[1:]) <= 24:
        vk = 0x70 + int(key[1:]) - 1
    elif key in _VK_NAMES:
        vk = _VK_NAMES[key]
    else:
        raise ValueError(f"不认识的按键：{part!r}（在 {spec!r} 中）")
    return mods, vk


# ------------------------------------------------------------ single instance
class SingleInstance:
    """Named-mutex guard; the second process learns it is the second."""

    def __init__(self, name: str) -> None:
        safe = "".join(ch if ch.isalnum() or ch in "-_." else "_" for ch in name) or "Lumo"
        self.name = safe
        self._handle = CreateMutexW(None, False, f"Local\\Lumo.{safe}")
        self.is_first = GetLastError() != ERROR_ALREADY_EXISTS
        self.activate_message = RegisterWindowMessageW(f"LumoActivate.{safe}")

    def signal_running_instance(self) -> bool:
        """Ask the already-running copy to come to the front."""
        return bool(PostMessageW(HWND_BROADCAST, self.activate_message, 0, 0))

    def close(self) -> None:
        if self._handle:
            kernel32.CloseHandle(self._handle)
            self._handle = 0


__all__ = [
    "get_clipboard_text", "set_clipboard_text",
    "open_file", "save_file", "pick_folder",
    "MessageWindow", "Tray", "make_icon",
    "parse_hotkey", "RegisterHotKey", "UnregisterHotKey", "WM_HOTKEY",
    "SingleInstance", "MOD_ALT", "MOD_CONTROL", "MOD_SHIFT", "MOD_WIN",
]
