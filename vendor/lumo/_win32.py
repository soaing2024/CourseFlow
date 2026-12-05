"""Win32 window layer: frameless windows that keep every native behaviour.

Lumo draws its own title bar, yet still wants Aero-Snap, native resize, drop
shadow, rounded corners and the OS maximise animation.  The recipe is the one
WinUI itself uses: keep ``WS_OVERLAPPEDWINDOW`` (so the frame still exists as
far as the window manager is concerned) and collapse the non-client area to
zero in ``WM_NCCALCSIZE``.  The frame becomes invisible but stays functional.
"""

from __future__ import annotations

import ctypes
import sys
from ctypes import POINTER, WINFUNCTYPE, byref, c_int, c_uint, c_ulong, c_void_p, c_wchar_p, sizeof
from ctypes import wintypes
from typing import Callable

user32 = ctypes.WinDLL("user32", use_last_error=True)
gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
dwmapi = ctypes.WinDLL("dwmapi", use_last_error=True)
shcore = ctypes.WinDLL("shcore", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

LRESULT = ctypes.c_ssize_t
HANDLE = wintypes.HANDLE
HWND = wintypes.HWND

# ---------------------------------------------------------------- constants
WM_DESTROY = 0x0002
WM_SIZE = 0x0005
SIZE_RESTORED = 0
SIZE_MINIMIZED = 1
SIZE_MAXIMIZED = 2
WM_PAINT = 0x000F
WM_CLOSE = 0x0010
WM_ERASEBKGND = 0x0014
WM_GETMINMAXINFO = 0x0024
WM_NCCALCSIZE = 0x0083
WM_NCHITTEST = 0x0084
WM_DPICHANGED = 0x02E0
WM_APP = 0x8000
WM_NCLBUTTONDOWN = 0x00A1
WM_NCLBUTTONDBLCLK = 0x00A3
WM_SYSCOMMAND = 0x0112
SC_RESTORE = 0xF120
SC_MINIMIZE = 0xF020
SC_MAXIMIZE = 0xF030
SC_MOVE = 0xF010
SC_SIZE = 0xF000
WM_ENTERSIZEMOVE = 0x0231
WM_EXITSIZEMOVE = 0x0232
WM_SETTINGCHANGE = 0x001A
WM_ACTIVATE = 0x0006
WM_SHOWWINDOW = 0x0018
WM_MOVE = 0x0003
WM_TIMER = 0x0113

SW_HIDE = 0
SW_SHOW = 5
SW_SHOWNORMAL = 1
SW_MINIMIZE = 6
SW_MAXIMIZE = 3
SW_RESTORE = 9
SWP_FRAMECHANGED = 0x0020
SWP_NOMOVE = 0x0002
SWP_NOSIZE = 0x0001
SWP_NOZORDER = 0x0004
SWP_NOACTIVATE = 0x0010
SWP_SHOWWINDOW = 0x0040
HWND_TOPMOST = wintypes.HWND(-1)
HWND_NOTOPMOST = wintypes.HWND(-2)

WS_OVERLAPPED = 0x00000000
WS_CAPTION = 0x00C00000
WS_SYSMENU = 0x00080000
WS_THICKFRAME = 0x00040000
WS_MINIMIZEBOX = 0x00020000
WS_MAXIMIZEBOX = 0x00010000
WS_OVERLAPPEDWINDOW = WS_OVERLAPPED | WS_CAPTION | WS_SYSMENU | WS_THICKFRAME | WS_MINIMIZEBOX | WS_MAXIMIZEBOX
WS_POPUP = 0x80000000
WS_VISIBLE = 0x10000000
WS_CLIPCHILDREN = 0x02000000

WS_EX_APPWINDOW = 0x00040000
WS_EX_NOREDIRECTIONBITMAP = 0x00200000
WS_EX_LAYERED = 0x00080000
WS_EX_TOPMOST = 0x00000008
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_TRANSPARENT = 0x00000020

LWA_COLORKEY = 0x00000001
LWA_ALPHA = 0x00000002

WM_SETICON = 0x0080
ICON_SMALL = 0
ICON_BIG = 1
IMAGE_ICON = 1
LR_LOADFROMFILE = 0x00000010
LR_DEFAULTSIZE = 0x00000040

WINDING = 2
CREATE_RECT_RGN = 1

CS_HREDRAW = 0x0002
CS_VREDRAW = 0x0001
CS_DBLCLKS = 0x0008
IDC_ARROW = 32512

HTCLIENT = 1
HTCAPTION = 2
HTLEFT = 10
HTRIGHT = 11
HTTOP = 12
HTTOPLEFT = 13
HTTOPRIGHT = 14
HTBOTTOM = 15
HTBOTTOMLEFT = 16
HTBOTTOMRIGHT = 17

SW_MINIMIZE_FLAG = True

GWL_STYLE = -16
GWL_EXSTYLE = -20

DIALOG_CONTROL = 0
MONITOR_DEFAULTTOPRIMARY = 1
MONITOR_DEFAULTTONEAREST = 2

DWMWA_NCRENDERING_POLICY = 2
DWMWA_USE_IMMERSIVE_DARK_MODE = 20
DWMWA_WINDOW_CORNER_PREFERENCE = 33
DWMWA_BORDER_COLOR = 34
DWMWA_CAPTION_COLOR = 35
DWMWA_TEXT_COLOR = 36
DWMWA_SYSTEMBACKDROP_TYPE = 38

DWMWCP_DEFAULT = 0
DWMWCP_DONOTROUND = 1
DWMWCP_ROUND = 2
DWMWCP_ROUNDSMALL = 3

DWMSBT_AUTO = 0
DWMSBT_NONE = 1
DWMSBT_MAINWINDOW = 2       # Mica
DWMSBT_TRANSIENTWINDOW = 3  # Acrylic
DWMSBT_TABBEDWINDOW = 4     # Mica Alt

DWMNCRP_USEWINDOWSTYLE = 0
DWMNCRP_DISABLED = 1
DWMNCRP_ENABLED = 2

CPI_IGNORE = 0
CPI_CENTER = 1


class MSG(ctypes.Structure):
    _fields_ = [
        ("hwnd", HWND),
        ("message", c_uint),
        ("wParam", ctypes.c_size_t),
        ("lParam", LRESULT),
        ("time", wintypes.DWORD),
        ("pt", wintypes.POINT),
        ("lPrivate", wintypes.DWORD),
    ]


class WNDCLASSEXW(ctypes.Structure):
    _fields_ = [
        ("cbSize", c_uint),
        ("style", c_uint),
        ("lpfnWndProc", WINFUNCTYPE(LRESULT, HWND, c_uint, ctypes.c_size_t, LRESULT)),
        ("cbClsExtra", c_int),
        ("cbWndExtra", c_int),
        ("hInstance", HANDLE),
        ("hIcon", HANDLE),
        ("hCursor", HANDLE),
        ("hbrBackground", HANDLE),
        ("lpszMenuName", c_wchar_p),
        ("lpszClassName", c_wchar_p),
        ("hIconSm", HANDLE),
    ]


class RECT(ctypes.Structure):
    _fields_ = [
        ("left", ctypes.c_long),
        ("top", ctypes.c_long),
        ("right", ctypes.c_long),
        ("bottom", ctypes.c_long),
    ]


class NCCALCSIZE_PARAMS(ctypes.Structure):
    _fields_ = [
        ("rgrc", RECT * 3),
        ("lppos", c_void_p),
    ]


class MONITORINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("rcMonitor", RECT),
        ("rcWork", RECT),
        ("dwFlags", wintypes.DWORD),
    ]


