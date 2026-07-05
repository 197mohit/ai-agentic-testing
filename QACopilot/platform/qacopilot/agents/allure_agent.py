"""Delegates to AllureAIAnalyzer and wraps output."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from ..core.config import get_allure_analyzer_root


class AllureAgent:
    def _root(self) -> Path:
        return get_allure_analyzer_root()

    def analyze(self, current_zip: str, previous_zip: str, suite: str) -> None:
        """Run AllureAIAnalyzer full pipeline CLI."""
        root = self._root()
        script = root / "run_cli.py"
        if not script.exists():
            raise FileNotFoundError(f"AllureAIAnalyzer not found at {script}")

        cmd = [sys.executable, str(script), current_zip, previous_zip, suite]
        print(f"Running: {' '.join(cmd)}")
        result = subprocess.run(cmd, cwd=str(root))
        if result.returncode != 0:
            raise RuntimeError("AllureAIAnalyzer failed. Check output above.")

    def analyze_only(self, current_zip: str, previous_zip: str, suite: str) -> None:
        """Run AllureAIAnalyzer lightweight (no curl/logs)."""
        root = self._root()
        script = root / "run_analyzer.py"
        cmd = [sys.executable, str(script), current_zip, previous_zip, suite]
        print(f"Running: {' '.join(cmd)}")
        subprocess.run(cmd, cwd=str(root), check=True)

    def list_suites(self) -> list:
        try:
            root = self._root()
            sys.path.insert(0, str(root))
            from allure_ai_analyzer.config.test_suites import DEFAULT_TEST_SUITES
            return DEFAULT_TEST_SUITES
        except ImportError:
            return []
