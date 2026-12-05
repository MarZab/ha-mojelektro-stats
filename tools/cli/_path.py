"""Add the vendored mojelektro_api lib to sys.path for standalone CLI runs."""

from __future__ import annotations

from pathlib import Path
import sys

_LIB_DIR = Path(__file__).resolve().parents[2] / "custom_components" / "mojelektro_stats" / "lib"
_PATH = str(_LIB_DIR)
if _PATH not in sys.path:
    sys.path.insert(0, _PATH)