class MARGINS(ctypes.Structure):
    _fields_ = [
        ("cxLeftWidth", c_int),
        ("cxRightWidth", c_int),
        ("cyTopHeight", c_int),
        ("cyBottomHeight", c_int),
    ]


class MINMAXINFO(ctypes.Structure):
    _fields_ = [
        ("ptReserved", wintypes.POINT),
        ("ptMaxSize", wintypes.POINT),
        ("ptMaxPosition", wintypes.POINT),
        ("ptMinTrackSize", wintypes.POINT),
        ("ptMaxTrackSize", wintypes.POINT),
    ]


# --- SetWindowCompositionAttribute (Win10 acrylic; undocumented but stable) ---
WCA_ACCENT_POLICY = 19

ACCENT_DISABLED = 0
ACCENT_ENABLE_GRADIENT = 1
ACCENT_ENABLE_TRANSPARENTGRADIENT = 2
ACCENT_ENABLE_BLURBEHIND = 3
ACCENT_ENABLE_ACRYLICBLURBEHIND = 4
ACCENT_ENABLE_HOSTBACKDROP = 5


class ACCENTPOLICY(ctypes.Structure):
    _fields_ = [
        ("AccentState", wintypes.DWORD),
        ("AccentFlags", wintypes.DWORD),
        ("GradientColor", wintypes.DWORD),  # AABBGGRR
        ("AnimationId", wintypes.DWORD),
    ]


class WINDOWCOMPOSITIONATTRIBDATA(ctypes.Structure):
    _fields_ = [
        ("Attrib", wintypes.DWORD),
        ("pvData", c_void_p),
        ("cbData", ctypes.c_size_t),
    ]


# --------------------------------------------------------------- prototypes
_WNDPROC = WINFUNCTYPE(LRESULT, HWND, c_uint, ctypes.c_size_t, LRESULT)


def _proto(dll, name, restype, argtypes):
    fn = getattr(dll, name)
    fn.restype = restype
    fn.argtypes = argtypes
    return fn


