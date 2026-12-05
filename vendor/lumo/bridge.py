"""The Python <-> JavaScript bridge.

Protocol (JSON objects, both directions):

    JS -> PY   {"t":"call",  "id":7, "fn":"greet", "args":["世界"]}
               {"t":"state", "set":{"count":3}, "rev":2}
               {"t":"emit",  "event":"user:login", "payload":{...}}
               {"t":"evt",   "id":"l3", "ev":"click", "data":{...}}
               {"t":"ready"}
    PY -> JS   {"t":"result","id":7, "ok":true, "value":"你好"}
               {"t":"error", "id":7, "message":"..."}
               {"t":"state", "set":{"count":4}, "rev":3}
               {"t":"emit",  "event":"tick", "payload":{...}}
               {"t":"patch", "html":"<div>..</div>", "target":"#list"}
               {"t":"toast", "message":"...", "kind":"info"}

Everything is best effort and must never raise into the COM callback, so the
dispatcher is defensive by design.
"""

from __future__ import annotations

import inspect
import json
import threading
import traceback
from typing import Any, Callable


class State:
    """A reactive value mirrored into JavaScript as ``lumo.state.<name>``.

    ``watch(fn)`` registers a Python callback that fires whenever the value
    changes, no matter which side changed it -- the page or Python itself.
    """

    __slots__ = ("bridge", "name", "_value", "_watchers")

    def __init__(self, bridge: "Bridge", name: str, value: Any) -> None:
        self.bridge = bridge
        self.name = name
        self._value = value
        self._watchers: list[Callable[[Any], None]] = []

    @property
    def value(self) -> Any:
        return self._value

    @value.setter
    def value(self, new: Any) -> None:
        self.set(new)

    def set(self, new: Any, *, push: bool = True) -> Any:
        if new == self._value:
            return self._value
        self._value = new
        if push and self.bridge is not None:
            self.bridge.publish_state({self.name: new})
        self._notify()
        return new

    def watch(self, fn: Callable[[Any], None]) -> Callable[[Any], None]:
        """Call ``fn(new_value)`` on every change.  Returns ``fn``."""
        self._watchers.append(fn)
        return fn

    def unwatch(self, fn: Callable[[Any], None]) -> None:
        try:
            self._watchers.remove(fn)
        except ValueError:
            pass

    def _notify(self) -> None:
        for fn in list(self._watchers):
            try:
                fn(self._value)
            except Exception:  # pragma: no cover - a watcher must not break sync
                traceback.print_exc()

    def update(self, fn: Callable[[Any], Any]) -> Any:
        return self.set(fn(self._value))

    def __iadd__(self, delta: Any):
        self.set(self._value + delta)
        return self

    def __isub__(self, delta: Any):
        self.set(self._value - delta)
        return self

    def __repr__(self) -> str:
        return f"State({self.name!r}={self._value!r})"

    def __str__(self) -> str:
        return str(self._value)

    def __bool__(self) -> bool:
        return bool(self._value)


