"""A Lumo window: native frame + Chromium engine + Python bridge, in one object.

Startup order matters for the "instant" feel:

1. create the native window (≈1 ms) and show it with a themed background,
2. start WebView2 hidden while the engine warms up,
3. navigate, then reveal the webview on the first successful paint.

The user never sees a white flash, and the window is interactive immediately.
"""

from __future__ import annotations

import json
import os
import sys
import time
from collections import deque
from typing import Any, Callable

from . import _shell
from . import _win32 as w32
from ._edge import WebViewHost, runtime_version
from ._paths import app_data_dir, resource
from .bridge import Bridge
from .theme import css_variables

WM_LUMO_TASK = w32.WM_APP + 1

_WINDOW_CSS = """
/*__LUMO_BG__*/
/* With a real backdrop the page tint over it keeps text readable; without one
   (solid / shaped windows) the page itself must be the background. */
html.lumo-host.lumo-transparent body {
  background: color-mix(in srgb, var(--lumo-canvas) 78%, transparent);
}
html.lumo-host { --lumo-titlebar-h: 44px; }
html.lumo-host body { margin: 0; padding-top: var(--lumo-titlebar-h); box-sizing: border-box; }
html.lumo-host.lumo-no-titlebar body { padding-top: 0; }
#lumo-titlebar {
  position: fixed; inset: 0 0 auto 0; height: var(--lumo-titlebar-h); z-index: 2147483000;
  display: flex; align-items: center; gap: 10px; padding: 0 8px 0 14px;
  font: 500 12.5px/1 var(--lumo-font); color: var(--lumo-text-2);
  -webkit-user-select: none; user-select: none; app-region: drag; -webkit-app-region: drag;
}
#lumo-titlebar .lumo-tb-mark { width: 11px; height: 11px; border-radius: 3.5px;
  background: linear-gradient(135deg, var(--lumo-accent), var(--lumo-accent-2));
  box-shadow: 0 0 12px color-mix(in srgb, var(--lumo-accent) 55%, transparent); flex: 0 0 auto; }
#lumo-titlebar .lumo-tb-title { flex: 1; overflow: hidden; text-overflow: ellipsis;
  white-space: nowrap; letter-spacing: .01em; }
#lumo-titlebar .lumo-tb-actions { display: flex; gap: 2px; app-region: no-drag;
  -webkit-app-region: no-drag; }
#lumo-titlebar button.lumo-tb-btn {
  width: 34px; height: 30px; border: 0; padding: 0; border-radius: 8px;
  background: transparent; color: var(--lumo-text-2); display: grid; place-items: center;
  cursor: default; transition: background .14s ease, color .14s ease;
}
#lumo-titlebar button.lumo-tb-btn:hover { background: var(--lumo-surface-2); color: var(--lumo-text); }
#lumo-titlebar button.lumo-tb-btn.lumo-tb-close:hover { background: #e5484d; color: #fff; }
#lumo-titlebar svg { width: 12px; height: 12px; stroke: currentColor; stroke-width: 1.15;
  fill: none; shape-rendering: geometricPrecision; }
.lumo-resize { position: fixed; z-index: 2147483100; app-region: no-drag; }
.lumo-resize[data-edge="n"] { top: 0; left: 8px; right: 8px; height: 5px; cursor: ns-resize; }
.lumo-resize[data-edge="s"] { bottom: 0; left: 8px; right: 8px; height: 5px; cursor: ns-resize; }
.lumo-resize[data-edge="w"] { left: 0; top: 8px; bottom: 8px; width: 5px; cursor: ew-resize; }
.lumo-resize[data-edge="e"] { right: 0; top: 8px; bottom: 8px; width: 5px; cursor: ew-resize; }
.lumo-resize[data-edge="nw"] { left: 0; top: 0; width: 10px; height: 10px; cursor: nwse-resize; }
.lumo-resize[data-edge="ne"] { right: 0; top: 0; width: 10px; height: 10px; cursor: nesw-resize; }
.lumo-resize[data-edge="sw"] { left: 0; bottom: 0; width: 10px; height: 10px; cursor: nesw-resize; }
.lumo-resize[data-edge="se"] { right: 0; bottom: 0; width: 10px; height: 10px; cursor: nwse-resize; }
html.lumo-maximized .lumo-resize { display: none; }
"""


