#!/usr/bin/env python3
"""Alternate entry: run from platform/ with PYTHONPATH set, or use ../main.py."""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from qacopilot.cli import app

if __name__ == "__main__":
    app()