class Bridge:
    """Owns exposed functions, state and events for the whole application.

    Several windows can share one bridge: outbound traffic is broadcast to every
    window, while call results go back only to the window that asked.
    """

    def __init__(self) -> None:
        self._functions: dict[str, Callable] = {}
        self._states: dict[str, State] = {}
        self._listeners: dict[str, list[Callable]] = {}
        self._events: dict[str, tuple[str, Callable]] = {}
        self._sinks: dict[str, Callable[[dict], None]] = {}
        self._call_later: Callable[[Callable[[], None]], None] | None = None
        self._lock = threading.RLock()  # states may be touched from threads
        self._rev = 0
        self._ready = False
        # Which window is currently being served.  Window-level commands
        # ($close, $drag, …) read this so multi-window routing stays correct.
        self.origin: str | None = None

    # -- wiring ---------------------------------------------------------
    def bind(
        self,
        send: Callable[[dict], None],
        call_later: Callable[[Callable[[], None]], None],
        window_id: str = "main",
    ) -> None:
        self._sinks[window_id] = send
        if call_later is not None:
            self._call_later = call_later

    def unbind(self, window_id: str = "main") -> None:
        self._sinks.pop(window_id, None)

    def dispatch_now(self, fn: Callable[[], None]) -> None:
        """Run ``fn`` on the UI thread, immediately or later."""
        if self._call_later is not None:
            self._call_later(fn)
        else:
            fn()

    def _emit_message(self, payload: dict, to: str | None = None) -> None:
        if to is not None:
            sink = self._sinks.get(to)
            if sink is not None:
                sink(payload)
            return
        for sink in list(self._sinks.values()):
            try:
                sink(payload)
            except Exception:  # pragma: no cover - a dead window must not break others
                pass

    # -- functions ------------------------------------------------------
    def expose(self, fn: Callable | None = None, *, name: str | None = None):
        """Register a Python callable so JS can ``await lumo.call(name, ...)``."""

        def register(target: Callable) -> Callable:
            key = name or target.__name__
            self._functions[key] = target
            return target

        return register(fn) if fn is not None else register

    def functions(self) -> dict[str, Callable]:
        return dict(self._functions)

    # -- state ----------------------------------------------------------
    def state(self, value: Any = None, name: str | None = None) -> State:
        key = name or f"state{len(self._states) + 1}"
        existing = self._states.get(key)
        if existing is not None:
            return existing
        st = State(self, key, value)
        self._states[key] = st
        return st

    def state_map(self) -> dict[str, Any]:
        with self._lock:
            return {name: st._value for name, st in self._states.items()}

    def publish_state(self, changes: dict[str, Any]) -> None:
        self._rev += 1
        payload = {"t": "state", "set": _jsonable(changes), "rev": self._rev}
        self.dispatch_now(lambda: self._emit_message(payload))

    # -- events ---------------------------------------------------------
    def on(self, event: str, fn: Callable) -> Callable:
        self._listeners.setdefault(event, []).append(fn)
        return fn

    def emit(self, event: str, payload: Any = None) -> None:
        """Push an event to JavaScript listeners (``lumo.on``)."""
        self._emit_message({"t": "emit", "event": event, "payload": _jsonable(payload)})

    def _dispatch(self, event: str, payload: Any = None) -> None:
        """Deliver an event coming *from* the page to ``@app.on`` listeners."""
        for fn in list(self._listeners.get(event, ())):
            try:
                self._invoke(fn, payload)
            except Exception:  # pragma: no cover - a listener must not break sync
                traceback.print_exc()

    def register_event(self, uid: str, event: str, handler: Callable) -> None:
        self._events[f"{uid}:{event}"] = (event, handler)

    def route_event(self, uid: str, event: str, data: Any = None) -> None:
        """Entry point used by the runtime for Python-rendered elements."""
        self._handle_event({"id": uid, "ev": event, "data": data})

    # -- inbound --------------------------------------------------------
    def handle(self, message: Any, window_id: str = "main") -> None:
        if isinstance(message, str):
            try:
                message = json.loads(message)
            except ValueError:
                return
        if not isinstance(message, dict):
            return
        previous = self.origin
        self.origin = window_id
        try:
            self._dispatch_inbound(message, window_id)
        finally:
            self.origin = previous

    def _dispatch_inbound(self, message: dict, window_id: str) -> None:
        kind = message.get("t")
        if kind == "call":
            self._handle_call(message, window_id)
        elif kind == "state":
            self._handle_state(message)
        elif kind == "evt":
            self._handle_event(message)
        elif kind == "emit":
            # The page pushed a named event; deliver it to @app.on listeners.
            self._dispatch(message.get("event") or "", message.get("payload"))
        elif kind == "ready":
            self._ready = True
            self._emit_message({"t": "boot", "state": self.state_map(), "rev": self._rev})
            self.emit("ready", None)

    def _handle_call(self, message: dict, window_id: str = "main") -> None:
        call_id = message.get("id")
        name = message.get("fn") or ""
        args = message.get("args") or []
        fn = self._functions.get(name)
        if fn is None:
            self._emit_message(
                {"t": "error", "id": call_id, "message": f"未暴露的函数：{name}"}, to=window_id
            )
            return
        try:
            value = fn(*args) if isinstance(args, list) else fn(args)
            if inspect.isawaitable(value):  # pragma: no cover - rare
                raise TypeError("Lumo 暂不支持在 expose 中返回 awaitable")
            self._emit_message(
                {"t": "result", "id": call_id, "ok": True, "value": _jsonable(value)}, to=window_id
            )
        except Exception as exc:
            traceback.print_exc()
            self._emit_message(
                {
                    "t": "error",
                    "id": call_id,
                    "ok": False,
                    "message": f"{type(exc).__name__}: {exc}",
                },
                to=window_id,
            )
            self.report_python_error(f"lumo.call('{name}')", exc)

    def _handle_state(self, message: dict) -> None:
        changes = message.get("set") or {}
        if not isinstance(changes, dict):
            return
        with self._lock:
            for key, value in changes.items():
                st = self._states.get(key)
                if st is None or st._value == value:
                    continue
                st._value = value  # trust values coming back from the UI
                st._notify()

    def _handle_event(self, message: dict) -> None:
        uid = message.get("id") or ""
        event = message.get("ev") or ""
        entry = self._events.get(f"{uid}:{event}")
        if entry is None:
            return
        _, handler = entry
        data = message.get("data")
        try:
            self._invoke(handler, data)
        except Exception as exc:
            traceback.print_exc()
            self.report_python_error(f"事件处理器 {event}", exc)

    # -- diagnostics ----------------------------------------------------
    def report_python_error(self, where: str, exc: BaseException) -> None:
        """Surface a Python exception in the page's error overlay."""
        try:
            detail = "".join(
                traceback.format_exception(type(exc), exc, exc.__traceback__)
            )
        except Exception:  # pragma: no cover
            detail = repr(exc)
        self._emit_message(
            {
                "t": "pyerror",
                "where": where,
                "message": f"{type(exc).__name__}: {exc}",
                "traceback": detail,
            }
        )

    def _invoke(self, handler: Callable, data: Any) -> None:
        try:
            signature = inspect.signature(handler)
            params = [
                p for p in signature.parameters.values()
                if p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD)
            ]
        except (TypeError, ValueError):
            params = []
        if not params:
            handler()
        elif len(params) == 1:
            handler(data if data is not None else {})
        else:
            handler(*((data or {}) if isinstance(data, dict) else [data]))


def _jsonable(value: Any) -> Any:
    """Best-effort conversion; never raise while crossing the bridge."""
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, State):
        return value.value
    if isinstance(value, dict):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_jsonable(v) for v in value]
    try:
        json.dumps(value)
        return value
    except Exception:
        return str(value)


__all__ = ["Bridge", "State"]
