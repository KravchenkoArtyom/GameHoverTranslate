"""Entry point for Game Hover Translate."""

from __future__ import annotations

import sys
import traceback
from pathlib import Path

# Dev mode: project root on sys.path
if not getattr(sys, "frozen", False):
    ROOT_DEV = Path(__file__).resolve().parent
    if str(ROOT_DEV) not in sys.path:
        sys.path.insert(0, str(ROOT_DEV))


def _app_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def _write_crash(text: str) -> None:
    base = _app_dir()
    log_dirs = [base / "logs", base]
    for folder in log_dirs:
        try:
            folder.mkdir(parents=True, exist_ok=True)
        except OSError:
            continue
        for name in ("crash.log", "app.log"):
            try:
                path = folder / name
                with path.open("a", encoding="utf-8") as f:
                    f.write(text)
                    if not text.endswith("\n"):
                        f.write("\n")
                return
            except OSError:
                continue


def _message_box(title: str, text: str) -> None:
    try:
        import ctypes

        ctypes.windll.user32.MessageBoxW(0, text, title, 0x10)
    except Exception:
        print(title, text, file=sys.stderr)


def main() -> int:
    try:
        from src.app import main as app_main

        return int(app_main() or 0)
    except Exception:
        tb = traceback.format_exc()
        _write_crash(tb)
        base = _app_dir()
        _message_box(
            "Game Hover Translate — ошибка",
            "Приложение не смогло запуститься.\n\n"
            f"Логи:\n{base / 'logs' / 'crash.log'}\n{base / 'logs' / 'app.log'}\n\n"
            f"{tb[-900:]}",
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