RegisterClassExW = _proto(user32, "RegisterClassExW", wintypes.ATOM, [POINTER(WNDCLASSEXW)])
CreateWindowExW = _proto(
    user32,
    "CreateWindowExW",
    HWND,
    [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
     c_int, c_int, c_int, c_int, HWND, HANDLE, HANDLE, c_void_p],
)
DefWindowProcW = _proto(user32, "DefWindowProcW", LRESULT, [HWND, c_uint, ctypes.c_size_t, LRESULT])
DestroyWindow = _proto(user32, "DestroyWindow", wintypes.BOOL, [HWND])
ShowWindow = _proto(user32, "ShowWindow", wintypes.BOOL, [HWND, c_int])
UpdateWindow = _proto(user32, "UpdateWindow", wintypes.BOOL, [HWND])
SetWindowPos = _proto(
    user32, "SetWindowPos", wintypes.BOOL,
    [HWND, HWND, c_int, c_int, c_int, c_int, c_uint],
)
GetClientRect = _proto(user32, "GetClientRect", wintypes.BOOL, [HWND, POINTER(RECT)])
GetWindowRect = _proto(user32, "GetWindowRect", wintypes.BOOL, [HWND, POINTER(RECT)])
IsZoomed = _proto(user32, "IsZoomed", wintypes.BOOL, [HWND])
IsWindow = _proto(user32, "IsWindow", wintypes.BOOL, [HWND])
IsIconic = _proto(user32, "IsIconic", wintypes.BOOL, [HWND])
IsWindowVisible = _proto(user32, "IsWindowVisible", wintypes.BOOL, [HWND])
MonitorFromWindow = _proto(user32, "MonitorFromWindow", HANDLE, [HWND, wintypes.DWORD])
GetMonitorInfoW = _proto(user32, "GetMonitorInfoW", wintypes.BOOL, [HANDLE, POINTER(MONITORINFO)])
GetMessageW = _proto(user32, "GetMessageW", c_int, [POINTER(MSG), HWND, c_uint, c_uint])
TranslateMessage = _proto(user32, "TranslateMessage", wintypes.BOOL, [POINTER(MSG)])
DispatchMessageW = _proto(user32, "DispatchMessageW", LRESULT, [POINTER(MSG)])
PostQuitMessage = _proto(user32, "PostQuitMessage", None, [c_int])
PostMessageW = _proto(user32, "PostMessageW", wintypes.BOOL, [HWND, c_uint, ctypes.c_size_t, LRESULT])
SendMessageW = _proto(user32, "SendMessageW", LRESULT, [HWND, c_uint, ctypes.c_size_t, LRESULT])
ReleaseCapture = _proto(user32, "ReleaseCapture", wintypes.BOOL, [])
SetCapture = _proto(user32, "SetCapture", HWND, [HWND])
GetDpiForWindow = _proto(user32, "GetDpiForWindow", c_uint, [HWND])
GetSystemMetricsForDpi = _proto(user32, "GetSystemMetricsForDpi", c_int, [c_int, c_uint])
LoadCursorW = _proto(user32, "LoadCursorW", HANDLE, [HANDLE, c_void_p])
SetWindowLongPtrW = _proto(user32, "SetWindowLongPtrW", ctypes.c_ssize_t, [HWND, c_int, ctypes.c_ssize_t])
GetWindowLongPtrW = _proto(user32, "GetWindowLongPtrW", ctypes.c_ssize_t, [HWND, c_int])
GetModuleHandleW = _proto(kernel32, "GetModuleHandleW", HANDLE, [wintypes.LPCWSTR])
InvalidateRect = _proto(user32, "InvalidateRect", wintypes.BOOL, [HWND, c_void_p, wintypes.BOOL])
FillRect = _proto(user32, "FillRect", c_int, [wintypes.HDC, POINTER(RECT), HANDLE])
BeginPaint = _proto(user32, "BeginPaint", wintypes.HDC, [HWND, c_void_p])
EndPaint = _proto(user32, "EndPaint", wintypes.BOOL, [HWND, c_void_p])
CreateSolidBrush = _proto(gdi32, "CreateSolidBrush", HANDLE, [wintypes.DWORD])
DeleteObject = _proto(gdi32, "DeleteObject", wintypes.BOOL, [HANDLE])
SetProcessDpiAwarenessContext = _proto(user32, "SetProcessDpiAwarenessContext", wintypes.BOOL, [c_void_p])
get_dpi_for_system = _proto(user32, "GetDpiForSystem", c_uint, [])
DwmSetWindowAttribute = _proto(dwmapi, "DwmSetWindowAttribute", ctypes.c_long, [HWND, wintypes.DWORD, c_void_p, wintypes.DWORD])
DwmGetWindowAttribute = _proto(dwmapi, "DwmGetWindowAttribute", ctypes.c_long, [HWND, wintypes.DWORD, c_void_p, wintypes.DWORD])
DwmExtendFrameIntoClientArea = _proto(dwmapi, "DwmExtendFrameIntoClientArea", ctypes.c_long, [HWND, POINTER(MARGINS)])
SetWindowTextW = _proto(user32, "SetWindowTextW", wintypes.BOOL, [HWND, wintypes.LPCWSTR])
SetLayeredWindowAttributes = _proto(
    user32, "SetLayeredWindowAttributes", wintypes.BOOL, [HWND, wintypes.DWORD, ctypes.c_ubyte, wintypes.DWORD]
)
SetWindowRgn = _proto(user32, "SetWindowRgn", c_int, [HWND, HANDLE, wintypes.BOOL])
GetWindowRgn = _proto(user32, "GetWindowRgn", c_int, [HWND, HANDLE])
LoadImageW = _proto(
    user32, "LoadImageW", HANDLE,
    [HANDLE, wintypes.LPCWSTR, c_uint, c_int, c_int, c_uint],
)
SendMessageW = _proto(user32, "SendMessageW", LRESULT, [HWND, c_uint, ctypes.c_size_t, LRESULT])
CreateRoundRectRgn = _proto(gdi32, "CreateRoundRectRgn", HANDLE, [c_int, c_int, c_int, c_int, c_int, c_int])
CreateEllipticRgn = _proto(gdi32, "CreateEllipticRgn", HANDLE, [c_int, c_int, c_int, c_int])
CreatePolygonRgn = _proto(
    gdi32, "CreatePolygonRgn", HANDLE, [POINTER(wintypes.POINT), c_int, c_int]
)
SetForegroundWindow = _proto(user32, "SetForegroundWindow", wintypes.BOOL, [HWND])
BringWindowToTop = _proto(user32, "BringWindowToTop", wintypes.BOOL, [HWND])
SetTimer = _proto(user32, "SetTimer", ctypes.c_size_t, [HWND, ctypes.c_size_t, c_uint, c_void_p])
KillTimer = _proto(user32, "KillTimer", wintypes.BOOL, [HWND, ctypes.c_size_t])
MessageBoxW = _proto(user32, "MessageBoxW", c_int, [HWND, wintypes.LPCWSTR, wintypes.LPCWSTR, c_uint])
AdjustWindowRectExForDpi = _proto(
    user32, "AdjustWindowRectExForDpi", wintypes.BOOL,
    [POINTER(RECT), wintypes.DWORD, wintypes.BOOL, wintypes.DWORD, c_uint],
)

DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = c_void_p(0xFFFFFFFFFFFFFFFC)


def set_process_dpi_aware() -> None:
    """Opt into per-monitor v2 DPI so text and the webview stay crisp."""
    if not SetProcessDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2):
        try:  # pre-1703 fallback
            shcore.SetProcessDpiAwareness(2)
        except Exception:
            user32.SetProcessDPIAware()


def colorref(hex_rgb: str) -> int:
    """'#0b1020' -> COLORREF (0x00BBGGRR)."""
    value = hex_rgb.lstrip("#")
    r, g, b = int(value[0:2], 16), int(value[2:4], 16), int(value[4:6], 16)
    return (b << 16) | (g << 8) | r


def _dwm_set(hwnd, attribute: int, value: int, size: int | None = None) -> bool:
    buf = ctypes.c_int(value)
    hr = DwmSetWindowAttribute(hwnd, attribute, byref(buf), size or sizeof(buf))
    return (hr & 0xFFFFFFFF) == 0


def set_dark_titlebar(hwnd, dark: bool) -> None:
    # Attribute 20 is the modern id; 19 was used by early Windows 10 builds.
    if not _dwm_set(hwnd, DWMWA_USE_IMMERSIVE_DARK_MODE, 1 if dark else 0):
        _dwm_set(hwnd, 19, 1 if dark else 0)


def set_corner_preference(hwnd, preference: int) -> None:
    _dwm_set(hwnd, DWMWA_WINDOW_CORNER_PREFERENCE, preference)


def set_backdrop(hwnd, kind: int) -> None:
    """Win11 22H2 system backdrop (Mica/Acrylic).  No-op on older builds."""
    _dwm_set(hwnd, DWMWA_SYSTEMBACKDROP_TYPE, kind)


def set_border_color(hwnd, hex_rgb: str | None) -> None:
    # 0xFFFFFFFE means "no border" per DWM docs.
    value = 0xFFFFFFFE if hex_rgb is None else colorref(hex_rgb)
    _dwm_set(hwnd, DWMWA_BORDER_COLOR, value)


def extend_frame(hwnd, all_sides: bool = True) -> None:
    """Turn the whole client area into a DWM glass sheet.

    Required for translucency to survive maximise: a window whose client area
    is *not* extended loses its system backdrop when it becomes zoomed (Windows
    substitutes an opaque fill, which shows up as solid black behind a
    transparent WebView).
    """
    margins = MARGINS(-1, -1, -1, -1) if all_sides else MARGINS(0, 0, 1, 0)
    DwmExtendFrameIntoClientArea(hwnd, byref(margins))


def windows_build() -> int:
    try:
        return int(sys.getwindowsversion().build)
    except Exception:
        return 0


def enable_glass(
    hwnd,
    kind: int = DWMSBT_TRANSIENTWINDOW,
    strategy: str = "auto",
    tint: int = 0x00000000,
) -> str:
    """Make the window translucent in a way that survives being maximised.

    Returns the mechanism used, for diagnostics:

    * ``accent-policy`` -- DWM-composited acrylic *inside* the window.  Works in
      every window state, including maximised.
    * ``dwm-backdrop`` -- the Win11 22H2+ system backdrop.  Prettier, but DWM
      stops compositing it once the window is zoomed, so it is opt-in.
    * ``none`` -- nothing available; the window stays opaque.

    ``strategy`` is ``auto``, ``accent``, ``backdrop`` or ``none``.
    """
    if strategy == "none":
        return "none"
    if strategy == "auto":
        strategy = "backdrop" if windows_build() >= 22621 else "accent"
    if strategy == "backdrop" and windows_build() >= 22621:
        # No extend_frame here: that makes DWM draw the native caption again.
        set_backdrop(hwnd, kind)
        return "dwm-backdrop"
    if set_accent_policy(hwnd, ACCENT_ENABLE_ACRYLICBLURBEHIND, tint):
        return "accent-policy"
    return "none"


