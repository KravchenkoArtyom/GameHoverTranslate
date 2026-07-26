"""Persistent machine-translation cache under the app directory.

Stored at:  <app_root>/data/mt_cache.json
Keeps repeated game UI phrases instant across restarts.
"""

from __future__ import annotations

import json
import re
import threading
import time
from pathlib import Path

from src.paths import data_dir

_DEFAULT_MAX = 8000
_SAVE_MIN_INTERVAL = 2.0  # seconds between disk flushes


def normalize_phrase(text: str) -> str:
    """Stable key: collapse whitespace / case / light punctuation jitter."""
    t = re.sub(r"\s+", " ", (text or "").strip()).casefold()
    t = re.sub(r"[^\w\s]+", " ", t, flags=re.UNICODE)
    return re.sub(r"\s+", " ", t).strip()


def cache_key(source_lang: str, target_lang: str, text: str) -> str:
    return f"{(source_lang or '').lower()}|{(target_lang or '').lower()}|{normalize_phrase(text)}"


class MtCache:
    """Thread-safe memory + disk phrase cache."""

    def __init__(
        self,
        path: Path | None = None,
        max_entries: int = _DEFAULT_MAX,
    ) -> None:
        self.path = path or (data_dir() / "mt_cache.json")
        self.max_entries = max(200, int(max_entries))
        self._lock = threading.Lock()
        self._data: dict[str, str] = {}
        self._dirty = False
        self._last_save = 0.0
        self._load()

    def _load(self) -> None:
        if not self.path.exists():
            return
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                # support {"entries": {...}} or flat map
                entries = raw.get("entries") if "entries" in raw else raw
                if isinstance(entries, dict):
                    self._data = {
                        str(k): str(v)
                        for k, v in entries.items()
                        if isinstance(k, str) and isinstance(v, str) and v.strip()
                    }
        except (OSError, json.JSONDecodeError, TypeError):
            self._data = {}

    def get(self, source_lang: str, target_lang: str, text: str) -> str | None:
        key = cache_key(source_lang, target_lang, text)
        if not key.endswith("|") and not normalize_phrase(text):
            return None
        with self._lock:
            hit = self._data.get(key)
            return hit if hit else None

    def put(self, source_lang: str, target_lang: str, text: str, translation: str) -> None:
        tr = (translation or "").strip()
        src = (text or "").strip()
        if not tr or not src:
            return
        # Don't cache identity / noise
        if normalize_phrase(tr) == normalize_phrase(src):
            return
        key = cache_key(source_lang, target_lang, src)
        with self._lock:
            self._data[key] = tr
            if len(self._data) > self.max_entries:
                # Drop oldest ~half (dict preserves insertion order in 3.7+)
                drop = len(self._data) - self.max_entries // 2
                for k in list(self._data.keys())[: max(1, drop)]:
                    self._data.pop(k, None)
            self._dirty = True
            now = time.monotonic()
            if now - self._last_save >= _SAVE_MIN_INTERVAL:
                self._flush_unlocked()

    def flush(self) -> None:
        with self._lock:
            self._flush_unlocked()

    def _flush_unlocked(self) -> None:
        if not self._dirty:
            return
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            payload = {
                "version": 1,
                "count": len(self._data),
                "entries": self._data,
            }
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(
                json.dumps(payload, ensure_ascii=False, indent=0),
                encoding="utf-8",
            )
            tmp.replace(self.path)
            self._dirty = False
            self._last_save = time.monotonic()
        except OSError:
            pass

    def stats(self) -> tuple[int, Path]:
        with self._lock:
            return len(self._data), self.path


# Process-wide singleton (app directory)
_GLOBAL: MtCache | None = None
_GLOBAL_LOCK = threading.Lock()


def get_mt_cache() -> MtCache:
    global _GLOBAL
    with _GLOBAL_LOCK:
        if _GLOBAL is None:
            _GLOBAL = MtCache()
        return _GLOBAL
