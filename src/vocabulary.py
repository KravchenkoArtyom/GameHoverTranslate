from __future__ import annotations

import json
import threading
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path

from src.config import ROOT

VOCAB_PATH = ROOT / "data" / "vocabulary.json"


@dataclass
class VocabEntry:
    word: str
    translation: str
    source_lang: str
    target_lang: str
    context: str = ""
    count: int = 1
    last_seen: str = ""


class VocabularyBook:
    """History of looked-up words for learning review."""

    def __init__(self, path: Path | None = None, max_entries: int = 500) -> None:
        self.path = path or VOCAB_PATH
        self.max_entries = max_entries
        self._lock = threading.Lock()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._entries: list[VocabEntry] = self._load()

    def _load(self) -> list[VocabEntry]:
        if not self.path.exists():
            return []
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(data, list):
                return []
            out: list[VocabEntry] = []
            for item in data:
                if not isinstance(item, dict) or not item.get("word"):
                    continue
                out.append(
                    VocabEntry(
                        word=str(item.get("word", "")),
                        translation=str(item.get("translation", "")),
                        source_lang=str(item.get("source_lang", "")),
                        target_lang=str(item.get("target_lang", "")),
                        context=str(item.get("context", ""))[:200],
                        count=int(item.get("count", 1) or 1),
                        last_seen=str(item.get("last_seen", "")),
                    )
                )
            return out
        except (OSError, json.JSONDecodeError, ValueError):
            return []

    def _save(self) -> None:
        try:
            payload = [asdict(e) for e in self._entries]
            self.path.write_text(
                json.dumps(payload, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        except OSError:
            pass

    def add(
        self,
        word: str,
        translation: str,
        source_lang: str,
        target_lang: str,
        context: str = "",
    ) -> None:
        word = (word or "").strip()
        translation = (translation or "").strip()
        if not word or not translation:
            return
        now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M")
        key = (word.casefold(), source_lang.lower(), target_lang.lower())
        with self._lock:
            for e in self._entries:
                ek = (e.word.casefold(), e.source_lang.lower(), e.target_lang.lower())
                if ek == key:
                    e.count += 1
                    e.translation = translation or e.translation
                    e.last_seen = now
                    if context:
                        e.context = context[:200]
                    # move to front
                    self._entries.remove(e)
                    self._entries.insert(0, e)
                    self._save()
                    return
            self._entries.insert(
                0,
                VocabEntry(
                    word=word,
                    translation=translation,
                    source_lang=source_lang,
                    target_lang=target_lang,
                    context=(context or "")[:200],
                    count=1,
                    last_seen=now,
                ),
            )
            if len(self._entries) > self.max_entries:
                self._entries = self._entries[: self.max_entries]
            self._save()

    def list_entries(self, limit: int = 200) -> list[VocabEntry]:
        with self._lock:
            return list(self._entries[:limit])

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()
            self._save()

    def count(self) -> int:
        with self._lock:
            return len(self._entries)
