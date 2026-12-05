"""Design tokens.

The visual language lives in ``runtime/lumo.css``; this module only emits the
``:root`` custom properties that file consumes, so a theme change costs one
string and never a rebuild of the stylesheet.
"""

from __future__ import annotations

from typing import Mapping

DARK: dict[str, str] = {
    "canvas": "#080a10",
    "canvas-2": "#0b0e16",
    "surface": "rgba(255,255,255,.045)",
    "surface-2": "rgba(255,255,255,.075)",
    "surface-3": "rgba(255,255,255,.11)",
    "line": "rgba(255,255,255,.10)",
    "line-strong": "rgba(255,255,255,.18)",
    "text": "#eef2fb",
    "text-2": "rgba(238,242,251,.66)",
    "text-3": "rgba(238,242,251,.42)",
    "shadow": "0 24px 70px rgba(0,0,0,.55)",
    "scrim": "rgba(6,8,14,.62)",
}

LIGHT: dict[str, str] = {
    "canvas": "#f7f8fc",
    "canvas-2": "#ffffff",
    "surface": "rgba(15,20,35,.035)",
    "surface-2": "rgba(15,20,35,.06)",
    "surface-3": "rgba(15,20,35,.10)",
    "line": "rgba(15,20,35,.10)",
    "line-strong": "rgba(15,20,35,.18)",
    "text": "#111726",
    "text-2": "rgba(17,23,38,.66)",
    "text-3": "rgba(17,23,38,.44)",
    "shadow": "0 24px 70px rgba(20,26,44,.16)",
    "scrim": "rgba(248,250,255,.66)",
}

PALETTES = {"dark": DARK, "light": LIGHT}

FONT_STACK = (
    '"Segoe UI Variable Text","Segoe UI","Microsoft YaHei UI",'
    '"PingFang SC","Noto Sans SC",system-ui,-apple-system,sans-serif'
)
MONO_STACK = '"Cascadia Code","Cascadia Mono",ui-monospace,"SF Mono",Consolas,monospace'


def _num(value: float) -> str:
    """18.0 -> '18', 12.5 -> '12.5'."""
    number = float(value)
    return str(int(number)) if number.is_integer() else f"{number:g}"


def css_variables(
    theme: str = "dark",
    *,
    accent: str = "#5eead4",
    accent_2: str = "#818cf8",
    radius: float = 14.0,
    density: float = 1.0,
    overrides: Mapping[str, str] | None = None,
) -> str:
    """Render the ``:root`` block injected before the stylesheet."""
    palette = dict(PALETTES.get(theme, DARK))
    if theme == "auto":
        palette = dict(DARK)
    if overrides:
        palette.update({k: v for k, v in overrides.items()})

    lines = [f"  --lumo-accent: {accent};", f"  --lumo-accent-2: {accent_2};"]
    for key, value in palette.items():
        lines.append(f"  --lumo-{key}: {value};")
    r = max(0.0, float(radius))
    lines += [
        f"  --lumo-radius: {_num(r)}px;",
        f"  --lumo-radius-sm: {_num(max(2.0, r - 6))}px;",
        f"  --lumo-radius-lg: {_num(r + 8)}px;",
        f"  --lumo-scale: {_num(density)};",
        f"  --lumo-font: {FONT_STACK};",
        f"  --lumo-mono: {MONO_STACK};",
        "  color-scheme: " + ("light" if theme == "light" else "dark") + ";",
    ]
    return ":root{\n" + "\n".join(lines) + "\n}"


def js_theme(theme: str = "dark", accent: str = "#5eead4") -> dict:
    """The subset JS needs for canvas/WebGL or dynamic colour maths."""
    palette = dict(PALETTES.get(theme, DARK))
    return {"mode": theme, "accent": accent, "canvas": palette["canvas"], "text": palette["text"]}


__all__ = ["DARK", "LIGHT", "PALETTES", "css_variables", "js_theme", "FONT_STACK", "MONO_STACK"]
