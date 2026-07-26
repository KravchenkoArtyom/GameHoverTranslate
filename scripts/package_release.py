"""Post-build: arrange dist/GameHoverTranslate into a clean release layout."""

from __future__ import annotations

import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DIST = ROOT / "dist" / "GameHoverTranslate"
ASSETS_SRC = ROOT / "assets"
PACKAGING = ROOT / "packaging"


def main() -> int:
    if not DIST.exists():
        print(f"[ERROR] Build output missing: {DIST}")
        return 1

    # User-facing assets next to exe (shortcuts + tray)
    assets_dst = DIST / "assets"
    assets_dst.mkdir(parents=True, exist_ok=True)
    for name in ("icon.ico", "icon_256.png", "icon_preview.png"):
        src = ASSETS_SRC / name
        if src.exists():
            shutil.copy2(src, assets_dst / name)

    # Ensure data/ exists for user edits
    data_dst = DIST / "data"
    data_dst.mkdir(parents=True, exist_ok=True)
    src_data = ROOT / "data"
    if src_data.is_dir():
        for name in ("en_ru_core.json", "user_dict.json", "vocabulary.json"):
            s = src_data / name
            d = data_dst / name
            if s.exists() and not d.exists():
                shutil.copy2(s, d)

    # Default config next to exe
    cfg = DIST / "config.json"
    if not cfg.exists():
        shutil.copy2(ROOT / "config.json", cfg)

    # User docs + shortcut helper
    readme = PACKAGING / "README_USER.txt"
    if readme.exists():
        shutil.copy2(readme, DIST / "README.txt")

    shortcut_ps1 = ROOT / "scripts" / "create_desktop_shortcut.ps1"
    if shortcut_ps1.exists():
        shutil.copy2(shortcut_ps1, DIST / "create_desktop_shortcut.ps1")

    bat = DIST / "Создать ярлык на рабочий стол.bat"
    bat.write_text(
        "\r\n".join(
            [
                "@echo off",
                "chcp 65001 >nul",
                'cd /d "%~dp0"',
                'powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0create_desktop_shortcut.ps1" -AppDir "%~dp0"',
                "echo.",
                "pause",
                "",
            ]
        ),
        encoding="utf-8",
    )

    # Runtime folders
    (DIST / "logs").mkdir(exist_ok=True)
    # keep logs/.gitkeep style note
    (DIST / "logs" / "README.txt").write_text(
        "Сюда пишутся app.log и crash.log во время работы.\n",
        encoding="utf-8",
    )

    # Remove accidental root logs from previous runs inside dist
    for junk in ("app.log", "crash.log", "err.log", "out.log"):
        p = DIST / junk
        if p.exists():
            try:
                p.unlink()
            except OSError:
                pass

    print("Release layout ready:")
    print(f"  {DIST}")
    for child in sorted(DIST.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower())):
        kind = "<DIR>" if child.is_dir() else f"{child.stat().st_size:>10}"
        print(f"  {kind:>10}  {child.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
