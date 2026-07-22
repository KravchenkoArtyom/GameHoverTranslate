from __future__ import annotations

import re
import threading
from dataclasses import dataclass, field

import requests

from src.languages import AUTO_CODE, google_code, normalize_code
from src.offline_dict import OfflineDictionary


@dataclass
class TranslationResult:
    source_text: str
    translation: str = ""
    focus_word: str = ""
    word_translation: str = ""
    phonetic: str = ""
    definitions: list[str] = field(default_factory=list)
    error: str | None = None
    source_lang: str = ""
    target_lang: str = ""
    offline_hit: bool = False
    detected_lang: str = ""  # concrete lang when source was auto


class Translator:
    """Phrase MT via Google + offline glossary fallback."""

    def __init__(
        self,
        source_lang: str = "en",
        target_lang: str = "ru",
        offline: OfflineDictionary | None = None,
        prefer_offline: bool = True,
    ) -> None:
        self.source_lang = normalize_code(source_lang)
        self.target_lang = normalize_code(target_lang)
        self.offline = offline or OfflineDictionary()
        self.prefer_offline = prefer_offline
        self._cache: dict[str, TranslationResult] = {}
        self._lock = threading.Lock()
        self._session = requests.Session()
        self._session.headers.update(
            {"User-Agent": "GameHoverTranslate/0.2 (language-learning)"}
        )

    def set_languages(self, source_lang: str, target_lang: str) -> None:
        self.source_lang = normalize_code(source_lang)
        self.target_lang = normalize_code(target_lang)
        with self._lock:
            self._cache.clear()

    def translate(
        self,
        text: str,
        focus_word: str = "",
        use_dictionary: bool = True,
        source_lang: str | None = None,
        target_lang: str | None = None,
        mode: str = "both",
    ) -> TranslationResult:
        text = (text or "").strip()
        src = normalize_code(source_lang or self.source_lang)
        tgt = normalize_code(target_lang or self.target_lang)
        mode = (mode or "both").lower()
        if mode not in {"both", "word", "phrase"}:
            mode = "both"

        if not text:
            return TranslationResult(
                source_text="",
                translation="",
                error="Текст не распознан. Наведи курсор ближе к слову и попробуй снова.",
                source_lang=src,
                target_lang=tgt,
            )

        if src != AUTO_CODE and src.lower() == tgt.lower():
            return TranslationResult(
                source_text=text,
                translation=text,
                focus_word=focus_word,
                word_translation=focus_word,
                error="Язык игры и язык перевода совпадают — выбери другую пару.",
                source_lang=src,
                target_lang=tgt,
            )

        cache_key = f"{src}|{tgt}|{text}|{focus_word}|{use_dictionary}|{mode}"
        with self._lock:
            if cache_key in self._cache:
                return self._cache[cache_key]

        # Resolve auto source → concrete language for dict / labels
        effective_src = src
        detected = ""
        if src == AUTO_CODE:
            from src.lang_detect import detect_language

            detected = detect_language(text, default="en")
            effective_src = detected
            # Still translate with Google auto for best quality MT
            # but use detected for offline dict + stopwords/focus

        result = TranslationResult(
            source_text=text,
            focus_word=focus_word,
            source_lang=src,
            target_lang=tgt,
            detected_lang=detected or (src if src != AUTO_CODE else ""),
        )
        word = (focus_word or _first_word(text, effective_src)).strip()
        result.focus_word = word

        # Offline word gloss first
        offline_word = None
        if word and self.prefer_offline:
            offline_word = self.offline.lookup(word, effective_src, tgt)
            if offline_word:
                result.word_translation = offline_word
                result.offline_hit = True

        offline_phrase = None
        if self.prefer_offline and " " not in text:
            offline_phrase = self.offline.lookup(text, effective_src, tgt)

        # MT source: keep Google auto when user chose auto (better for mixed UI)
        mt_src = src if src == AUTO_CODE else effective_src

        try:
            if mode == "word":
                if offline_word:
                    result.translation = offline_word
                    result.word_translation = offline_word
                else:
                    result.translation = self._machine_translate(word or text, mt_src, tgt)
                    result.word_translation = result.translation
            elif mode == "phrase":
                if offline_phrase:
                    result.translation = offline_phrase
                    result.offline_hit = True
                else:
                    result.translation = self._machine_translate(text, mt_src, tgt)
                if word and word.casefold() != text.casefold():
                    if offline_word:
                        result.word_translation = offline_word
            else:  # both
                if offline_phrase:
                    result.translation = offline_phrase
                    result.offline_hit = True
                else:
                    result.translation = self._machine_translate(text, mt_src, tgt)
                if word and word.casefold() != text.casefold():
                    if not offline_word:
                        try:
                            result.word_translation = self._machine_translate(
                                word, mt_src, tgt
                            )
                        except Exception:  # noqa: BLE001
                            pass
                elif word and " " not in text.strip():
                    result.word_translation = result.translation
        except Exception as exc:  # noqa: BLE001
            if offline_word or offline_phrase:
                result.translation = offline_phrase or offline_word or ""
                result.word_translation = offline_word or result.translation
                result.error = f"Сеть недоступна, показан офлайн-словарь. ({exc})"
            else:
                result.error = f"Ошибка перевода: {exc}"
                return result

        # Online dictionary extras for English learning
        if (
            use_dictionary
            and mode != "phrase"
            and _is_english_source(effective_src)
            and _looks_like_en_word(word)
        ):
            try:
                self._enrich_english_dictionary(result, word, tgt)
            except Exception:  # noqa: BLE001
                pass

        # Remember successful word gloss offline for next time
        if result.word_translation and word:
            try:
                self.offline.remember(
                    word, result.word_translation, effective_src, tgt
                )
            except Exception:  # noqa: BLE001
                pass

        with self._lock:
            self._cache[cache_key] = result
            if len(self._cache) > 256:
                self._cache.pop(next(iter(self._cache)))
        return result

    def _machine_translate(self, text: str, source: str, target: str) -> str:
        from deep_translator import GoogleTranslator
        from deep_translator.exceptions import (
            LanguageNotSupportedException,
            TranslationNotFound,
        )

        src = google_code(source)
        tgt = google_code(target)
        text = (text or "").strip()
        if not text:
            return ""
        # offline phrase check for full text
        if self.prefer_offline:
            hit = self.offline.lookup(text, source, target)
            if hit:
                return hit
        try:
            translator = GoogleTranslator(source=src, target=tgt)
            out = translator.translate(text[:4500])
            return (out or "").strip()
        except LanguageNotSupportedException as exc:
            raise RuntimeError(
                f"Язык не поддерживается переводчиком ({src}→{tgt}): {exc}"
            ) from exc
        except TranslationNotFound as exc:
            raise RuntimeError(f"Перевод не найден: {exc}") from exc
        except Exception as exc:  # noqa: BLE001
            msg = str(exc).strip() or type(exc).__name__
            if "No connection" in msg or "timed out" in msg.lower() or "11001" in msg:
                raise RuntimeError(
                    "Нет сети для перевода. Проверь интернет и попробуй снова."
                ) from exc
            raise RuntimeError(msg) from exc

    def _enrich_english_dictionary(
        self,
        result: TranslationResult,
        word: str,
        target_lang: str,
    ) -> None:
        url = f"https://api.dictionaryapi.dev/api/v2/entries/en/{word.lower()}"
        resp = self._session.get(url, timeout=5)
        if resp.status_code != 200:
            return
        data = resp.json()
        if not isinstance(data, list) or not data:
            return

        entry = data[0]
        for p in entry.get("phonetics") or []:
            if p.get("text"):
                result.phonetic = p["text"]
                break

        defs: list[str] = []
        for meaning in (entry.get("meanings") or [])[:2]:
            pos = meaning.get("partOfSpeech") or ""
            for d in (meaning.get("definitions") or [])[:1]:
                definition = (d.get("definition") or "").strip()
                if not definition:
                    continue
                try:
                    gloss = self._machine_translate(definition, "en", target_lang)
                except Exception:  # noqa: BLE001
                    gloss = definition
                label = f"({pos}) {gloss}" if pos else gloss
                defs.append(label)
                if len(defs) >= 2:
                    break
            if len(defs) >= 2:
                break
        result.definitions = defs

        if not result.word_translation:
            try:
                result.word_translation = self._machine_translate(word, "en", target_lang)
            except Exception:  # noqa: BLE001
                if defs:
                    result.word_translation = defs[0]


def _is_english_source(code: str) -> bool:
    return normalize_code(code).lower() in {"en", "en-us", "en-gb"}


def _looks_like_en_word(word: str) -> bool:
    return bool(word and re.fullmatch(r"[A-Za-z][A-Za-z''-]*", word))


def _first_word(text: str, lang: str = "en") -> str:
    from src.ocr_engine import extract_words

    words = extract_words(text, lang)
    return words[0] if words else ""
