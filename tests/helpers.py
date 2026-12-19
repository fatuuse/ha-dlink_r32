"""Load the integration's pure modules without importing Home Assistant."""

from __future__ import annotations

import sys
import types
from pathlib import Path

PKG_DIR = Path(__file__).resolve().parents[1] / "custom_components" / "dlink_r32"
FIXTURES = Path(__file__).resolve().parent / "fixtures"

if "dlink_r32" not in sys.modules:
    _pkg = types.ModuleType("dlink_r32")
    _pkg.__path__ = [str(PKG_DIR)]
    sys.modules["dlink_r32"] = _pkg


def fixture(name: str) -> str:
    """Return a fixture file as text."""
    return (FIXTURES / name).read_text(encoding="utf-8")
