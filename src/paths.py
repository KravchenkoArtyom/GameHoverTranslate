from __future__ import annotations

import sys
from pathlib import Path


def app_root() -> Path:
    """
    Project / install directory.
    - Dev: folder with main.py
    - Frozen exe: folder that contains the .exe
    """
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def resource_root() -> Path:
    """Bundled read-only resources (PyInstaller _MEIPASS when applicable)."""
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return Path(getattr(sys, "_MEIPASS"))
    return app_root()
