"""The application object: the whole public entry point.

The shortest possible Lumo app is three lines::

    from lumo import App
    App("你好").run()

Everything else is optional: HTML files, Python components, exposed functions,
reactive state, routing, tray, dev mode.
"""

from __future__ import annotations

import base64
import json
import mimetypes
import os
import sys
import traceback
from typing import Any, Callable

from . import _shell
from . import _win32 as w32
from ._edge import runtime_version
from ._paths import app_data_dir
from .bridge import Bridge, State
from .html import Raw, Tag, document, h, raw
from .window import Window

DEFAULT_ACCENT = "#5eead4"


class Store(dict):
    """Tiny persistent key/value store, exposed to JS as ``lumo.store``."""

    def __init__(self, path: str) -> None:
        super().__init__()
        self.path = path
        try:
            with open(path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            if isinstance(data, dict):
                self.update(data)
        except (OSError, ValueError):
            pass

    def __setitem__(self, key: str, value: Any) -> None:
        super().__setitem__(key, value)
        self._flush()

    def update(self, *args: Any, **kwargs: Any) -> None:  # type: ignore[override]
        super().update(*args, **kwargs)
        self._flush()

    def _flush(self) -> None:
        try:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(dict(self), fh, ensure_ascii=False, indent=1)
            os.replace(tmp, self.path)
        except OSError:
            pass


class App:
    """Owns one window, one bridge and the process message loop."""

    def __init__(
        self,
        title: str = "Lumo",
        size: tuple[int, int] = (1120, 720),
        *,
        theme: str = "dark",
        accent: str = DEFAULT_ACCENT,
        transparent: bool = True,
        frameless: bool = True,
        resizable: bool = True,
        min_size: tuple[int, int] | None = None,
        ui: str | None = None,
        start: str | None = None,
        dev: bool | None = None,
        version: str = "0.1.0",
        profile: str | None = None,
        titlebar: bool | None = None,
        glass: str = "auto",
        shape: Any = None,
        widget: bool = False,
        icon: str | None = None,
        opacity: float = 1.0,
        click_through: bool = False,
        single_instance: bool = False,
        remember_window: bool = True,
    ) -> None:
        self.title = title
        self.version = version
        self.theme = theme
        self.accent = accent
        self.transparent = transparent
        self.glass = glass
        self.frameless = frameless
        self.resizable = resizable
        self.size = size
        # Never demand a minimum bigger than the window itself: that silently
        # inflates small widgets to the minimum size on creation.
        self.min_size = min_size or (min(420, int(size[0])), min(300, int(size[1])))
        self.titlebar = (not widget) if titlebar is None else titlebar
        self.widget = widget
        self.shape = shape
        self.icon = icon
        self.opacity = float(opacity)
        self.click_through = click_through
        # A shaped window shows the desktop outside its region, so the system
        # backdrop (which always paints the full rectangle) has to go.
        if shape and glass == "auto":
            glass = "none"
        self.dev = _detect_dev() if dev is None else dev
        self.profile_name = profile or _safe_name(title)
        self.bridge = Bridge()
        self.store = Store(str(app_data_dir(self.profile_name) / "store.json"))
        self.window: Window | None = None
        self._routes: dict[str, Callable[[], Any]] = {}
        self._ready_hooks: list[Callable[[], None]] = []
        self._pending_timers: list[tuple[int, Callable[[], None]]] = []
        self._body: Any = None
        self._running = False
        self._quit = False

        # windows / shell integration
        self._windows: list[Window] = []
        self._shell_window: _shell.MessageWindow | None = None
        self._tray: _shell.Tray | None = None
        self._hotkeys: dict[int, tuple[str, Callable[[], None]]] = {}
        self._hotkey_next = 1
        self._instance: _shell.SingleInstance | None = None
        self.single_instance = single_instance
        self.remember_window = remember_window

        # ``ui`` accepts a directory; ``start`` accepts a file inside it.
        self.ui_dir = _resolve_dir(ui)
        self.start_page = start
        if self.ui_dir and self.start_page is None and os.path.isfile(
            os.path.join(self.ui_dir, "index.html")
        ):
            self.start_page = "index.html"

        self._install_routes()

    # ------------------------------------------------------------------ state
    def state(self, value: Any = None, name: str | None = None) -> State:
        """A reactive value mirrored to ``lumo.state.<name>`` in JavaScript."""
        return self.bridge.state(value, name)

    def expose(self, fn: Callable | None = None, *, name: str | None = None):
        """Expose a Python function to JavaScript.

        ``lumo.call('name', ...)`` returns a Promise in the page.
        """
        return self.bridge.expose(fn, name=name)

    def on(self, event: str, fn: Callable | None = None):
        """Subscribe to a runtime event (``ready``, ``close``, custom emits)."""
        if event == "ready":
            if fn is None:
                return lambda f: self._add_ready(f)
            return self._add_ready(fn)
        return self.bridge.on(event, fn) if fn is not None else (lambda f: self.bridge.on(event, f))

    def _add_ready(self, fn: Callable) -> Callable:
        self._ready_hooks.append(fn)
        return fn

    def emit(self, event: str, payload: Any = None) -> None:
        """Push an event to JavaScript (``lumo.on(event, fn)``)."""
        self.bridge.emit(event, payload)

    def every(self, ms: int, fn: Callable[[], None]) -> int:
        """Call ``fn`` on the UI thread every ``ms`` milliseconds."""
        if self.window is not None:
            return self.window.every(ms, fn)
        self._pending_timers.append((int(ms), fn))
        return -1

    def call_soon(self, fn: Callable[[], None]) -> None:
        """Schedule ``fn`` on the UI thread from any thread."""
        if self.window is not None:
            self.window.call_soon(fn)

    # ----------------------------------------------------------------- routes
    def _install_routes(self) -> None:
        self.bridge.expose(lambda path="/": self._render_route(path), name="$route")

    def page(self, path: str = "/"):
        """Register a Python-rendered page.

            @app.page("/")
            def home():
                return h.div(class_="page")[h.h1("你好")]
        """

        def register(fn: Callable[[], Any]) -> Callable[[], Any]:
            self._routes[path] = fn
            return fn

        return register

    def _render_route(self, path: str) -> dict:
        fn = self._routes.get(path) or self._routes.get("/")
        if fn is None:
            return {"html": self._body_html(), "route": path}
        try:
            body = fn()
        except Exception as exc:  # pragma: no cover - developer error
            traceback.print_exc()
            return {"html": f'<pre class="lumo-error">{exc}</pre>', "route": path}
        return {"html": _as_html(body, self.bridge), "route": path}

    # ---------------------------------------------------------------- content
    def render(self, body: Any) -> "App":
        """Set the page body from a Tag / HTML string / callable."""
        self._body = body
        return self

    def _body_html(self) -> str:
        body = self._body
        if body is None:
            return _welcome(self)
        if callable(body):
            body = body()
        return _as_html(body, self.bridge)

    def document_html(self) -> str:
        """The full HTML for Python-rendered apps."""
        title = self.title
        if self._routes:
            body = self._render_route("/").get("html", "")
        else:
            body = self._body_html()
        return (
            f'<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">'
            f'<meta name="viewport" content="width=device-width,initial-scale=1">'
            f"<base href=\"https://app.lumo/\"><title>{title}</title></head>"
            f'<body class="lumo-root"><div id="lumo-app">{body}</div></body></html>'
        )

    # ------------------------------------------------------------------ lifecycle
    def run(
        self,
        *,
        auto_exit: float | None = None,
        screenshot: str | None = None,
    ) -> int:
        """Create the window and enter the native message loop.

        ``auto_exit``/``screenshot`` exist for automated checks: the app closes
        itself after N seconds, optionally saving a PNG of its own viewport.
        """
        if sys.platform != "win32":  # pragma: no cover - Windows first
            raise RuntimeError("Lumo 目前仅支持 Windows")
        if runtime_version() is None:
            self._show_fatal(
                "未检测到 Microsoft Edge WebView2 Runtime。\n\n"
                "Windows 11 与绝大多数 Windows 10 已内置；\n"
                "如缺失请安装：https://developer.microsoft.com/microsoft-edge/webview2/"
            )
            return 2

        if self.single_instance and not self._acquire_instance():
            return 0

        window = self.new_window()
        if window is None:
            return 1

        for ms, fn in self._pending_timers:
            window.every(ms, fn)
        self._pending_timers.clear()

        if auto_exit:
            self._auto = {"shot": screenshot}
            w32.SetTimer(window.native.handle, 99, int(auto_exit * 1000), None)

        self._running = True
        try:
            w32.run_message_loop()
        finally:
            self._running = False
        return 0

    def _on_auto_timer(self) -> None:
        """Timer 99: capture, then close a moment later."""
        shot = (getattr(self, "_auto", None) or {}).get("shot")
        if shot and self.window:
            ok = self.window.screenshot(shot)
            print(f"[lumo] screenshot {shot} ok={ok}", file=sys.stderr, flush=True)
        if self.window and self.window.native:
            w32.SetTimer(self.window.native.handle, 98, 900, None)

    def quit(self) -> None:
        """Close every window and leave the message loop."""
        self._quit = True
        for window in list(self._windows):
            if window.native:
                try:
                    window.native.close()
                except Exception:  # pragma: no cover
                    pass
        self._windows.clear()
        self.window = None
        self._teardown_shell()

    def _teardown_shell(self) -> None:
        if self._tray is not None:
            try:
                self._tray.close()
            except Exception:  # pragma: no cover
                pass
            self._tray = None
        if self._shell_window is not None:
            for key_id in list(self._hotkeys):
                try:
                    _shell.UnregisterHotKey(self._shell_window.hwnd, key_id)
                except Exception:  # pragma: no cover
                    pass
            self._hotkeys.clear()
            try:
                self._shell_window.close()
            except Exception:  # pragma: no cover
                pass
            self._shell_window = None
        if self._instance is not None:
            try:
                self._instance.close()
            except Exception:  # pragma: no cover
                pass
            self._instance = None

    def _window_ready(self, window: Window) -> None:
        for hook in list(self._ready_hooks):
            try:
                hook()
            except Exception as exc:  # pragma: no cover
                traceback.print_exc()
                self.bridge.report_python_error("@app.on('ready')", exc)

    def _request_close(self, window: Window) -> None:
        """Give user code a chance to veto, then destroy."""
        window.request_close()

    def _window_closed(self, window: Window) -> None:
        if window in self._windows:
            self._windows.remove(window)
        if self.window is window:
            self.window = self._windows[0] if self._windows else None
        if not self._windows:
            self.quit()

    # ------------------------------------------------------------- multi window
    def new_window(
        self,
        *,
        title: str | None = None,
        size: tuple[int, int] | None = None,
        start: str | None = None,
        ui: str | None = None,
        state_name: str | None = None,
        **kwargs: Any,
    ) -> Window | None:
        """Open another window sharing this app's state, functions and events."""
        window = Window(
            self,
            title=title or self.title,
            size=size or self.size,
            min_size=kwargs.pop("min_size", self.min_size),
            resizable=kwargs.pop("resizable", self.resizable),
            frameless=kwargs.pop("frameless", self.frameless),
            transparent=kwargs.pop("transparent", self.transparent),
            theme=kwargs.pop("theme", self.theme),
            accent=kwargs.pop("accent", self.accent),
            start_page=start if start is not None else self.start_page,
            ui_dir=self._resolve_ui(ui),
            dev=self.dev,
            titlebar=kwargs.pop("titlebar", self.titlebar),
            state_name=state_name or title,
            shape=kwargs.pop("shape", self.shape),
            widget=kwargs.pop("widget", self.widget),
            icon=kwargs.pop("icon", self.icon),
            opacity=kwargs.pop("opacity", self.opacity),
            click_through=kwargs.pop("click_through", self.click_through),
        )
        try:
            window.create()
        except Exception as exc:  # pragma: no cover
            traceback.print_exc()
            self._show_fatal(f"创建窗口失败：{exc}")
            return None
        self._windows.append(window)
        if self.window is None:
            self.window = window
        window.persist_state = self.remember_window
        if not self.start_page and not self._routes and self._body is None:
            self._body = _welcome(self)
        window.start()
        self._boot_content(window)
        self._ensure_shell()
        return window

    def _resolve_ui(self, ui: str | None) -> str | None:
        if ui is None:
            return self.ui_dir
        return _resolve_dir(ui)

    def window_by_id(self, window_id: str) -> Window | None:
        for window in self._windows:
            if window.window_id == window_id:
                return window
        return None

    # ------------------------------------------------------------------ assets
    def asset_url(self, path: str) -> str:
        """Turn a local file into something the page can load.

        Files inside the UI directory are served over the virtual host; anything
        else is inlined as a data URL, so single-file apps can ship images too.
        """
        if not path:
            return path
        if "://" in path or path.startswith("data:"):
            return path
        resolved = os.path.abspath(path)
        if self.ui_dir:
            root = os.path.abspath(self.ui_dir)
            if resolved == root or resolved.startswith(root + os.sep):
                rel = os.path.relpath(resolved, root).replace(os.sep, "/")
                return f"https://app.lumo/{rel}"
        if os.path.isfile(resolved):
            try:
                with open(resolved, "rb") as fh:
                    payload = fh.read()
            except OSError:
                return path
            mime = mimetypes.guess_type(resolved)[0] or "application/octet-stream"
            return f"data:{mime};base64,{base64.b64encode(payload).decode('ascii')}"
        return path

    def image(self, path: str, **attrs: Any) -> Any:
        """``<img>`` pointing at a local file (see :meth:`asset_url`)."""
        return h.img(src=self.asset_url(path), **attrs)

    def _boot_content(self, window: Window) -> None:
        if window.start_page:
            return
        if self._routes or self._body is not None:
            window.load_html(window.document(self.document_html()))

    # ---------------------------------------------------------- single instance
    def _acquire_instance(self) -> bool:
        """True when this process owns the app; False means "already running"."""
        self._instance = _shell.SingleInstance(self.profile_name)
        if self._instance.is_first:
            return True
        self._instance.signal_running_instance()
        print("[lumo] 已有实例在运行，已通知它到前台", file=sys.stderr, flush=True)
        self._instance.close()
        self._instance = None
        return False

    # ------------------------------------------------------------ shell extras
    def _ensure_shell(self) -> _shell.MessageWindow:
        if self._shell_window is not None:
            return self._shell_window
        self._shell_window = _shell.MessageWindow()
        self._shell_window.hook(_shell.WM_HOTKEY, self._on_hotkey)
        if self._instance is not None:
            self._shell_window.hook(self._instance.activate_message, self._on_activate)
        return self._shell_window

    def _on_activate(self, wparam: int, lparam: int) -> None:
        window = self.window
        if window and window.native:
            w32.BringWindowToTop(window.native.handle)
            w32.SetForegroundWindow(window.native.handle)

    def _on_hotkey(self, wparam: int, lparam: int) -> None:
        entry = self._hotkeys.get(int(wparam))
        if entry is None:
            return
        _spec, fn = entry
        try:
            fn()
        except Exception as exc:
            traceback.print_exc()
            self.bridge.report_python_error(f"快捷键 {_spec}", exc)

    def hotkey(self, spec: str, fn: Callable[[], None]) -> str:
        """Register a system-wide hotkey, e.g. ``"Ctrl+Shift+Space"``."""
        shell_win = self._ensure_shell()
        mods, vk = _shell.parse_hotkey(spec)
        key_id = self._hotkey_next
        self._hotkey_next += 1
        if not _shell.RegisterHotKey(shell_win.hwnd, key_id, mods, vk):
            raise RuntimeError(f"快捷键被系统或其他程序占用：{spec}")
        self._hotkeys[key_id] = (spec, fn)
        return spec

    def _owner_hwnd(self) -> int:
        return self.window.native.handle if self.window and self.window.native else 0

    def pick_file(
        self,
        filters: Any = None,
        *,
        multiple: bool = False,
        initial: str = "",
        title: str = "打开文件",
    ) -> Any:
        """System open dialog.  Returns a path, a list (multiple) or None."""
        result = _shell.open_file(
            _normalize_filters(filters),
            multiple=multiple,
            initial=initial,
            title=title,
            owner=self._owner_hwnd(),
        )
        if not result:
            return None
        return result if multiple else result[0]

    def pick_folder(self, *, initial: str = "", title: str = "选择文件夹") -> str | None:
        return _shell.pick_folder(initial=initial, title=title, owner=self._owner_hwnd())

    def save_file(
        self,
        filters: Any = None,
        *,
        default_name: str = "",
        initial: str = "",
        title: str = "保存文件",
    ) -> str | None:
        return _shell.save_file(
            _normalize_filters(filters),
            default_name=default_name,
            initial=initial,
            title=title,
            owner=self._owner_hwnd(),
        )

    # ---------------------------------------------------------------- clipboard
    @property
    def clipboard(self) -> str:
        return _shell.get_clipboard_text()

    @clipboard.setter
    def clipboard(self, text: str) -> None:
        _shell.set_clipboard_text(text)

    # -------------------------------------------------------------------- tray
    def tray(
        self,
        menu: Any = None,
        *,
        tooltip: str | None = None,
        on_activate: Callable[[], None] | None = None,
    ) -> _shell.Tray:
        """Create (or update) the notification-area icon."""
        if self._tray is None:
            self._tray = _shell.Tray(tooltip or self.title, _accent_rgb(self.accent))
        if tooltip:
            self._tray.set_tooltip(tooltip)
        if menu is not None:
            self._tray.menu(menu)
        if on_activate is not None:
            self._tray.on_activate(on_activate)
        return self._tray

    def notify(self, title: str, message: str) -> bool:
        """System notification (balloon through the tray icon)."""
        tray = self.tray(tooltip=self.title)
        return tray.notify(title, message)

    def _fatal(self, message: str) -> None:
        self._show_fatal(message)
        self.quit()

    def _show_fatal(self, message: str) -> None:  # pragma: no cover - UI path
        print(f"[lumo] {message}", file=sys.stderr, flush=True)
        try:
            w32.MessageBoxW(None, message, "Lumo", 0x10)
        except Exception:
            pass

    # ------------------------------------------------------------------ extras
    def toast(self, message: str, kind: str = "info") -> None:
        if self.window:
            self.window.toast(message, kind)

    def screenshot(self, path: str) -> bool:
        return bool(self.window and self.window.screenshot(path))


# ------------------------------------------------------------------ helpers
def _normalize_filters(filters: Any) -> list[tuple[str, str]] | None:
    """Accept a dict, ``(label, pattern)`` pairs, or ``"标签|*.png"`` strings."""
    if not filters:
        return None
    if isinstance(filters, dict):
        pairs = list(filters.items())
    else:
        pairs = []
        for item in filters:
            if isinstance(item, (tuple, list)) and len(item) == 2:
                pairs.append((str(item[0]), str(item[1])))
            elif isinstance(item, str):
                if "|" in item:
                    label, pattern = item.split("|", 1)
                    pairs.append((label.strip(), pattern.strip()))
                else:
                    pairs.append(("文件", item))
    return [(label, pattern) for label, pattern in pairs] or None


def _accent_rgb(hex_color: str) -> tuple[int, int, int]:
    try:
        value = str(hex_color).lstrip("#")
        return int(value[0:2], 16), int(value[2:4], 16), int(value[4:6], 16)
    except Exception:  # pragma: no cover
        return (94, 234, 212)


def _as_html(node: Any, bridge: Any) -> str:
    if isinstance(node, Tag):
        return node.render(bridge)
    if isinstance(node, Raw):
        return str(node)
    return str(node)


def _detect_dev() -> bool:
    if os.environ.get("LUMO_DEV") in ("1", "true", "yes"):
        return True
    return "--dev" in sys.argv


def _safe_name(title: str) -> str:
    cleaned = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in title)
    return cleaned.strip("_") or "Lumo"


