#!/usr/bin/env python3
"""Run QACopilot from the product root: python main.py --help"""
from __future__ import annotations

import os
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parent
_PLATFORM = str(_ROOT / "platform")
sys.path.insert(0, _PLATFORM)

# Ensure subprocesses (e.g. mvn, skill indexer helpers) also resolve qacopilot modules.
os.environ.setdefault("PYTHONPATH", _PLATFORM)

from qacopilot.cli import app

if __name__ == "__main__":
    app()
