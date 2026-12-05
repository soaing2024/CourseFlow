"""Filesystem locations that keep working inside a frozen executable."""

from __future__ import annotations

import os
import sys
from pathlib import Path


def bundle_dir() -> Path:
    """Directory holding Lumo's own package data (works frozen or not)."""
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        return Path(meipass) / "lumo"
    return Path(__file__).resolve().parent


def resource(*parts: str) -> Path:
    """Path to a bundled runtime asset, e.g. ``resource('runtime', 'lumo.js')``."""
    return bundle_dir().joinpath(*parts)


def app_data_dir(name: str = "Lumo") -> Path:
    """Per-user writable directory for caches and the WebView2 profile."""
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    path = Path(base) / name
    path.mkdir(parents=True, exist_ok=True)
    return path


__all__ = ["bundle_dir", "resource", "app_data_dir"]
