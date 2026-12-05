"""WebView2 binding: the Chromium engine, driven straight from ctypes.

Only the WebView2Loader shim (≈190 KB, redistributable) is required; the actual
browser engine is the one already present on every Windows 10/11 machine.

The creation flow is asynchronous and callback driven, which is why every step
below returns through ``ComCallback`` rather than a return value:

    environment -> controller -> ICoreWebView2 -> navigate -> ready
"""

from __future__ import annotations

import ctypes
import json
import os
import platform
import sys
from ctypes import POINTER, byref, c_int, c_int64, c_ubyte, c_void_p, c_wchar_p, sizeof
from typing import Any, Callable, Iterable

from ._com import (
    ComCallback,
    GUID,
    HRESULT,
    IIDS,
    check,
    guid,
    iid,
    method,
    ole32,
    query_interface,
    read_cotask_string,
    release,
)
from ._paths import bundle_dir, resource

kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

IFACE_CONTROLLER = "ICoreWebView2Controller"
IFACE_CONTROLLER2 = "ICoreWebView2Controller2"
IFACE_CONTROLLER3 = "ICoreWebView2Controller3"
IFACE_VIEW = "ICoreWebView2_3"
IFACE_SETTINGS = "ICoreWebView2Settings9"

HOST_RESOURCE_DENY = 0
HOST_RESOURCE_ALLOW = 1
HOST_RESOURCE_DENY_CORS = 2

COINIT_APARTMENTTHREADED = 0x2
COINIT_MULTITHREADED = 0x0
CAPTURE_PNG = 0
CAPTURE_JPEG = 1


class COREWEBVIEW2_COLOR(ctypes.Structure):
    _fields_ = [
        ("A", c_ubyte),
        ("R", c_ubyte),
        ("G", c_ubyte),
        ("B", c_ubyte),
    ]


_DEBUG = bool(os.environ.get("LUMO_DEBUG"))


def dbg(*parts: Any) -> None:
    """Structured stderr tracing, enabled with LUMO_DEBUG=1."""
    if _DEBUG:
        print("[lumo:edge]", *parts, file=sys.stderr, flush=True)


class RECT(ctypes.Structure):
    _fields_ = [
        ("left", ctypes.c_long),
        ("top", ctypes.c_long),
        ("right", ctypes.c_long),
        ("bottom", ctypes.c_long),
    ]


def loader_path() -> str:
    machine = platform.machine().lower()
    name = "WebView2Loader.arm64.dll" if machine in ("arm64", "aarch64") else "WebView2Loader.x64.dll"
    return str(bundle_dir() / "_native" / name)


def runtime_version() -> str | None:
    """Installed WebView2 runtime version, or None when missing."""
    try:
        loader = ctypes.WinDLL(loader_path())
    except OSError:
        return None
    fn = getattr(loader, "GetAvailableCoreWebView2BrowserVersionString", None)
    if fn is None:
        return None
    fn.restype = HRESULT
    fn.argtypes = [c_wchar_p, POINTER(c_wchar_p)]
    out = c_wchar_p()
    hr = fn(None, byref(out))
    if (hr & 0xFFFFFFFF) != 0 or not out.value:
        return None
    return out.value


