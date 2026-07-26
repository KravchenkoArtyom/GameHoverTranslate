import json
import os
import sys
from typing import Any
from pathlib import Path


def app_root() -> Path:
    """
    Install / project directory.
    - Dev: folder with main.py
    - Frozen exe: folder that contains the .exe
    """
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def user_data_root() -> Path:
    """User-writable directory for config, data, logs."""
    root = app_root()
    # Portable mode flag or existing config in app_root
    if (root / "portable.txt").exists() or (root / "config.json").exists():
        return root

    # Frozen exe or default: use APPDATA if available and app_root is not writable
    if getattr(sys, "frozen", False):
        appdata = os.environ.get("APPDATA")
        if appdata:
            path = Path(appdata) / "GameHoverTranslate"
            path.mkdir(parents=True, exist_ok=True)
            return path

    return root


def resource_root() -> Path:
    """Bundled read-only resources (PyInstaller _MEIPASS when applicable)."""
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return Path(getattr(sys, "_MEIPASS"))
    return app_root()


def data_dir() -> Path:
    """User-writable data (dictionaries, vocabulary)."""
    path = user_data_root() / "data"
    path.mkdir(parents=True, exist_ok=True)
    return path


def logs_dir() -> Path:
    """Runtime logs (created on demand)."""
    path = user_data_root() / "logs"
    path.mkdir(parents=True, exist_ok=True)
    return path


def config_path() -> Path:
    """Path to config.json."""
    return user_data_root() / "config.json"


def safe_save_json(path: Path, data: Any, indent: int = 2) -> None:
    """Atomically write JSON data to file via temporary file replace."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(
            json.dumps(data, ensure_ascii=False, indent=indent),
            encoding="utf-8",
        )
        tmp.replace(path)
    except OSError:
        pass


def assets_dir() -> Path:
    """
    Brand assets (icon). Prefer install-root assets/, else bundled.
    """
    candidates = (
        app_root() / "assets",
        resource_root() / "assets",
    )
    for path in candidates:
        if path.is_dir():
            return path
    # Dev / first-run fallback
    fallback = app_root() / "assets"
    fallback.mkdir(parents=True, exist_ok=True)
    return fallback


def icon_ico_path() -> Path | None:
    for base in (assets_dir(), resource_root() / "assets", app_root() / "assets"):
        ico = base / "icon.ico"
        if ico.is_file():
            return ico
    return None


def icon_png_path() -> Path | None:
    for name in ("icon_256.png", "icon_preview.png"):
        for base in (assets_dir(), resource_root() / "assets", app_root() / "assets"):
            png = base / name
            if png.is_file():
                return png
    return None