def _resolve_dir(path: str | None) -> str | None:
    """Find a UI directory relative to the cwd, the script, or the frozen bundle."""
    if not path:
        return None
    candidates = [path]
    # ``ui="ui"`` should work no matter which directory the app was launched
    # from, so also resolve next to the entry script.
    if sys.argv and sys.argv[0]:
        try:
            candidates.append(os.path.join(os.path.dirname(os.path.abspath(sys.argv[0])), path))
        except OSError:
            pass
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.append(os.path.join(meipass, path))
    if getattr(sys, "frozen", False):
        candidates.append(os.path.join(os.path.dirname(sys.executable), path))
    for candidate in candidates:
        resolved = os.path.abspath(candidate)
        if os.path.isdir(resolved):
            return resolved
        if os.path.isfile(resolved):
            return os.path.dirname(resolved)
    return None


def _welcome(app: App) -> str:
    return raw(
        f"""
<section class="lumo-hero">
  <div class="lumo-hero-badge">LUMO {app.version}</div>
  <h1 class="lumo-hero-title">{app.title}</h1>
  <p class="lumo-hero-sub">用一个 Python 文件，写出原生质感的桌面界面。</p>
  <div class="lumo-hero-grid">
    <div class="lumo-card"><h3>1 · 写界面</h3>
      <p>在 <code>ui/index.html</code> 里写 HTML / CSS / JS，或在 Python 里用 <code>h.div(...)</code>。</p></div>
    <div class="lumo-card"><h3>2 · 接逻辑</h3>
      <p><code>@app.expose</code> 暴露函数，页面里 <code>await lumo.call('名字')</code>。</p></div>
    <div class="lumo-card"><h3>3 · 打包</h3>
      <p><code>lumo build</code> 输出一个 exe，双击即开。</p></div>
  </div>
  <p class="lumo-hero-foot">引擎 WebView2 · 零第三方依赖 · 原生标题栏与动效</p>
</section>
"""
    )


__all__ = ["App", "DEFAULT_ACCENT"]