def set_accent_policy(
    hwnd,
    state: int = ACCENT_ENABLE_ACRYLICBLURBEHIND,
    gradient_color: int = 0x00000000,
) -> bool:
    """Win10-style acrylic/blur composited by DWM over the window itself.

    Unlike ``DWMWA_SYSTEMBACKDROP_TYPE`` this keeps working when the window is
    maximised, so Lumo uses it as the fallback for that state.
    """
    fn = getattr(user32, "SetWindowCompositionAttribute", None)
    if fn is None:
        return False
    fn.restype = wintypes.BOOL
    fn.argtypes = [HWND, POINTER(WINDOWCOMPOSITIONATTRIBDATA)]
    policy = ACCENTPOLICY(state, 2, gradient_color, 0)
    data = WINDOWCOMPOSITIONATTRIBDATA(WCA_ACCENT_POLICY, ctypes.addressof(policy), sizeof(policy))
    return bool(fn(hwnd, byref(data)))


def backdrop_attribute(hwnd) -> int | None:
    """Read back ``DWMWA_SYSTEMBACKDROP_TYPE`` (diagnostics)."""
    buf = ctypes.c_int(0)
    hr = dwmapi.DwmGetWindowAttribute(hwnd, DWMWA_SYSTEMBACKDROP_TYPE, byref(buf), sizeof(buf))
    return buf.value if (hr & 0xFFFFFFFF) == 0 else None