class WebViewHost:
    """One WebView2 instance bound to one HWND."""

    def __init__(
        self,
        hwnd: int,
        user_data_dir: str | os.PathLike,
        *,
        background: tuple[int, int, int, int] = (0, 0, 0, 0),
        devtools: bool = False,
        context_menu: bool = False,
        accelerator_keys: bool = False,
        ncr_region: bool = True,
        extra_args: str = "",
        mappings: Iterable[tuple[str, str]] = (),
        document_scripts: Iterable[str] = (),
        on_ready: Callable[["WebViewHost"], None] | None = None,
        on_message: Callable[[Any], None] | None = None,
        on_navigate: Callable[[bool, str], None] | None = None,
        on_error: Callable[[str], None] | None = None,
        on_process_failed: Callable[[int], None] | None = None,
        allow_external_drop: bool = True,
    ) -> None:
        self.hwnd = int(hwnd)
        self.user_data_dir = str(user_data_dir)
        self.background = background
        self.devtools = devtools
        self.context_menu = context_menu
        self.accelerator_keys = accelerator_keys
        self.ncr_region = ncr_region
        self.extra_args = extra_args
        self.mappings = list(mappings)
        self.document_scripts = list(document_scripts)
        self.on_ready = on_ready
        self.on_message = on_message
        self.on_navigate = on_navigate
        self.on_error = on_error
        self.on_process_failed = on_process_failed
        self.allow_external_drop = allow_external_drop

        self.environment: int = 0
        self.controller: int = 0
        self.webview: int = 0
        self.version: str = ""
        self._ready = False
        self._failed = False
        self._size = (0, 0)
        self._loader = None
        self._callbacks: list[ComCallback] = []
        self._pending: list[str] = []
        self._pending_url: str = ""
        self._pending_html: str = ""

    # ------------------------------------------------------------- lifecycle
    def start(self) -> None:
        # WebView2 is COM; without this the loader hands back
        # CO_E_NOTINITIALIZED (0x800401F0) through the env callback.
        hr = ole32.CoInitializeEx(None, COINIT_APARTMENTTHREADED)
        if (hr & 0xFFFFFFFF) not in (0, 1):  # S_OK / S_FALSE are both fine
            self._error("CoInitializeEx 失败 0x%08X" % (hr & 0xFFFFFFFF))
            return
        try:
            self._loader = ctypes.WinDLL(loader_path())
        except OSError as exc:
            self._error(f"无法加载 WebView2Loader.dll：{exc}")
            return

        create = self._loader.CreateCoreWebView2EnvironmentWithOptions
        create.restype = HRESULT
        create.argtypes = [c_wchar_p, c_wchar_p, c_void_p, c_void_p]

        if self.extra_args:
            # The documented way to pass browser switches without implementing
            # ICoreWebView2EnvironmentOptions by hand.
            os.environ["WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS"] = self.extra_args

        handler = self._callback(
            "ICoreWebView2CreateCoreWebView2EnvironmentCompletedHandler",
            "Invoke",
            ((HRESULT, c_void_p), self._on_environment),
        )
        os.makedirs(self.user_data_dir, exist_ok=True)
        dbg("create environment ->", self.user_data_dir)
        hr = create(None, self.user_data_dir, None, handler)
        dbg("CreateCoreWebView2EnvironmentWithOptions hr=0x%08X" % (hr & 0xFFFFFFFF))
        if (hr & 0xFFFFFFFF) != 0:
            self._error(
                "创建 WebView2 环境失败（HRESULT 0x%08X）。请确认已安装 "
                "Microsoft Edge WebView2 Runtime。" % (hr & 0xFFFFFFFF)
            )

    def _callback(self, iface: str, name: str, spec) -> int:
        cb = ComCallback(iface, {name: spec}, tag=f"{iface}.{name}")
        self._callbacks.append(cb)
        return cb.addr

    def _on_environment(self, this, error_code, env_ptr):
        dbg("env callback error=0x%08X env=0x%X" % (error_code & 0xFFFFFFFF, env_ptr or 0))
        if error_code != 0 or not env_ptr:
            self._error("WebView2 环境回调失败 0x%08X" % (error_code & 0xFFFFFFFF))
            return 0
        self.environment = env_ptr
        try:
            buf = c_wchar_p()
            method(env_ptr, "ICoreWebView2Environment", "BrowserVersionString",
                   byref(buf), argtypes=(POINTER(c_wchar_p),))
            self.version = buf.value or ""
        except Exception:
            self.version = ""

        handler = self._callback(
            "ICoreWebView2CreateCoreWebView2ControllerCompletedHandler",
            "Invoke",
            ((HRESULT, c_void_p), self._on_controller),
        )
        hr = method(
            env_ptr, "ICoreWebView2Environment", "CreateCoreWebView2Controller",
            self.hwnd, handler, argtypes=(c_void_p, c_void_p),
        )
        dbg("CreateCoreWebView2Controller hr=0x%08X" % (hr & 0xFFFFFFFF))
        if (hr & 0xFFFFFFFF) != 0:
            self._error("创建 WebView2 控制器失败 0x%08X" % (hr & 0xFFFFFFFF))
        return 0

    def _on_controller(self, this, error_code, ctrl_ptr):
        dbg("controller callback error=0x%08X ctrl=0x%X" % (error_code & 0xFFFFFFFF, ctrl_ptr or 0))
        if error_code != 0 or not ctrl_ptr:
            self._error("WebView2 控制器回调失败 0x%08X" % (error_code & 0xFFFFFFFF))
            return 0
        self.controller = ctrl_ptr
        try:
            self._configure_controller()
            self._configure_view()
            if self._pending_url:
                url, self._pending_url = self._pending_url, ""
                self.navigate(url)
            elif self._pending_html:
                markup, self._pending_html = self._pending_html, ""
                self.navigate_to_string(markup)
        except Exception as exc:  # pragma: no cover - surfaced to the app
            self._error(f"初始化 WebView2 失败：{exc!r}")
        return 0

    # -------------------------------------------------------------- setup
    def _configure_controller(self) -> None:
        # Hidden until the first paint: the native window keeps showing its own
        # themed background, so startup reads as instant with no white flash.
        method(self.controller, IFACE_CONTROLLER, "IsVisible", c_int(0),
               occurrence=1, argtypes=(c_int,))
        self._apply_bounds()

        ctrl2 = query_interface(self.controller, IFACE_CONTROLLER2) or self.controller
        self._ctrl2 = ctrl2
        a, r, g, b = self.background
        method(ctrl2, IFACE_CONTROLLER2, "DefaultBackgroundColor",
               COREWEBVIEW2_COLOR(a, r, g, b), occurrence=1,
               argtypes=(COREWEBVIEW2_COLOR,))

        ctrl3 = query_interface(self.controller, IFACE_CONTROLLER3)
        if ctrl3:
            method(ctrl3, IFACE_CONTROLLER3, "ShouldDetectMonitorScaleChanges",
                   c_int(1), occurrence=1, argtypes=(c_int,))

        # HTML5 drag & drop of files onto the page (content only; the sandbox
        # never exposes real paths, which is why pick_file() exists too).
        ctrl4 = query_interface(self.controller, "ICoreWebView2Controller4")
        if ctrl4 and self.allow_external_drop:
            try:
                method(ctrl4, "ICoreWebView2Controller4", "AllowExternalDrop",
                       c_int(1), occurrence=1, argtypes=(c_int,))
            except Exception as exc:
                dbg("AllowExternalDrop failed:", exc)

        out = c_void_p()
        method(self.controller, IFACE_CONTROLLER, "CoreWebView2", byref(out),
               argtypes=(POINTER(c_void_p),))
        self.webview = out.value
        if not self.webview:
            raise RuntimeError("CoreWebView2 为空")

        settings_ptr = c_void_p()
        method(self.webview, IFACE_VIEW, "Settings", byref(settings_ptr),
               argtypes=(POINTER(c_void_p),))
        settings = query_interface(settings_ptr.value, IFACE_SETTINGS) or settings_ptr.value
        self._settings(settings)

    def _settings(self, addr: int) -> None:
        def put(name: str, value: int) -> None:
            try:
                method(addr, IFACE_SETTINGS, name, c_int(value), occurrence=1,
                       argtypes=(c_int,))
            except KeyError:
                pass  # older runtime without this interface version

        put("IsScriptEnabled", 1)
        put("IsWebMessageEnabled", 1)
        put("AreDefaultScriptDialogsEnabled", 1)
        put("IsStatusBarEnabled", 0)
        put("IsBuiltInErrorPageEnabled", 1)
        put("AreDevToolsEnabled", 1 if self.devtools else 0)
        put("AreDefaultContextMenusEnabled", 1 if self.context_menu else 0)
        put("AreBrowserAcceleratorKeysEnabled", 1 if self.accelerator_keys else 0)
        put("IsPasswordAutosaveEnabled", 0)
        put("IsGeneralAutofillEnabled", 0)
        put("IsPinchZoomEnabled", 0)
        put("IsSwipeNavigationEnabled", 0)
        put("IsReputationCheckingRequired", 1)
        if self.ncr_region:
            put("IsNonClientRegionSupportEnabled", 1)

    def _configure_view(self) -> None:
        token = c_int64()
        method(self.webview, IFACE_VIEW, "add_WebMessageReceived",
               self._callback("ICoreWebView2WebMessageReceivedEventHandler", "Invoke",
                              ((c_void_p, c_void_p), self._on_web_message)),
               byref(token), argtypes=(c_void_p, POINTER(c_int64)))
        method(self.webview, IFACE_VIEW, "add_NavigationCompleted",
               self._callback("ICoreWebView2NavigationCompletedEventHandler", "Invoke",
                              ((c_void_p, c_void_p), self._on_navigation_completed)),
               byref(token), argtypes=(c_void_p, POINTER(c_int64)))
        method(self.webview, IFACE_VIEW, "add_NewWindowRequested",
               self._callback("ICoreWebView2NewWindowRequestedEventHandler", "Invoke",
                              ((c_void_p, c_void_p), self._on_new_window)),
               byref(token), argtypes=(c_void_p, POINTER(c_int64)))
        method(self.webview, IFACE_VIEW, "add_ProcessFailed",
               self._callback("ICoreWebView2ProcessFailedEventHandler", "Invoke",
                              ((c_void_p, c_void_p), self._on_process_failed)),
               byref(token), argtypes=(c_void_p, POINTER(c_int64)))

        for host, folder in self.mappings:
            try:
                method(self.webview, IFACE_VIEW, "SetVirtualHostNameToFolderMapping",
                       host, folder, c_int(HOST_RESOURCE_ALLOW),
                       argtypes=(c_wchar_p, c_wchar_p, c_int))
            except Exception as exc:
                print(f"[lumo] host mapping {host} failed: {exc!r}", file=sys.stderr)

        # Injected into every document *before* the page's own scripts run, so
        # window.lumo always exists by the time user code touches it.
        for script in self.document_scripts:
            try:
                method(self.webview, IFACE_VIEW, "AddScriptToExecuteOnDocumentCreated",
                       script, None, argtypes=(c_wchar_p, c_void_p))
            except Exception as exc:
                print(f"[lumo] document script failed: {exc!r}", file=sys.stderr)

    # ------------------------------------------------------------- events
    def _on_web_message(self, this, sender, args):
        try:
            buf = c_void_p()
            hr = method(args, "ICoreWebView2WebMessageReceivedEventArgs",
                        "TryGetWebMessageAsString", byref(buf),
                        argtypes=(POINTER(c_void_p),))
            if (hr & 0xFFFFFFFF) == 0 and buf.value:
                payload = ctypes.wstring_at(buf.value)
                ole32.CoTaskMemFree(c_void_p(buf.value))
            else:
                jbuf = c_void_p()
                method(args, "ICoreWebView2WebMessageReceivedEventArgs",
                       "WebMessageAsJson", byref(jbuf), argtypes=(POINTER(c_void_p),))
                payload = ctypes.wstring_at(jbuf.value) if jbuf.value else ""
                if jbuf.value:
                    ole32.CoTaskMemFree(c_void_p(jbuf.value))
            if not payload:
                return 0
            try:
                data = json.loads(payload)
            except ValueError:
                data = payload
            if self.on_message:
                self.on_message(data)
        except Exception as exc:  # pragma: no cover
            print(f"[lumo] message error: {exc!r}", file=sys.stderr)
        return 0

    def _on_navigation_completed(self, this, sender, args):
        ok = c_int(0)
        method(args, "ICoreWebView2NavigationCompletedEventArgs", "IsSuccess",
               byref(ok), argtypes=(POINTER(c_int),))
        success = bool(ok.value)
        uri = ""
        try:
            src = c_void_p()
            method(sender, IFACE_VIEW, "Source", byref(src), argtypes=(POINTER(c_void_p),))
            if src.value:
                uri = ctypes.wstring_at(src.value)
                ole32.CoTaskMemFree(c_void_p(src.value))
        except Exception:
            pass

        if success and not self._ready:
            self._ready = True
            method(self.controller, IFACE_CONTROLLER, "IsVisible", c_int(1),
                   occurrence=1, argtypes=(c_int,))
            for script in self._pending:
                self.execute_js(script)
            self._pending.clear()
            if self.on_ready:
                self.on_ready(self)
        if self.on_navigate:
            self.on_navigate(success, uri)
        return 0

    def _on_process_failed(self, this, sender, args):
        kind = c_int(-1)
        try:
            method(args, "ICoreWebView2ProcessFailedEventArgs", "ProcessFailedKind",
                   byref(kind), argtypes=(POINTER(c_int),))
        except Exception:
            pass
        dbg("process failed, kind =", kind.value)
        if self.on_process_failed:
            try:
                self.on_process_failed(int(kind.value))
            except Exception:
                import traceback

                traceback.print_exc()
        return 0

    def _on_new_window(self, this, sender, args):
        # Keep single-window semantics: hand target=_blank to the real browser.
        handled = c_int(1)
        method(args, "ICoreWebView2NewWindowRequestedEventArgs", "Handled",
               byref(handled), argtypes=(POINTER(c_int),))
        try:
            buf = c_void_p()
            method(args, "ICoreWebView2NewWindowRequestedEventArgs", "Uri",
                   byref(buf), argtypes=(POINTER(c_void_p),))
            if buf.value:
                uri = ctypes.wstring_at(buf.value)
                ole32.CoTaskMemFree(c_void_p(buf.value))
                if uri:
                    os.startfile(uri)  # noqa: S606 - intentional external open
        except Exception as exc:  # pragma: no cover
            print(f"[lumo] new window error: {exc!r}", file=sys.stderr)
        return 0

    # ------------------------------------------------------------- actions
    def _apply_bounds(self) -> None:
        if not self.controller:
            return
        width, height = self._size
        if width <= 0 or height <= 0:
            return
        rect = RECT(0, 0, width, height)
        method(self.controller, IFACE_CONTROLLER, "Bounds", rect, occurrence=1,
               argtypes=(RECT,))

    def resize(self, width: int, height: int) -> None:
        self._size = (max(int(width), 0), max(int(height), 0))
        self._apply_bounds()

    def navigate(self, url: str) -> None:
        # The engine is created asynchronously: remember the URL and let
        # _on_controller perform the first navigation once the view exists.
        if not self.webview:
            self._pending_url = url
            return
        dbg("navigate", url)
        method(self.webview, IFACE_VIEW, "Navigate", url,
               argtypes=(c_wchar_p,))

    def reload(self) -> None:
        if self.webview:
            method(self.webview, IFACE_VIEW, "Reload", argtypes=())

    def navigate_to_string(self, markup: str) -> None:
        """Render in-memory HTML (used when the app is written in pure Python).

        Relative URLs still work because Lumo puts a ``<base>`` pointing at the
        mapped ``app.lumo`` host in front of the markup.
        """
        if not self.webview:
            self._pending_html = markup
            return
        method(self.webview, IFACE_VIEW, "NavigateToString", markup,
               argtypes=(c_wchar_p,))

    def execute_js(self, script: str) -> None:
        if not self.webview:
            return
        if not self._ready:
            self._pending.append(script)
            return
        method(self.webview, IFACE_VIEW, "ExecuteScript", script, None,
               argtypes=(c_wchar_p, c_void_p))

    def eval_async(self, script: str, callback: Callable[[str], None]) -> None:
        """Run JS and hand the JSON result to ``callback``."""

        def done(this, error_code, json_result):
            if callback:
                callback(json_result or "")
            return 0

        if not self.webview:
            return
        handler = self._callback(
            "ICoreWebView2ExecuteScriptCompletedHandler", "Invoke",
            ((HRESULT, c_wchar_p), done),
        )
        method(self.webview, IFACE_VIEW, "ExecuteScript", script, handler,
               argtypes=(c_wchar_p, c_void_p))

    def post(self, payload: Any) -> None:
        """Push a JSON-serialisable object to the page."""
        if not self.webview:
            return
        text = payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False)
        method(self.webview, IFACE_VIEW, "PostWebMessageAsJson", text,
               argtypes=(c_wchar_p,))

    def capture_png(self, path: str) -> bool:
        """Render the current viewport to a PNG through IStream.

        Used by tests and docs; also handy for "export what the user sees".
        """
        if not self.webview:
            return False
        ole32.CreateStreamOnHGlobal.restype = HRESULT
        ole32.CreateStreamOnHGlobal.argtypes = [c_void_p, c_int, POINTER(c_void_p)]
        ole32.GetHGlobalFromStream.restype = HRESULT
        ole32.GetHGlobalFromStream.argtypes = [c_void_p, POINTER(c_void_p)]
        kernel32.GlobalSize.restype = ctypes.c_size_t
        kernel32.GlobalSize.argtypes = [c_void_p]
        kernel32.GlobalLock.restype = c_void_p
        kernel32.GlobalLock.argtypes = [c_void_p]
        kernel32.GlobalUnlock.restype = ctypes.c_int
        kernel32.GlobalUnlock.argtypes = [c_void_p]

        stream = c_void_p()
        if (ole32.CreateStreamOnHGlobal(None, 1, byref(stream)) & 0xFFFFFFFF) != 0:
            return False
        result = {"ok": False}

        def finished(this, error_code):
            try:
                if (error_code & 0xFFFFFFFF) != 0:
                    return 0
                hglobal = c_void_p()
                if (ole32.GetHGlobalFromStream(stream, byref(hglobal)) & 0xFFFFFFFF) != 0:
                    return 0
                size = kernel32.GlobalSize(hglobal)
                ptr = kernel32.GlobalLock(hglobal)
                if ptr and size:
                    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
                    with open(path, "wb") as fh:
                        fh.write(ctypes.string_at(ptr, size))
                    result["ok"] = True
                    kernel32.GlobalUnlock(hglobal)
            except Exception as exc:  # pragma: no cover
                print(f"[lumo] capture failed: {exc!r}", file=sys.stderr)
            return 0

        handler = self._callback(
            "ICoreWebView2CapturePreviewCompletedHandler", "Invoke",
            ((HRESULT,), finished),
        )
        try:
            method(self.webview, IFACE_VIEW, "CapturePreview", c_int(CAPTURE_PNG),
                   stream, handler, argtypes=(c_int, c_void_p, c_void_p))
        except KeyError:
            self._cdp_capture(path)
            return os.path.exists(path)
        # The PNG is written by the completion callback; keep the loop running
        # and the file will be there a frame later.
        return True

    def _cdp_capture(self, path: str) -> None:
        def on_result(this, error_code, result):
            try:
                data = json.loads(result or "{}")
                import base64

                raw = base64.b64decode(data.get("data", ""))
                with open(path, "wb") as fh:
                    fh.write(raw)
            except Exception:
                pass
            return 0

        handler = self._callback(
            "ICoreWebView2CallDevToolsProtocolMethodCompletedHandler", "Invoke",
            ((HRESULT, c_wchar_p), on_result),
        )
        try:
            method(self.webview, IFACE_VIEW, "CallDevToolsProtocolMethod",
                   "Page.captureScreenshot", "{}", handler,
                   argtypes=(c_wchar_p, c_wchar_p, c_void_p))
        except Exception:
            pass

    def open_devtools(self) -> None:
        if self.webview:
            method(self.webview, IFACE_VIEW, "OpenDevToolsWindow", argtypes=())

    def call_cdp(self, name: str, params: str = "{}", callback: Callable[[str], None] | None = None) -> None:
        """Run a DevTools Protocol method (used by tests and diagnostics)."""

        def done(this, error_code, result):
            if callback:
                callback(result or "")
            return 0

        if not self.webview:
            return
        handler = self._callback(
            "ICoreWebView2CallDevToolsProtocolMethodCompletedHandler", "Invoke",
            ((HRESULT, c_wchar_p), done),
        )
        method(self.webview, IFACE_VIEW, "CallDevToolsProtocolMethod",
               name, params, handler, argtypes=(c_wchar_p, c_wchar_p, c_void_p))

    def set_visible(self, visible: bool) -> None:
        if self.controller:
            method(self.controller, IFACE_CONTROLLER, "IsVisible",
                   c_int(1 if visible else 0), occurrence=1, argtypes=(c_int,))

    def notify_position_changed(self) -> None:
        if self.controller:
            method(self.controller, IFACE_CONTROLLER, "NotifyParentWindowPositionChanged",
                   argtypes=())

    def focus(self) -> None:
        if self.controller:
            method(self.controller, IFACE_CONTROLLER, "MoveFocus",
                   c_int(1), argtypes=(c_int,))  # COREWEBVIEW2_MOVE_FOCUS_REASON_PROGRAMMATIC

    def close(self) -> None:
        if self.controller:
            try:
                method(self.controller, IFACE_CONTROLLER, "Close", argtypes=())
            except Exception:
                pass
            self.controller = 0
            self.webview = 0

    # -------------------------------------------------------------- errors
    def _error(self, message: str) -> None:
        self._failed = True
        if self.on_error:
            self.on_error(message)
        else:  # pragma: no cover - last resort
            print(f"[lumo] {message}", file=sys.stderr)


class _IStreamVtbl(ctypes.Structure):
    pass


def _save_stream_to_file(stream_ptr: int, path: str) -> None:
    """Drain a COM IStream into ``path`` using SHCreateStreamOnFile-free I/O."""
    import struct

    # IStream::Read lives at slot 3; we read the whole stream in 64 KiB chunks.
    read_slot = 3
    table = ctypes.cast(c_void_p(stream_ptr), POINTER(POINTER(c_void_p)))[0]
    read_fn = ctypes.WINFUNCTYPE(HRESULT, c_void_p, c_void_p, ctypes.c_ulong, POINTER(ctypes.c_ulong))(
        table[read_slot]
    )
    chunks = []
    buffer = ctypes.create_string_buffer(65536)
    while True:
        read_count = ctypes.c_ulong(0)
        hr = read_fn(stream_ptr, buffer, 65536, byref(read_count))
        if (hr & 0xFFFFFFFF) != 0 or read_count.value == 0:
            break
        chunks.append(buffer.raw[: read_count.value])
    with open(path, "wb") as fh:
        fh.write(b"".join(chunks))


__all__ = ["WebViewHost", "runtime_version", "loader_path", "COREWEBVIEW2_COLOR"]
