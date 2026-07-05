"""Ensure the checkout's ``platform/`` dir wins on ``sys.path`` (matches ``main.py``).

Avoids stale ``qacopilot`` from site-packages when ``serve`` / workers are started
without going through ``python main.py`` from the product root.
"""
from __future__ import annotations

import sys
from pathlib import Path

_done = False


def ensure_platform_path() -> None:
    global _done
    if _done:
        return
    pkg_root = Path(__file__).resolve().parent
    platform_dir = pkg_root.parent
    if pkg_root.name != "qacopilot":
        _done = True
        return
    marker = platform_dir.parent / "configs"
    if not marker.is_dir():
        _done = True
        return
    ps = str(platform_dir)
    try:
        idx = sys.path.index(ps)
        if idx != 0:
            sys.path.pop(idx)
            sys.path.insert(0, ps)
    except ValueError:
        sys.path.insert(0, ps)
    _done = True