# ------------------------------------------------------------- window shapes
def region_for(spec, width: int, height: int) -> int:
    """Build an HRGN for ``spec`` at ``width`` x ``height``.  0 means "no region".

    Accepted specs:
      ``"circle"``                     inscribed circle (centred)
      ``"ellipse"``                    ellipse filling the window
      ``("rounded", 24)``              rounded rectangle, radius in px
      ``("polygon", [(x, y), ...])``   closed polygon; coords <= 1 are treated as
                                       relative (0..1) of the window size
      ``None`` / ``"none"``            rectangular
    """
    if not spec or spec == "none":
        return 0
    width = max(1, int(width))
    height = max(1, int(height))
    if isinstance(spec, str):
        kind, args = spec, ()
    elif isinstance(spec, (tuple, list)) and spec:
        kind, args = spec[0], tuple(spec[1:])
    else:
        return 0

    if kind == "circle":
        side = min(width, height)
        left = (width - side) // 2
        top = (height - side) // 2
        return CreateEllipticRgn(left, top, left + side + 1, top + side + 1)
    if kind == "ellipse":
        return CreateEllipticRgn(0, 0, width + 1, height + 1)
    if kind == "rounded":
        radius = int(args[0]) if args else 24
        radius = max(0, min(radius, width // 2, height // 2))
        return CreateRoundRectRgn(0, 0, width + 1, height + 1, radius * 2, radius * 2)
    if kind == "polygon" and args:
        points = list(args[0])
        if not points:
            return 0
        relative = all(0.0 <= float(v) <= 1.0 for point in points for v in point[:2])
        array = (wintypes.POINT * len(points))()
        for index, point in enumerate(points):
            x, y = float(point[0]), float(point[1])
            if relative:
                x, y = x * width, y * height
            array[index] = wintypes.POINT(int(x), int(y))
        return CreatePolygonRgn(array, len(points), WINDING)
    return 0


def apply_shape(hwnd, spec, width: int = 0, height: int = 0) -> bool:
    """Clip the window to ``spec``.  Returns True when a region was set."""
    if not hwnd:
        return False
    if not width or not height:
        rect = RECT()
        GetClientRect(hwnd, byref(rect))
        width, height = rect.right - rect.left, rect.bottom - rect.top
    region = region_for(spec, width, height)
    if not region:
        SetWindowRgn(hwnd, None, True)
        return False
    # On success the system owns the region -- do not free it.
    return bool(SetWindowRgn(hwnd, region, True))


# ------------------------------------------------------- whole-window knobs
def set_opacity(hwnd, alpha: float) -> bool:
    """0.0 (invisible) .. 1.0 (opaque) for the whole window, children included."""
    if not hwnd:
        return False
    style = GetWindowLongPtrW(hwnd, GWL_EXSTYLE)
    if not (style & WS_EX_LAYERED):
        SetWindowLongPtrW(hwnd, GWL_EXSTYLE, style | WS_EX_LAYERED)
    value = max(0, min(255, int(round(float(alpha) * 255))))
    return bool(SetLayeredWindowAttributes(hwnd, 0, value, LWA_ALPHA))


def set_click_through(hwnd, enabled: bool = True) -> bool:
    """Let mouse input fall through to whatever is behind the window."""
    if not hwnd:
        return False
    style = GetWindowLongPtrW(hwnd, GWL_EXSTYLE)
    if enabled:
        style |= WS_EX_LAYERED | WS_EX_TRANSPARENT
    else:
        style &= ~WS_EX_TRANSPARENT
    SetWindowLongPtrW(hwnd, GWL_EXSTYLE, style)
    SetWindowPos(hwnd, None, 0, 0, 0, 0,
                 SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE | SWP_FRAMECHANGED)
    return True


def set_tool_window(hwnd, enabled: bool = True) -> bool:
    """Hide the window from the taskbar and the Alt+Tab list."""
    if not hwnd:
        return False
    style = GetWindowLongPtrW(hwnd, GWL_EXSTYLE)
    style = (style | WS_EX_TOOLWINDOW) if enabled else (style & ~WS_EX_TOOLWINDOW)
    SetWindowLongPtrW(hwnd, GWL_EXSTYLE, style)
    return True


def set_window_icon(hwnd, icon_handle: int) -> None:
    if not hwnd or not icon_handle:
        return
    SendMessageW(hwnd, WM_SETICON, ICON_BIG, icon_handle)
    SendMessageW(hwnd, WM_SETICON, ICON_SMALL, icon_handle)


def load_icon_file(path: str, size: int = 0) -> int:
    """Load a .ico file into an HICON (returns 0 on failure)."""
    if not path:
        return 0
    try:
        handle = LoadImageW(None, str(path), IMAGE_ICON, size, size,
                            LR_LOADFROMFILE | (0 if size else LR_DEFAULTSIZE))
    except Exception:
        return 0
    return handle or 0


def monitor_work_area(hwnd) -> RECT:
    info = MONITORINFO()
    info.cbSize = sizeof(MONITORINFO)
    monitor = MonitorFromWindow(hwnd, MONITOR_DEFAULTTONEAREST)
    if GetMonitorInfoW(monitor, byref(info)):
        return info.rcWork
    return RECT(0, 0, 1920, 1080)


def begin_native_drag(hwnd) -> None:
    """Hand the pointer to the OS move loop: real drag, real Aero Snap."""
    ReleaseCapture()
    SendMessageW(hwnd, WM_NCLBUTTONDOWN, HTCAPTION, 0)


_RESIZE_HIT = {
    "left": HTLEFT, "right": HTRIGHT, "top": HTTOP, "bottom": HTBOTTOM,
    "topleft": HTTOPLEFT, "topright": HTTOPRIGHT,
    "bottomleft": HTBOTTOMLEFT, "bottomright": HTBOTTOMRIGHT,
}


def begin_native_resize(hwnd, edge: str) -> None:
    """Start the OS resize loop for ``edge`` (n/e/s/w/ne/nw/se/sw)."""
    hit = _RESIZE_HIT.get((edge or "").replace("-", "").lower())
    if hit is None:
        return
    ReleaseCapture()
    SendMessageW(hwnd, WM_NCLBUTTONDOWN, hit, 0)


class NativeWindow:
    """A frameless native window with a Python message hook table."""

    _class_seq = 0

    def __init__(
        self,
        title: str = "Lumo",
        width: int = 1100,
        height: int = 720,
        resizable: bool = True,
        background: str = "#0b0f19",
        center: bool = True,
        min_size: tuple[int, int] | None = None,
        paint_background: bool = True,
        emulate_maximize: bool = False,
    ) -> None:
        self.title = title
        self.resizable = resizable
        self.background = background
        self.min_size = min_size
        self.paint_background = paint_background
        # See toggle_maximize(): a real SW_MAXIMIZE makes DWM drop the system
        # backdrop, so translucent windows zoom by geometry instead.
        self.emulate_maximize = emulate_maximize
        self._zoomed = False
        self._snap_fixup = False
        self._shape = None
        self._restore_rect: tuple[int, int, int, int] | None = None
        self._brush = None
        self._brush_color = None
        self.hwnd = None
        self._messages: dict[int, Callable[[int, int], int | None]] = {}
        self.on_destroy: Callable[[], None] | None = None
        # Return False to veto closing (Alt+F4, taskbar close, WM_CLOSE).
        self.on_close_request: Callable[[], bool] | None = None

        NativeWindow._class_seq += 1
        self._class_name = f"LumoHost{self._class_seq}_{id(self):x}"
        self._wndproc_ref = _WNDPROC(self._wndproc)
        self._hinstance = GetModuleHandleW(None)

        wc = WNDCLASSEXW()
        wc.cbSize = sizeof(WNDCLASSEXW)
        wc.style = CS_HREDRAW | CS_VREDRAW | CS_DBLCLKS
        wc.lpfnWndProc = self._wndproc_ref
        wc.hInstance = self._hinstance
        wc.hCursor = LoadCursorW(None, c_void_p(IDC_ARROW))
        wc.hbrBackground = None
        wc.lpszClassName = self._class_name
        if not RegisterClassExW(byref(wc)):
            raise OSError(f"RegisterClassExW failed: {ctypes.get_last_error()}")

        style = WS_OVERLAPPEDWINDOW | WS_CLIPCHILDREN
        if not resizable:
            style &= ~(WS_THICKFRAME | WS_MAXIMIZEBOX)
        ex_style = WS_EX_APPWINDOW

        rect = RECT(0, 0, width, height)
        # WM_NCCALCSIZE collapses the frame to zero, so the window rectangle we
        # ask for *is* the client rectangle.  Keep it that way: AdjustWindowRect
        # would add the frame thickness back and make every window too large.
        dpi = get_dpi_for_system() or 96
        scale = dpi / 96.0
        client_w = max(int(round(width * scale)), 80)
        client_h = max(int(round(height * scale)), 80)
        x = y = 0x8000  # CW_USEDEFAULT
        hwnd = CreateWindowExW(
            ex_style, self._class_name, title, style,
            x, y, client_w, client_h,
            None, None, self._hinstance, None,
        )
        if not hwnd:
            raise OSError(f"CreateWindowExW failed: {ctypes.get_last_error()}")
        self.hwnd = hwnd
        if center:
            self.center()

    # ------------------------------------------------------------ plumbing
    @property
    def handle(self) -> int:
        """The raw HWND as a plain int (0 when destroyed)."""
        hwnd = self.hwnd
        if hwnd is None:
            return 0
        return int(hwnd.value) if hasattr(hwnd, "value") else int(hwnd)

    def hook(self, message: int, handler: Callable[[int, int], int | None]) -> None:
        self._messages[message] = handler

    def _wndproc(self, hwnd, msg, wparam, lparam):
        handler = self._messages.get(msg)
        if handler is not None:
            try:
                result = handler(wparam, lparam)
                if result is not None:
                    return result
            except Exception:
                import traceback

                traceback.print_exc()

        if msg == WM_SIZE and self._shape:
            # Keep the clip region in step with the window.
            apply_shape(hwnd, self._shape)
        if msg == WM_SYSCOMMAND:
            # Win+Up, drag-to-top snap and the system menu all arrive here.
            # Convert a native zoom into the translucent-preserving one.
            if self.emulate_maximize:
                command = wparam & 0xFFF0
                if command == SC_MAXIMIZE:
                    self.maximize()
                    return 0
                if command == SC_RESTORE:
                    self.restore()
                    return 0
        if msg == WM_SIZE and self.emulate_maximize and wparam == SIZE_MAXIMIZED:
            # Aero Snap can still zoom us natively; undo it before the user sees
            # the opaque backdrop fallback.
            if not self._snap_fixup:
                self._snap_fixup = True
                try:
                    ShowWindow(hwnd, SW_RESTORE)
                    self._zoomed = False
                    self.maximize()
                finally:
                    self._snap_fixup = False
            return 0
        if msg == WM_NCCALCSIZE:
            return self._on_nccalcsize(hwnd, wparam, lparam)
        if msg == WM_ERASEBKGND:
            return 1  # the client area is covered by the webview; never flash
        if msg == WM_PAINT:
            return self._on_paint(hwnd)
        if msg == WM_GETMINMAXINFO:
            return self._on_minmax(hwnd, lparam)
        if msg == WM_DPICHANGED:
            suggested = ctypes.cast(c_void_p(lparam), POINTER(RECT)).contents
            SetWindowPos(
                hwnd, None, suggested.left, suggested.top,
                suggested.right - suggested.left, suggested.bottom - suggested.top,
                SWP_NOZORDER | SWP_NOACTIVATE,
            )
            return 0
        if msg == WM_CLOSE:
            # Whatever asked to close -- Alt+F4, the taskbar menu, the system
            # menu -- goes through the app's veto hook first.
            if self.on_close_request is not None:
                try:
                    if not self.on_close_request():
                        return 0
                except Exception:
                    import traceback

                    traceback.print_exc()
            return DefWindowProcW(hwnd, msg, wparam, lparam)
        if msg == WM_DESTROY:
            if self.on_destroy:
                self.on_destroy()
            PostQuitMessage(0)
            return 0
        return DefWindowProcW(hwnd, msg, wparam, lparam)

    def _on_nccalcsize(self, hwnd, wparam, lparam):
        if not wparam:
            return 0
        params = ctypes.cast(c_void_p(lparam), POINTER(NCCALCSIZE_PARAMS)).contents
        if IsZoomed(hwnd) or IsIconic(hwnd):
            # Maximised windows are inflated by the frame; pin the client rect
            # to the monitor work area so content does not bleed off-screen.
            work = monitor_work_area(hwnd)
            params.rgrc[0].left = work.left
            params.rgrc[0].top = work.top
            params.rgrc[0].right = work.right
            params.rgrc[0].bottom = work.bottom
        return 0

    def _on_minmax(self, hwnd, lparam):
        info = ctypes.cast(c_void_p(lparam), POINTER(MINMAXINFO)).contents
        dpi = GetDpiForWindow(hwnd) or 96
        if self.min_size:
            info.ptMinTrackSize.x = int(self.min_size[0] * dpi / 96)
            info.ptMinTrackSize.y = int(self.min_size[1] * dpi / 96)
        return 0

    def _on_paint(self, hwnd):
        rect = RECT()
        GetClientRect(hwnd, byref(rect))
        hdc = BeginPaint(hwnd, None)
        if hdc:
            if self.paint_background:
                brush = self._background_brush()
                if brush:
                    FillRect(hdc, byref(rect), brush)
            EndPaint(hwnd, None)
        return 0

    def _background_brush(self):
        if self._brush is None or self._brush_color != self.background:
            if self._brush:
                DeleteObject(self._brush)
            self._brush = CreateSolidBrush(colorref(self.background))
            self._brush_color = self.background
        return self._brush

    # -------------------------------------------------------------- actions
    def set_background(self, hex_rgb: str) -> None:
        self.background = hex_rgb
        InvalidateRect(self.hwnd, None, True)

    def center(self) -> None:
        if not self.hwnd:
            return
        work = monitor_work_area(self.hwnd)
        rect = RECT()
        GetWindowRect(self.hwnd, byref(rect))
        w, h = rect.right - rect.left, rect.bottom - rect.top
        x = work.left + ((work.right - work.left) - w) // 2
        y = work.top + ((work.bottom - work.top) - h) // 3
        SetWindowPos(self.hwnd, None, x, y, 0, 0, SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE)

    def show(self) -> None:
        ShowWindow(self.hwnd, SW_SHOW)
        UpdateWindow(self.hwnd)
        BringWindowToTop(self.hwnd)
        SetForegroundWindow(self.hwnd)

    def hide(self) -> None:
        ShowWindow(self.hwnd, SW_HIDE)

    def client_size(self) -> tuple[int, int]:
        rect = RECT()
        GetClientRect(self.hwnd, byref(rect))
        return rect.right - rect.left, rect.bottom - rect.top

    def get_rect(self) -> tuple[int, int, int, int]:
        """Outer window rect as ``(x, y, width, height)``."""
        rect = RECT()
        GetWindowRect(self.hwnd, byref(rect))
        return rect.left, rect.top, rect.right - rect.left, rect.bottom - rect.top

    def set_rect(self, x: int, y: int, width: int, height: int) -> None:
        SetWindowPos(self.hwnd, None, int(x), int(y), int(width), int(height),
                     SWP_NOZORDER | SWP_NOACTIVATE)

    # ---------------------------------------------------------------- shapes
    def set_shape(self, spec) -> bool:
        """Clip the window to ``spec`` (see :func:`region_for`).  None = rectangle."""
        self._shape = spec
        if not self.hwnd:
            return False
        return apply_shape(self.hwnd, spec)

    @property
    def shape(self):
        return self._shape

    def apply_frame(self) -> None:
        SetWindowPos(
            self.hwnd, None, 0, 0, 0, 0,
            SWP_FRAMECHANGED | SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE,
        )

    def minimize(self) -> None:
        ShowWindow(self.hwnd, SW_MINIMIZE)

    # ------------------------------------------------------------- maximise
    def toggle_maximize(self) -> None:
        if self.is_maximized():
            self.restore()
        else:
            self.maximize()

    def maximize(self) -> None:
        """Zoom the window while keeping the DWM backdrop alive.

        ``ShowWindow(SW_MAXIMIZE)`` puts the window into the *zoomed* state, and
        Windows stops compositing the system backdrop there -- a translucent
        window turns into an opaque black rectangle.  Filling the work area by
        geometry looks identical (same rect, same chrome) but stays translucent,
        so that is what Lumo does by default.
        """
        if not self.hwnd:
            return
        if not self.emulate_maximize:
            ShowWindow(self.hwnd, SW_MAXIMIZE)
            return
        if self._zoomed:
            return
        rect = RECT()
        GetWindowRect(self.hwnd, byref(rect))
        self._restore_rect = (rect.left, rect.top, rect.right - rect.left, rect.bottom - rect.top)
        work = monitor_work_area(self.hwnd)
        SetWindowPos(
            self.hwnd, None,
            work.left, work.top, work.right - work.left, work.bottom - work.top,
            SWP_NOZORDER | SWP_NOACTIVATE,
        )
        self._zoomed = True
        set_corner_preference(self.hwnd, DWMWCP_DONOTROUND)

    def restore(self) -> None:
        if not self.hwnd:
            return
        # 最小化状态下的还原（点任务栏、Alt+Tab、SC_RESTORE 都会走到这里）。
        # 模拟最大化的窗口 _zoomed 是 False，下面那层判断会直接 return，
        # 窗口就再也起不来了 —— 所以必须先把「最小化」单独处理掉。
        if IsIconic(self.hwnd):
            ShowWindow(self.hwnd, SW_RESTORE)
            return
        if not self.emulate_maximize:
            ShowWindow(self.hwnd, SW_RESTORE)
            return
        if not self._zoomed:
            return
        left, top, width, height = self._restore_rect or (0, 0, 0, 0)
        if width and height:
            SetWindowPos(
                self.hwnd, None, left, top, width, height,
                SWP_NOZORDER | SWP_NOACTIVATE,
            )
        self._zoomed = False
        set_corner_preference(self.hwnd, DWMWCP_ROUND)

    def close(self) -> None:
        DestroyWindow(self.hwnd)
        self.hwnd = None

    def is_maximized(self) -> bool:
        if not self.hwnd:
            return False
        return self._zoomed if self.emulate_maximize else bool(IsZoomed(self.hwnd))

    def set_topmost(self, on: bool = True) -> None:
        """Pin above other windows without stealing focus."""
        SetWindowPos(
            self.hwnd, HWND_TOPMOST if on else HWND_NOTOPMOST,
            0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE,
        )

    def set_title(self, title: str) -> None:
        self.title = title
        if self.hwnd:
            SetWindowTextW(self.hwnd, title)

    def dpi(self) -> int:
        return GetDpiForWindow(self.hwnd) if self.hwnd else 96


def run_message_loop() -> int:
    """Pump messages until WM_QUIT.  All WebView2 callbacks land here."""
    msg = MSG()
    while True:
        result = GetMessageW(byref(msg), None, 0, 0)
        if result == 0:
            return msg.wParam
        if result == -1:
            return 1
        TranslateMessage(byref(msg))
        DispatchMessageW(byref(msg))


__all__ = [name for name in dir() if not name.startswith("_")]
