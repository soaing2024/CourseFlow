"""Styled Python components.

Each helper is a thin wrapper around :class:`lumo.html.Tag` that applies the
design system's classes, so a Python-only app still looks like a Lumo app.
Anything not covered here can be expressed with plain ``h.*`` or raw HTML.
"""

from __future__ import annotations

from typing import Any, Callable, Iterable

from .html import Tag, h, raw


def _take_class(attrs: dict, base: str) -> str:
    """Merge a caller-supplied ``class_`` with the component's own classes."""
    extra = attrs.pop("class_", "") or attrs.pop("className", "")
    return f"{base} {extra}".strip() if extra else base


def _style(attrs: dict, css: str) -> None:
    existing = attrs.get("style")
    attrs["style"] = f"{css};{existing}" if existing else css


# ------------------------------------------------------------------- layout
def page(*children: Any, narrow: bool = False, **attrs: Any) -> Tag:
    cls = _take_class(attrs, "lumo-page" + (" lumo-page-narrow" if narrow else ""))
    return h.div(*children, class_=cls, **attrs)


def row(*children: Any, gap: int = 0, between: bool = False, wrap: bool = False, **attrs: Any) -> Tag:
    base = "lumo-row"
    if between:
        base += " lumo-between"
    if wrap:
        base += " lumo-wrap"
    cls = _take_class(attrs, base)
    if gap:
        _style(attrs, f"gap:{gap * 4}px")
    return h.div(*children, class_=cls, **attrs)


def col(*children: Any, gap: int = 0, **attrs: Any) -> Tag:
    cls = _take_class(attrs, "lumo-col")
    if gap:
        _style(attrs, f"gap:{gap * 4}px")
    return h.div(*children, class_=cls, **attrs)


def grid(*children: Any, **attrs: Any) -> Tag:
    return h.div(*children, class_=_take_class(attrs, "lumo-grid"), **attrs)


def card(*children: Any, title: str | None = None, **attrs: Any) -> Tag:
    body = list(children)
    if title:
        body.insert(0, h.h3(title))
    return h.div(*body, class_=_take_class(attrs, "lumo-card"), **attrs)


def panel(*children: Any, **attrs: Any) -> Tag:
    return h.div(*children, class_=_take_class(attrs, "lumo-panel"), **attrs)


def divider(**attrs: Any) -> Tag:
    return h.hr(class_=_take_class(attrs, "lumo-divider"), **attrs)


def image(
    src: str,
    *,
    alt: str = "",
    width: Any = None,
    height: Any = None,
    fit: str | None = None,
    radius: str | None = None,
    **attrs: Any,
) -> Tag:
    """An ``<img>``.  ``src`` may be a URL or a local path (see ``app.asset_url``)."""
    if width is not None:
        attrs.setdefault("width", width)
    if height is not None:
        attrs.setdefault("height", height)
    style = []
    if fit:
        style.append(f"object-fit:{fit}")
    if radius:
        style.append(f"border-radius:{radius}")
    if style:
        _style(attrs, ";".join(style))
    attrs.setdefault("alt", alt)
    attrs.setdefault("loading", "lazy")
    return h.img(src=src, class_=_take_class(attrs, "lumo-img"), **attrs)


def stack(*children: Any, **attrs: Any) -> Tag:
    return h.div(*children, class_=_take_class(attrs, "lumo-stack"), **attrs)


# -------------------------------------------------------------------- text
def title(content: Any, level: int = 2, **attrs: Any) -> Tag:
    classes = {0: "lumo-display", 1: "lumo-h1", 2: "lumo-h2", 3: "lumo-h3"}
    tag = "h1" if level <= 1 else "h2" if level == 2 else "h3"
    return Tag(tag, content, class_=_take_class(attrs, classes.get(level, "lumo-h3")), **attrs)


def text(content: Any, **attrs: Any) -> Tag:
    return h.p(content, class_=_take_class(attrs, "lumo-text"), **attrs)


def muted(content: Any, **attrs: Any) -> Tag:
    return h.p(content, class_=_take_class(attrs, "lumo-muted lumo-small"), **attrs)


def label(content: Any, **attrs: Any) -> Tag:
    return h.div(content, class_=_take_class(attrs, "lumo-label"), **attrs)


def code(content: Any, **attrs: Any) -> Tag:
    return h.code(content, class_=_take_class(attrs, "lumo-code"), **attrs)


def kbd(keys: str, **attrs: Any) -> Tag:
    inner = [h.span(k, class_="lumo-kbd") for k in keys.split("+")]
    return h.span(*inner, class_=_take_class(attrs, "lumo-row lumo-gap-2"), **attrs)


# ---------------------------------------------------------------- controls
def button(
    content: Any,
    on_click: Callable | None = None,
    *,
    kind: str = "",
    size: str = "",
    **attrs: Any,
) -> Tag:
    base = "lumo-btn" + (f" lumo-btn-{kind}" if kind else "") + (f" lumo-btn-{size}" if size else "")
    cls = _take_class(attrs, base)
    if on_click is not None:
        attrs["on_click"] = on_click
    return h.button(content, class_=cls, **attrs)


def input_box(
    *,
    model: str | None = None,
    bind: str | None = None,
    placeholder: str = "",
    value: Any = "",
    type: str = "text",
    on_input: Callable | None = None,
    on_change: Callable | None = None,
    **attrs: Any,
) -> Tag:
    attrs.setdefault("type", type)
    if placeholder:
        attrs.setdefault("placeholder", placeholder)
    if value:
        attrs.setdefault("value", value)
    if model:
        attrs["data_model"] = model
    if bind:
        attrs["data_bind"] = bind
    if on_input:
        attrs["on_input"] = on_input
    if on_change:
        attrs["on_change"] = on_change
    return h.input(class_=_take_class(attrs, "lumo-input"), **attrs)


