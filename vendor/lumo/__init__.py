"""Lumo —— 一个为零依赖而生的现代 Python 桌面界面库.

最简用法::

    from lumo import App
    App("你好").run()

带逻辑与状态::

    from lumo import App, h, ui

    app = App("计数器", size=(760, 520))
    count = app.state(0, "count")

    @app.expose
    def add(n: int = 1) -> int:
        count.value += n
        return count.value

    app.render(ui.page(
        ui.title("计数器", 1),
        ui.row(
            ui.button("加一", on_click=lambda: add(1), kind="primary"),
            h.span("0", data_bind="count"),
        ),
    ))
    app.run()
"""

from __future__ import annotations

from . import ui
from .app import App
from .bridge import Bridge, State
from .html import Raw, Tag, document, fragment, h, raw
from .theme import css_variables
from .window import Window

__version__ = "0.3.1"

__all__ = [
    "App",
    "Window",
    "Bridge",
    "State",
    "Tag",
    "Raw",
    "h",
    "raw",
    "fragment",
    "document",
    "ui",
    "css_variables",
    "__version__",
]