class Window:
    """One native window hosting one web view."""

    def __init__(
        self,
        app: Any,
        *,
        title: str | None = None,
        size: tuple[int, int] = (1120, 720),
        min_size: tuple[int, int] = (420, 300),
        resizable: bool = True,
        frameless: bool = True,
        transparent: bool = True,
        background: str | None = None,
        theme: str = "dark",
        accent: str = "#5eead4",
        start_page: str | None = None,
        ui_dir: str | None = None,
        dev: bool = False,
        devtools: bool = False,
        titlebar: bool = True,
        state_name: str | None = None,
        shape: Any = None,
        widget: bool = False,
        icon: str | None = None,
        opacity: float = 1.0,
        click_through: bool = False,
    ) -> None:
        self.app = app
        self.title = title or app.title
        self.size = size
        self.min_size = min_size
        self.resizable = resizable
        self.frameless = frameless
        self.transparent = transparent
        self.theme = theme
        self.accent = accent
        self.dev = dev
        self.devtools = devtools or dev
        self.show_titlebar = titlebar
        self.shape = shape
        self.widget = widget
        self.icon = icon
        self.opacity = float(opacity)
        self.click_through = click_through
        self.background = background or ("#080a10" if theme != "light" else "#f7f8fc")
        self.start_page = start_page
        self.ui_dir = ui_dir

        self.native: w32.NativeWindow | None = None
        self.webview: WebViewHost | None = None
        self.bridge: Bridge = app.bridge

        self._tasks: deque[Callable[[], None]] = deque()
        self._started = 0.0
        self._ok = False
        self._title_pushed = False
        self._watcher: dict[str, float] = {}
        self._timers: dict[int, Callable[[], None]] = {}
        self._next_timer = 100
        self._closed = False
        self.glass = "none"
        self.window_id = f"w{id(self):x}"
        self._crashes = 0
        self._last_crash = 0.0
        self.navigations = 0
        self.persist_state = True
        self._state_name = state_name or "".join(
            ch if ch.isalnum() or ch in "-_." else "_" for ch in self.title
        ) or "window"

    # ------------------------------------------------------------------ create
    def create(self) -> "Window":
        w32.set_process_dpi_aware()
        self.native = w32.NativeWindow(
            self.title,
            int(self.size[0]),
            int(self.size[1]),
            resizable=self.resizable,
            background=self.background,
            min_size=self.min_size,
            paint_background=not self.transparent,
            emulate_maximize=self.transparent,
        )
        hwnd = self.native.handle

        if self.widget:
            # A desktop widget: no taskbar entry, always on top.
            w32.set_tool_window(hwnd, True)
            self.native.set_topmost(True)
        if self.icon:
            handle = _shell.icon_from_file(self.icon, 0)
            if handle:
                w32.set_window_icon(hwnd, handle)
        if self.opacity < 1.0:
            w32.set_opacity(hwnd, self.opacity)
        if self.click_through:
            w32.set_click_through(hwnd, True)

        if self.frameless:
            # Keep the native frame in the window manager's eyes (snap, shadow,
            # native animations) but draw every pixel ourselves.
            w32.set_dark_titlebar(hwnd, self.theme != "light")
            w32.set_corner_preference(hwnd, w32.DWMWCP_ROUND)
            w32.set_border_color(hwnd, None)
            if self.transparent:
                self.glass = w32.enable_glass(
                    hwnd,
                    w32.DWMSBT_TRANSIENTWINDOW,
                    strategy=os.environ.get("LUMO_GLASS", getattr(self.app, "glass", "auto")),
                )
            else:
                self.glass = "none"
        elif self.theme != "light":
            w32.set_dark_titlebar(hwnd, True)

        mappings = [("lumo.app", str(resource("runtime")))]
        if self.ui_dir and os.path.isdir(self.ui_dir):
            mappings.append(("app.lumo", os.path.abspath(self.ui_dir)))

        profile = app_data_dir(getattr(self.app, "profile_name", "Lumo")) / "WebView2"
        self.webview = WebViewHost(
            hwnd,
            str(profile),
            background=(0, 0, 0, 0) if self.transparent else (255, 8, 10, 16),
            devtools=self.devtools,
            context_menu=self.dev,
            accelerator_keys=self.dev,
            mappings=mappings,
            document_scripts=self._runtime_scripts(),
            on_ready=self._on_ready,
            on_message=self._on_message,
            on_navigate=self._on_navigate,
            on_error=self._on_error,
            on_process_failed=self._on_process_failed,
            allow_external_drop=True,
        )

        self.native.hook(w32.WM_SIZE, self._on_size)
        self.native.hook(w32.WM_TIMER, self._on_timer)
        self.native.hook(WM_LUMO_TASK, self._on_task)
        self.native.on_destroy = self._on_destroy
        # Alt+F4 and the taskbar menu arrive as WM_CLOSE; run the same veto as
        # the in-page close button so "有未保存内容" works everywhere.
        self.native.on_close_request = lambda: not self._close_vetoed()

        width, height = self.native.client_size()
        self.webview.resize(width, height)
        self._install_builtins()
        if self.shape:
            self.native.set_shape(self.shape)
        return self

    def _install_builtins(self) -> None:
        """System endpoints used by the injected runtime (``lumo.call('$x')``).

        Window-level commands act on the window that *called*, not on whichever
        window was created last, so multiple windows behave independently.
        """
        bridge = self.bridge
        bridge.expose(lambda: self._origin()._window_action("minimize"), name="$minimize")
        bridge.expose(lambda: self._origin()._window_action("maximize"), name="$maximize")
        bridge.expose(lambda: self._origin()._window_action("close"), name="$close")
        bridge.expose(lambda: self._origin()._window_action("drag"), name="$drag")
        bridge.expose(lambda edge="": self._origin()._window_action("resize", edge), name="$resize")
        bridge.expose(lambda: self._origin()._window_action("devtools"), name="$devtools")
        bridge.expose(lambda: self._origin()._window_action("reload"), name="$reload")
        bridge.expose(self.state_map, name="$state")
        bridge.expose(lambda: self._origin()._info(), name="$info")
        bridge.expose(lambda: self._origin().is_maximized(), name="$isMaximized")
        bridge.expose(bridge.route_event, name="$evt")
        bridge.expose(self._store_get, name="$storeGet")
        bridge.expose(self._store_set, name="$storeSet")
        bridge.expose(lambda title="": self._origin().set_title(title), name="$setTitle")
        bridge.expose(self._cmd_pick_file, name="$pickFile")
        bridge.expose(self._cmd_pick_folder, name="$pickFolder")
        bridge.expose(self._cmd_save_file, name="$saveFile")
        bridge.expose(self._cmd_clip_read, name="$clipRead")
        bridge.expose(self._cmd_clip_write, name="$clipWrite")
        bridge.expose(self._cmd_notify, name="$notify")
        bridge.expose(self._cmd_new_window, name="$newWindow")
        bridge.bind(send=self._post, call_later=self.call_soon, window_id=self.window_id)

    # ------------------------------------------------------------ shell commands
    def _origin(self) -> "Window":
        """The window whose page issued the current command."""
        wid = self.bridge.origin
        if wid and self.app is not None:
            other = self.app.window_by_id(wid)
            if other is not None:
                return other
        return self

    def _cmd_pick_file(self, filters=None, multiple=False, initial="", title="打开文件"):
        if self.app is None:
            return None
        return self.app.pick_file(filters, multiple=bool(multiple), initial=initial, title=title)

    def _cmd_pick_folder(self, initial="", title="选择文件夹"):
        if self.app is None:
            return None
        return self.app.pick_folder(initial=initial, title=title)

    def _cmd_save_file(self, filters=None, default_name="", initial="", title="保存文件"):
        if self.app is None:
            return None
        return self.app.save_file(
            filters, default_name=default_name, initial=initial, title=title
        )

    def _cmd_clip_read(self) -> str:
        return _shell.get_clipboard_text()

    def _cmd_clip_write(self, text: str = "") -> bool:
        return _shell.set_clipboard_text(str(text or ""))

    def _cmd_notify(self, title: str = "", message: str = "") -> bool:
        if self.app is None:
            return False
        return self.app.notify(str(title or self.title), str(message or ""))

    def _cmd_new_window(self, title=None, width=900, height=640, start=None):
        if self.app is None:
            return None
        window = self.app.new_window(
            title=title or self.title,
            size=(int(width), int(height)),
            start=start,
        )
        return bool(window)

    # ------------------------------------------------------------------ store
    def _store_get(self, key: str, default: Any = None) -> Any:
        return self.app.store.get(key, default) if hasattr(self.app, "store") else default

    def _store_set(self, key: str, value: Any) -> Any:
        if hasattr(self.app, "store"):
            self.app.store[key] = value
        return value

    def _runtime_scripts(self) -> list[str]:
        """Config + runtime, injected before any page script runs.

        Two scripts, in this order, because the first one must not touch the
        DOM: at document-creation time ``documentElement`` may still be null,
        and a throw there would leave the runtime with an empty config.
        """
        config = dict(self._config())
        config["css"] = self._runtime_css()
        return [
            f"window.__LUMO_CONFIG__={json.dumps(config)};",
            self._runtime_js(),
        ]

    def _config(self) -> dict:
        return {
            "title": self.title,
            "theme": self.theme,
            "accent": self.accent,
            "titlebar": self.show_titlebar and self.frameless,
            "frameless": self.frameless,
            "transparent": self.transparent,
            "dev": self.dev,
            "ncr": True,
            "widget": self.widget,
            "platform": "windows",
            "version": getattr(self.app, "version", "0.1.0"),
        }

    def _runtime_css(self) -> str:
        tokens = css_variables(self.theme, accent=self.accent)
        try:
            base = resource("runtime", "lumo.css").read_text(encoding="utf-8")
        except OSError:
            base = ""
        # A solid window owns its background, so don't force transparency there:
        # that is what makes shaped / opaque pages paint at all.
        if self.glass == "none":
            background = "html.lumo-host, html.lumo-host body { background: var(--lumo-canvas); }"
        else:
            background = "html.lumo-host, html.lumo-host body { background: transparent; }"
        shell = _WINDOW_CSS.replace("/*__LUMO_BG__*/", background)
        return tokens + "\n" + base + "\n" + shell

    def _runtime_js(self) -> str:
        try:
            return resource("runtime", "lumo.js").read_text(encoding="utf-8")
        except OSError as exc:  # pragma: no cover - broken install
            return f"console.error('lumo.js missing: {exc}')"

    # ------------------------------------------------------------------- start
    def start(self) -> None:
        assert self.webview is not None
        self._started = time.perf_counter()
        if self.native:
            self.restore_state()
            self.native.show()
        self.webview.start()
        url = self._entry_url()
        if url:
            self.webview.navigate(url)
        if self.dev and self.ui_dir:
            self._snapshot_ui()
            w32.SetTimer(self.native.handle, 7, 500, None)

    def _entry_url(self) -> str:
        if self.start_page:
            if self.start_page.startswith(("http://", "https://", "file://")):
                return self.start_page
            return "https://app.lumo/" + self.start_page.lstrip("/")
        if self.ui_dir and os.path.isfile(os.path.join(self.ui_dir, "index.html")):
            return "https://app.lumo/index.html"
        return ""

    def load_html(self, markup: str) -> None:
        """Show generated HTML (used by the Python component API)."""
        assert self.webview is not None
        self.webview.navigate_to_string(markup)

    def document(self, markup: str) -> str:
        """Inline the stylesheet into a generated document.

        The runtime itself arrives through ``AddScriptToExecuteOnDocumentCreated``;
        only the CSS is inlined here so the very first paint is already styled.
        """
        style = f"<style data-lumo>{self._runtime_css()}</style>"
        if "</head>" in markup:
            return markup.replace("</head>", style + "</head>", 1)
        return style + markup

    # ------------------------------------------------------------------ events
    def _on_size(self, wparam: int, lparam: int) -> int | None:
        if self.webview and self.native:
            self.webview.resize(*self.native.client_size())
            self.webview.notify_position_changed()
        return None

    def _on_timer(self, wparam: int, lparam: int) -> int | None:
        timer_id = int(wparam)
        if timer_id == 7:
            self._check_ui_changes()
        elif timer_id in (99, 98) and self.app is not None:
            w32.KillTimer(self.native.handle, timer_id)
            if timer_id == 98:
                self.native.close()
            else:
                self.app._on_auto_timer()
        elif timer_id in self._timers:
            try:
                self._timers[timer_id]()
            except Exception as exc:  # pragma: no cover
                import traceback

                traceback.print_exc()
                self.bridge.report_python_error(f"定时器 #{timer_id}", exc)
        return None

    def every(self, ms: int, fn: Callable[[], None]) -> int:
        """Run ``fn`` on the UI thread every ``ms`` milliseconds."""
        if not self.native:
            return -1
        timer_id = self._next_timer
        self._next_timer += 1
        self._timers[timer_id] = fn
        w32.SetTimer(self.native.handle, timer_id, int(ms), None)
        return timer_id

    def cancel_timer(self, timer_id: int) -> None:
        self._timers.pop(timer_id, None)
        if self.native:
            w32.KillTimer(self.native.handle, timer_id)

    def _on_task(self, wparam: int, lparam: int) -> int | None:
        while True:
            try:
                task = self._tasks.popleft()
            except IndexError:
                break
            try:
                task()
            except Exception as exc:  # pragma: no cover
                import traceback

                traceback.print_exc()
                self.bridge.report_python_error("call_soon 任务", exc)
        return 0

    def _on_destroy(self) -> None:
        self._closed = True
        self.save_state()
        try:
            self.bridge.unbind(self.window_id)
        except Exception:  # pragma: no cover
            pass
        if self.webview:
            self.webview.close()
        if self.app is not None:
            self.app._window_closed(self)

    def _on_ready(self, host: WebViewHost) -> None:
        self._push_window_state()
        self.bridge.emit("ready", {"ms": round((time.perf_counter() - self._started) * 1000)})
        if self.app:
            self.app._window_ready(self)

    def _on_message(self, payload: Any) -> None:
        self.bridge.handle(payload, self.window_id)

    def _on_process_failed(self, kind: int) -> None:
        """Reload after a renderer crash instead of showing a dead rectangle."""
        import time as _time

        now = _time.time()
        if now - self._last_crash > 30:
            self._crashes = 0
        self._last_crash = now
        self._crashes += 1
        print(f"[lumo] 渲染进程异常 (kind={kind})，第 {self._crashes} 次", file=sys.stderr, flush=True)

        # 0 = the browser process itself died; reloading cannot help there.
        # Everything else (renderer exit / unresponsive / gpu) is worth a retry.
        recoverable = kind != 0
        if recoverable and self._crashes <= 3 and self.webview is not None:
            self.webview.reload()
            return
        # Repeated failures: stop looping and explain instead of flashing.
        if self.webview is not None:
            self.webview.navigate_to_string(
                "<!doctype html><html><body style=\"margin:0;height:100vh;display:grid;"
                "place-items:center;background:#0b0e16;color:#eef2fb;"
                "font:15px/1.6 'Segoe UI Variable Text','Microsoft YaHei UI',system-ui\">"
                "<div style=\"text-align:center;max-width:520px\">"
                "<h1 style=\"font-size:20px;margin:0 0 10px\">渲染进程反复崩溃</h1>"
                "<p style=\"color:#eef2fbaa;margin:0\">已尝试自动恢复 3 次仍未成功。"
                "请检查页面里是否有死循环或超大内存分配，然后重新启动应用。</p>"
                "</div></body></html>"
            )

    def _on_navigate(self, ok: bool, uri: str) -> None:
        self._ok = ok
        self.navigations += 1
        if ok:
            self._push_window_state()
        if self.dev:
            print(f"[lumo] navigate {uri} ok={ok}", file=sys.stderr, flush=True)

    def _on_error(self, message: str) -> None:
        print(f"[lumo] {message}", file=sys.stderr, flush=True)
        if self.app:
            self.app._fatal(message)

    # ---------------------------------------------------------------- bridge
    def _post(self, payload: dict) -> None:
        if self.webview:
            self.webview.post(payload)

    def call_soon(self, fn: Callable[[], None]) -> None:
        """Run ``fn`` on the UI thread (safe from worker threads)."""
        if self._closed or not self.native:
            return
        self._tasks.append(fn)
        w32.PostMessageW(self.native.handle, WM_LUMO_TASK, 0, 0)

    def state_map(self) -> dict:
        return self.bridge.state_map()

    def _info(self) -> dict:
        width, height = self.native.client_size() if self.native else (0, 0)
        return {
            "maximized": self.is_maximized(),
            "width": width,
            "height": height,
            "dpi": self.native.dpi() if self.native else 96,
            "engine": self.webview.version if self.webview else "",
            "theme": self.theme,
            "glass": self.glass,
            "widget": self.widget,
            "shape": bool(self.shape),
        }

    def _push_window_state(self) -> None:
        self.bridge.emit("window", self._info())

    def _window_action(self, action: str, arg: str = "") -> Any:
        n = self.native
        if n is None:
            return None
        if action == "minimize":
            n.minimize()
        elif action == "maximize":
            n.toggle_maximize()
            self._push_window_state()
        elif action == "close":
            self.request_close()
        elif action == "drag":
            w32.begin_native_drag(n.handle)
        elif action == "resize":
            w32.begin_native_resize(n.handle, arg)
        elif action == "devtools" and self.webview:
            self.webview.open_devtools()
        elif action == "reload" and self.webview:
            self.webview.reload()
        return None

    # ------------------------------------------------------------------ extras
    def _close_vetoed(self) -> bool:
        """True when a user ``@app.on('close')`` handler returned False."""
        for listener in list(self.bridge._listeners.get("close", [])):
            try:
                if listener() is False:
                    return True
            except Exception:  # pragma: no cover
                import traceback

                traceback.print_exc()
        return False

    def request_close(self) -> None:
        if self._closed or not self.native:
            return
        if self._close_vetoed():
            return
        self.native.close()

    # -------------------------------------------------------- window geometry
    @property
    def state_key(self) -> str:
        return f"window.{self._state_name}"

    def save_state(self) -> None:
        """Remember position/size/zoom so the next launch reopens here."""
        if not self.persist_state or self.native is None or self.app is None:
            return
        store = getattr(self.app, "store", None)
        if store is None:
            return
        try:
            if self._closed or self.native.handle == 0:
                return
            rect = self.native.get_rect()
            store[self.state_key] = {
                "rect": list(rect),
                "maximized": bool(self.native.is_maximized()),
            }
        except Exception:  # pragma: no cover - never break teardown
            pass

    def restore_state(self) -> bool:
        if not self.persist_state or self.native is None or self.app is None:
            return False
        store = getattr(self.app, "store", None)
        if store is None:
            return False
        data = store.get(self.state_key)
        if not isinstance(data, dict):
            return False
        rect = data.get("rect")
        applied = False
        if isinstance(rect, (list, tuple)) and len(rect) == 4:
            x, y, width, height = (int(v) for v in rect)
            if width >= 200 and height >= 150 and -20000 < x < 20000 and -20000 < y < 20000:
                self.native.set_rect(x, y, width, height)
                applied = True
                if not self._rect_on_screen():
                    self.native.center()
        if data.get("maximized"):
            self.native.maximize()
            applied = True
        return applied

    def _rect_on_screen(self) -> bool:
        """Guard against restoring onto a monitor that no longer exists."""
        if self.native is None:
            return False
        x, y, width, height = self.native.get_rect()
        work = w32.monitor_work_area(self.native.handle)
        overlap_w = min(x + width, work.right) - max(x, work.left)
        overlap_h = min(y + height, work.bottom) - max(y, work.top)
        return overlap_w > 40 and overlap_h > 40

    def is_maximized(self) -> bool:
        return bool(self.native and self.native.is_maximized())

    def set_title(self, title: str) -> None:
        self.title = title
        if self.native:
            self.native.set_title(title)
        self.bridge.emit("title", title)

    def set_always_on_top(self, on: bool = True) -> None:
        if self.native:
            self.native.set_topmost(on)

    def set_shape(self, spec: Any) -> bool:
        """Clip the window to ``spec``; None restores the rectangle.

        Specs: ``"circle"``, ``"ellipse"``, ``("rounded", 24)``,
        ``("polygon", [(x, y), ...])`` (coords <= 1 are relative), or ``None``.
        Remember the page must paint inside the shape — the clipped-away area
        shows the desktop, not the window.
        """
        self.shape = spec
        if not self.native:
            return False
        return self.native.set_shape(spec)

    def set_opacity(self, alpha: float) -> bool:
        """0..1 for the whole window, children included."""
        self.opacity = max(0.0, min(1.0, float(alpha)))
        return bool(self.native and w32.set_opacity(self.native.handle, self.opacity))

    def set_click_through(self, enabled: bool = True) -> bool:
        self.click_through = bool(enabled)
        return bool(self.native and w32.set_click_through(self.native.handle, self.click_through))

    def minimize(self) -> None:
        self._window_action("minimize")

    def toggle_maximize(self) -> None:
        self._window_action("maximize")

    def close(self) -> None:
        self._window_action("close")

    def screenshot(self, path: str) -> bool:
        """Render this window's viewport to a PNG (engine-level capture)."""
        return bool(self.webview and self.webview.capture_png(path))

    def execute(self, script: str) -> None:
        if self.webview:
            self.webview.execute_js(script)

    def patch(self, selector: str, markup: str) -> None:
        """Replace an element's content from Python (server-driven UI)."""
        self.bridge.dispatch_now(
            lambda: self._post({"t": "patch", "target": selector, "html": markup})
        )

    def toast(self, message: str, kind: str = "info") -> None:
        """Show a transient notification in the page.

        Uses the dedicated ``toast`` message rather than the generic ``emit``
        channel, because the runtime renders it directly.
        """
        payload = {"t": "toast", "message": message, "kind": kind}
        self.bridge.dispatch_now(lambda: self._post(payload))

    # -------------------------------------------------------------- dev reload
    def _snapshot_ui(self) -> None:
        self._watcher = {}
        if not self.ui_dir:
            return
        for root, _dirs, files in os.walk(self.ui_dir):
            for name in files:
                path = os.path.join(root, name)
                try:
                    self._watcher[path] = os.path.getmtime(path)
                except OSError:
                    pass

    def _check_ui_changes(self) -> None:
        if not self.ui_dir or self.webview is None:
            return
        changed = False
        for root, _dirs, files in os.walk(self.ui_dir):
            for name in files:
                path = os.path.join(root, name)
                try:
                    mtime = os.path.getmtime(path)
                except OSError:
                    continue
                if self._watcher.get(path) not in (None, mtime):
                    changed = True
                self._watcher[path] = mtime
        if changed:
            print("[lumo] 文件已变更，重新加载", file=sys.stderr, flush=True)
            self.webview.reload()


__all__ = ["Window", "WM_LUMO_TASK"]