input = input_box  # noqa: A001 - deliberate sugar: ui.input(...)


def textarea(*, model: str | None = None, placeholder: str = "", **attrs: Any) -> Tag:
    if placeholder:
        attrs.setdefault("placeholder", placeholder)
    if model:
        attrs["data_model"] = model
    return h.textarea(class_=_take_class(attrs, "lumo-textarea"), **attrs)


def switch(*, model: str, checked: bool = False, **attrs: Any) -> Tag:
    attrs.setdefault("type", "checkbox")
    attrs["data_model"] = model
    if checked:
        attrs.setdefault("checked", True)
    return h.input(class_=_take_class(attrs, "lumo-switch"), **attrs)


def slider(*, model: str, min: float = 0, max: float = 100, step: float = 1, **attrs: Any) -> Tag:
    attrs.setdefault("type", "range")
    attrs.setdefault("min", min)
    attrs.setdefault("max", max)
    attrs.setdefault("step", step)
    attrs["data_model"] = model
    return h.input(class_=_take_class(attrs, "lumo-slider"), **attrs)


def field(name: str, control: Tag, hint: str | None = None, **attrs: Any) -> Tag:
    children: list[Any] = [h.div(name, class_="lumo-label"), control]
    if hint:
        children.append(h.div(hint, class_="lumo-small lumo-dim"))
    return h.div(*children, class_=_take_class(attrs, "lumo-field"), **attrs)


def segmented(options: Iterable[tuple[str, str]], *, route: bool = False, **attrs: Any) -> Tag:
    items = []
    for value, caption in options:
        extra = {"data_route": value} if route else {"data_value": value}
        items.append(h.button(caption, class_="lumo-segmented-item", **extra))
    return h.div(*items, class_=_take_class(attrs, "lumo-segmented"), **attrs)


# ----------------------------------------------------------------- feedback
def badge(content: Any, kind: str = "", **attrs: Any) -> Tag:
    base = "lumo-badge" + (f" lumo-badge-{kind}" if kind else "")
    return h.span(content, class_=_take_class(attrs, base), **attrs)


def spinner(**attrs: Any) -> Tag:
    return h.div(class_=_take_class(attrs, "lumo-spinner"), **attrs)


def progress(value: float = 0, **attrs: Any) -> Tag:
    pct = max(0.0, min(1.0, float(value))) * 100
    bar = h.i(style=f"width:{pct:.1f}%")
    return h.div(bar, class_=_take_class(attrs, "lumo-progress"), **attrs)


def skeleton(height: str = "14px", width: str = "100%", **attrs: Any) -> Tag:
    _style(attrs, f"height:{height};width:{width}")
    return h.div(class_=_take_class(attrs, "lumo-skeleton"), **attrs)


def dot(pulse: bool = False, **attrs: Any) -> Tag:
    base = "lumo-dot" + (" lumo-dot-pulse" if pulse else "")
    return h.span(class_=_take_class(attrs, base), **attrs)


# ------------------------------------------------------------------- slot text
def slot_text(
    bind: str | None = None,
    value: Any = "",
    *,
    duration: float | None = None,
    stagger: float | None = None,
    spins: int | None = None,
    align: str | None = None,
    format: str | None = None,
    announce: bool = False,
    **attrs: Any,
) -> Tag:
    """Text/number that spins into its new value like a slot machine.

    ``bind`` is the state name to follow; the browser animates every change::

        revenue = app.state(12480, "revenue")
        ui.slot_text(bind="revenue", align="end")

    Without ``bind`` it renders static text (nothing to animate).  Requires the
    runtime, so it works in both Python-rendered and HTML pages.
    """
    cls = _take_class(attrs, "lumo-slot-text")
    if not bind:
        return h.span(value, class_=cls, **attrs)
    attrs["data_slot_text"] = bind
    if duration is not None:
        attrs["data_slot_duration"] = duration
    if stagger is not None:
        attrs["data_slot_stagger"] = stagger
    if spins is not None:
        attrs["data_slot_spins"] = spins
    if align:
        attrs["data_slot_align"] = align
    if format:
        attrs["data_slot_format"] = format
    if announce:
        attrs["data_slot_announce"] = ""
    return h.span(value if value != "" else None, class_=cls, **attrs)


def stat(
    label: str,
    bind: str,
    *,
    suffix: str = "",
    **attrs: Any,
) -> Tag:
    """A metric block whose value spins: label + big slot number."""
    return h.div(
        h.div(label, class_="lumo-label"),
        h.div(
            slot_text(bind=bind, **attrs),
            h.span(suffix, class_="lumo-muted") if suffix else None,
            class_="lumo-h1 lumo-mono",
        ),
        class_="lumo-stat",
    )


# --------------------------------------------------------------- navigation
def nav(*items: Any, **attrs: Any) -> Tag:
    return h.nav(*items, class_=_take_class(attrs, "lumo-nav"), **attrs)


def nav_item(content: Any, route: str, active: bool = False, **attrs: Any) -> Tag:
    base = "lumo-nav-item" + (" is-on" if active else "")
    return h.button(content, class_=_take_class(attrs, base), data_route=route, **attrs)


def list_item(*children: Any, **attrs: Any) -> Tag:
    return h.div(*children, class_=_take_class(attrs, "lumo-list-item"), **attrs)


__all__ = [
    "page", "row", "col", "grid", "card", "panel", "divider", "stack", "image",
    "title", "text", "muted", "label", "code", "kbd",
    "button", "input", "input_box", "textarea", "switch", "slider", "field", "segmented",
    "badge", "spinner", "progress", "skeleton", "dot",
    "slot_text", "stat",
    "nav", "nav_item", "list_item", "raw",
]
