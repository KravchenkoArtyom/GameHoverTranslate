from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from pathlib import Path

from src.paths import app_root

ROOT = app_root()
CONFIG_PATH = ROOT / "config.json"


@dataclass
class AppConfig:
    hotkey: str = "ctrl+shift+t"
    # Under-cursor quick translate (NOT ctrl+shift+s — system screenshot)
    region_hotkey: str = "ctrl+shift+q"
    # Do not use bare "escape" — RegisterHotKey would steal Esc from games.
    # Leave empty; close translation via main hotkey (toggle) or click on popup.
    close_hotkey: str = ""
    # Toggle live auto-translate overlays
    auto_hotkey: str = "ctrl+shift+a"
    target_lang: str = "ru"
    source_lang: str = "en"
    capture_width: int = 480
    capture_height: int = 100
    ocr_upscale: float = 2.0
    popup_font_size: int = 12
    popup_max_width: int = 420
    # Max lifetime if source text stays on screen (seconds); 0 = only until source gone
    auto_hide_seconds: float = 10.0
    use_dictionary: bool = True
    # both | word | phrase
    translate_mode: str = "both"
    # close window button hides to tray instead of exiting
    close_to_tray: bool = True
    # Live in tray by default — only translation popup on hotkey
    start_in_tray: bool = True
    save_vocabulary: bool = True
    prefer_offline_dict: bool = True
    # Live overlay mode
    auto_interval_seconds: float = 1.0
    auto_max_lines: int = 20
    auto_min_chars: int = 2
    # Slightly lower res = faster OCR; sticky tracks hide minor quality loss
    auto_ocr_max_width: int = 1024
    # Auto-OCR only over game-like foreground windows (never desktop / Explorer / browsers)
    auto_games_only: bool = True

    @classmethod
    def load(cls, path: Path | None = None) -> "AppConfig":
        path = path or CONFIG_PATH
        if not path.exists():
            cfg = cls()
            cfg.save(path)
            return cfg
        data = json.loads(path.read_text(encoding="utf-8"))
        known = {f.name for f in cls.__dataclass_fields__.values()}  # type: ignore[attr-defined]
        filtered = {k: v for k, v in data.items() if k in known}
        cfg = cls(**filtered)
        from src.languages import normalize_code

        cfg.source_lang = normalize_code(cfg.source_lang)
        cfg.target_lang = normalize_code(cfg.target_lang)
        if cfg.target_lang == "auto":
            cfg.target_lang = "ru"
        mode = (cfg.translate_mode or "both").lower()
        if mode not in {"both", "word", "phrase"}:
            cfg.translate_mode = "both"
        else:
            cfg.translate_mode = mode
        # Migrate away from system screenshot chord
        if (cfg.region_hotkey or "").replace(" ", "").lower() in {
            "ctrl+shift+s",
            "control+shift+s",
        }:
            cfg.region_hotkey = "ctrl+shift+q"
        # Bare Esc steals game menus when registered as global hotkey
        if (cfg.close_hotkey or "").replace(" ", "").lower() in {"esc", "escape"}:
            cfg.close_hotkey = ""
        return cfg

    def save(self, path: Path | None = None) -> None:
        path = path or CONFIG_PATH
        path.write_text(
            json.dumps(asdict(self), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
