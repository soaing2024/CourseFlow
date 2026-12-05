"""A tiny hyperscript: build HTML from Python without a template language.

    >>> from lumo import h
    >>> h.div(class_="card")[h.h1("你好"), h.button("确定", on_click=ok)]
    '<div class="card"><h1>你好</h1><button>确定</button></div>'

Anything can still be raw HTML: just pass a plain string to :func:`raw` (or use
``h.div()["<b>hi</b>"]`` with :func:`raw` wrapper) and it flows through untouched.
"""

from __future__ import annotations

import html as _html
from typing import Any, Callable, Iterable, Mapping

VOID_TAGS = {
    "area", "base", "br", "col", "embed", "hr", "img", "input",
    "link", "meta", "param", "source", "track", "wbr",
}

# ``class_`` -> ``class``; trailing underscores keep Python keywords usable.
_ATTR_ALIASES = {
    "class_": "class",
    "for_": "for",
    "type_": "type",
    "async_": "async",
    "defer_": "defer",
    "id_": "id",
    "data": "data",
}


class Raw(str):
    """Pre-rendered HTML that must not be escaped."""


def raw(markup: str) -> Raw:
    return Raw(markup)


class Tag:
    """One HTML element.  Children and attributes are both fluent."""

    __slots__ = ("name", "attrs", "children", "events", "_uid")

    _counter = 0

    def __init__(self, name: str, *children: Any, **attrs: Any) -> None:
        self.name = name
        self.attrs: dict[str, Any] = {}
        self.children: list[Any] = []
        self.events: dict[str, Callable] = {}
        self._uid: str | None = None

        for key, value in attrs.items():
            self._set_attr(key, value)
        for child in children:
            self.append(child)

    # -- building -------------------------------------------------------
    def _set_attr(self, key: str, value: Any) -> None:
        if key.startswith("on_") and callable(value):
            self.events[key[3:]] = value
            return
        if key.startswith(("data_", "aria_")):
            key = key.replace("_", "-")
        elif key.endswith("_"):
            key = _ATTR_ALIASES.get(key, key[:-1])
        if key in ("class_", "className"):
            key = "class"
        if key == "style" and isinstance(value, Mapping):
            value = ";".join(f"{k.replace('_', '-')}:{v}" for k, v in value.items())
        self.attrs[key] = value

    def __call__(self, **attrs: Any) -> "Tag":
        for key, value in attrs.items():
            self._set_attr(key, value)
        return self

    def append(self, child: Any) -> "Tag":
        if child is None or child is False:
            return self
        if isinstance(child, (list, tuple, set)):
            for item in child:
                self.append(item)
            return self
        self.children.append(child)
        return self

    def __getitem__(self, child: Any) -> "Tag":
        return self.append(child)

    # -- rendering ------------------------------------------------------
    def _attr_html(self, bridge: Any) -> str:
        parts = []
        for key, value in self.attrs.items():
            if value is None or value is False:
                continue
            if value is True:
                parts.append(key)
                continue
            parts.append(f'{key}="{_html.escape(str(value), quote=True)}"')
        if self.events and bridge is not None:
            if self._uid is None:
                Tag._counter += 1
                self._uid = f"l{Tag._counter}"
            for event, handler in self.events.items():
                bridge.register_event(self._uid, event, handler)
            parts.append(f'data-lumo-id="{self._uid}"')
            parts.append("data-lumo-events=\"%s\"" % ",".join(self.events))
        return (" " + " ".join(parts)) if parts else ""

    def render(self, bridge: Any = None) -> str:
        attrs = self._attr_html(bridge)
        if self.name in VOID_TAGS and not self.children:
            return f"<{self.name}{attrs}>"
        inner = "".join(_render_child(child, bridge) for child in self.children)
        return f"<{self.name}{attrs}>{inner}</{self.name}>"

    def __str__(self) -> str:
        return self.render()

    def __repr__(self) -> str:
        return f"Tag({self.name!r}, {len(self.children)} children)"


def _render_child(child: Any, bridge: Any) -> str:
    if isinstance(child, Tag):
        return child.render(bridge)
    if isinstance(child, Raw):
        return str(child)
    if isinstance(child, (list, tuple)):
        return "".join(_render_child(item, bridge) for item in child)
    if child is None or child is False:
        return ""
    return _html.escape(str(child))


class _Factory:
    """``h.div(...)`` / ``h.my_tag(...)`` for any tag name."""

    def __getattr__(self, name: str) -> Callable[..., Tag]:
        if name.startswith("__"):
            raise AttributeError(name)
        tag = name.rstrip("_")

        def build(*children: Any, **attrs: Any) -> Tag:
            return Tag(tag, *children, **attrs)

        build.__name__ = f"h_{tag}"
        return build


h = _Factory()


def fragment(*children: Any) -> Raw:
    """Join several nodes into one renderable blob."""
    return Raw("".join(_render_child(child, None) for child in children))


def document(title: str, *children: Any, head: str = "", lang: str = "zh-CN") -> str:
    body = "".join(_render_child(child, None) for child in children)
    return (
        f'<!doctype html><html lang="{lang}"><head><meta charset="utf-8">'
        f'<meta name="viewport" content="width=device-width,initial-scale=1">'
        f"<title>{_html.escape(title)}</title>{head}</head><body>{body}</body></html>"
    )


__all__ = ["Tag", "Raw", "raw", "h", "fragment", "document", "VOID_TAGS"]
