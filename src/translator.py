from __future__ import annotations

import logging
import re
import threading
from dataclasses import dataclass, field

import requests

from src.languages import AUTO_CODE, display_name, google_code, normalize_code
from src.mt_cache import MtCache, get_mt_cache, normalize_phrase
from src.offline_dict import OfflineDictionary

log = logging.getLogger("ght")


def display_name_safe(code: str) -> str:
    try:
        return display_name(code)
    except Exception:  # noqa: BLE001
        return code or "?"


# MyMemory free API is stricter about request size than Google's web endpoint.
_MYMEMORY_MAX_CHARS = 500

# Hard network budgets — deep_translator had NO timeout and could hang 60s+
_CONNECT_TIMEOUT = 2.0
_READ_TIMEOUT = 3.5
_GOOGLE_TIMEOUT = (_CONNECT_TIMEOUT, _READ_TIMEOUT)
_MYMEMORY_TIMEOUT = (_CONNECT_TIMEOUT, 3.0)
_DICT_TIMEOUT = (_CONNECT_TIMEOUT, 1.5)

_GOOGLE_URL = "https://translate.googleapis.com/translate_a/single"
_MYMEMORY_URL = "https://api.mymemory.translated.net/get"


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
    mt_provider: str = ""  # google | mymemory | offline | cache | ""


class Translator:
    """Phrase MT via Google, with MyMemory + offline + disk cache fallbacks."""

    def __init__(
        self,
        source_lang: str = "en",
        target_lang: str = "ru",
        offline: OfflineDictionary | None = None,
        prefer_offline: bool = True,
        disk_cache: MtCache | None = None,
    ) -> None:
        self.source_lang = normalize_code(source_lang)
        self.target_lang = normalize_code(target_lang)
        self.offline = offline or OfflineDictionary()
        self.prefer_offline = prefer_offline
        self.disk_cache = disk_cache or get_mt_cache()
        self._cache: dict[str, TranslationResult] = {}
        self._lock = threading.Lock()
        self._tls = threading.local()
        self._last_mt_provider: str = ""

    def _get_session(self) -> requests.Session:
        session = getattr(self._tls, "session", None)
        if session is None:
            session = requests.Session()
            session.headers.update(
                {
                    "User-Agent": (
                        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                        "AppleWebKit/537.36 (KHTML, like Gecko) "
                        "Chrome/122.0.0.0 Safari/537.36"
                    ),
                    "Accept": "*/*",
                }
            )
            self._tls.session = session
        return session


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

        # Normalize OCR jitter so near-identical phrases hit RAM cache
        norm = normalize_phrase(text)
        fw_norm = normalize_phrase(focus_word) if focus_word else ""
        cache_key = f"{src}|{tgt}|{norm}|{fw_norm}|{int(bool(use_dictionary))}|{mode}"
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
            # Guard: detected source already is target (e.g. auto+ru on Russian UI)
            if effective_src.lower() == tgt.lower() or effective_src.lower().split(
                "-"
            )[0] == tgt.lower().split("-")[0]:
                return TranslationResult(
                    source_text=text,
                    translation=text,
                    focus_word=focus_word,
                    word_translation=focus_word or text,
                    error=(
                        f"Текст уже на языке перевода ({display_name_safe(effective_src)}) "
                        "— смени «Язык в игре» или язык перевода."
                    ),
                    source_lang=src,
                    target_lang=tgt,
                    detected_lang=detected,
                    mt_provider="",
                )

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

        # Full phrase / multi-word (core has entries like "game over")
        offline_phrase = None
        if self.prefer_offline:
            offline_phrase = self.offline.lookup(text, effective_src, tgt)

        # MT source: keep Google auto when user chose auto (better for mixed UI)
        mt_src = src if src == AUTO_CODE else effective_src

        try:
            if mode == "word":
                if offline_word:
                    result.translation = offline_word
                    result.word_translation = offline_word
                    result.mt_provider = "offline"
                else:
                    result.translation = self._machine_translate(word or text, mt_src, tgt)
                    result.word_translation = result.translation
                    result.mt_provider = self._last_mt_provider
            elif mode == "phrase":
                if offline_phrase:
                    result.translation = offline_phrase
                    result.offline_hit = True
                    result.mt_provider = "offline"
                else:
                    result.translation = self._machine_translate(text, mt_src, tgt)
                    result.mt_provider = self._last_mt_provider
                if word and word.casefold() != text.casefold():
                    if offline_word:
                        result.word_translation = offline_word
                elif word and " " not in text.strip():
                    result.word_translation = result.translation
            else:  # both — one network round-trip for phrase; word from offline or same
                if offline_phrase:
                    result.translation = offline_phrase
                    result.offline_hit = True
                    result.mt_provider = "offline"
                else:
                    result.translation = self._machine_translate(text, mt_src, tgt)
                    result.mt_provider = self._last_mt_provider
                if word and word.casefold() != text.casefold():
                    if offline_word:
                        result.word_translation = offline_word
                    # Avoid a second sequential network call (was ~2× latency).
                    # Vocab falls back to full translation when word gloss is empty.
                elif word and " " not in text.strip():
                    result.word_translation = result.translation
        except Exception as exc:  # noqa: BLE001
            if offline_word or offline_phrase:
                result.translation = offline_phrase or offline_word or ""
                result.word_translation = offline_word or result.translation
                result.mt_provider = "offline"
                result.error = f"Сеть недоступна, показан офлайн-словарь. ({exc})"
            else:
                result.error = f"Ошибка перевода: {exc}"
                return result

        # NOTE: dictionaryapi.dev extras (phonetic / definitions) intentionally
        # skipped — the popup does not display them, and the old path added
        # 1–5s plus 1–2 extra MT calls per word. use_dictionary reserved for later UI.
        _ = use_dictionary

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
            if len(self._cache) > 512:
                # Drop oldest half (dict preserves insertion order)
                for k in list(self._cache.keys())[:256]:
                    self._cache.pop(k, None)
        return result

    def _machine_translate(self, text: str, source: str, target: str) -> str:
        text = (text or "").strip()
        self._last_mt_provider = ""
        if not text:
            return ""
        # offline phrase check for full text
        if self.prefer_offline:
            hit = self.offline.lookup(text, source, target)
            if hit:
                self._last_mt_provider = "offline"
                return hit

        # Persistent phrase cache (app data/mt_cache.json)
        try:
            cached = self.disk_cache.get(source, target, text)
            if cached:
                self._last_mt_provider = "cache"
                return cached
        except Exception:  # noqa: BLE001
            pass

        # Also try concrete source if caller used "auto" key mismatch
        if source == AUTO_CODE:
            try:
                from src.lang_detect import detect_language

                det = detect_language(text, default="en")
                cached = self.disk_cache.get(det, target, text)
                if cached:
                    self._last_mt_provider = "cache"
                    return cached
            except Exception:  # noqa: BLE001
                pass

        errors: list[str] = []
        out = ""

        try:
            out = self._google_translate(text, source, target)
            if out:
                self._last_mt_provider = "google"
            else:
                errors.append("Google: пустой ответ")
        except Exception as exc:  # noqa: BLE001
            errors.append(f"Google: {_exc_msg(exc)}")
            log.info("Google translate failed, trying MyMemory: %s", errors[-1])

        if not out:
            try:
                out = self._mymemory_translate(text, source, target)
                if out:
                    self._last_mt_provider = "mymemory"
                    log.info("MyMemory fallback OK (%s→%s)", source, target)
                else:
                    errors.append("MyMemory: пустой ответ")
            except Exception as exc:  # noqa: BLE001
                errors.append(f"MyMemory: {_exc_msg(exc)}")
                log.warning("MyMemory fallback failed: %s", errors[-1])

        if out:
            try:
                # Store under concrete lang when possible (better cache hits later)
                cache_src = source
                if cache_src == AUTO_CODE:
                    try:
                        from src.lang_detect import detect_language

                        cache_src = detect_language(text, default="en")
                    except Exception:  # noqa: BLE001
                        cache_src = "en"
                self.disk_cache.put(cache_src, target, text, out)
                if source == AUTO_CODE and cache_src != AUTO_CODE:
                    self.disk_cache.put(source, target, text, out)
            except Exception:  # noqa: BLE001
                pass
            return out

        raise RuntimeError(_combine_mt_errors(errors))

    def flush_cache(self) -> None:
        try:
            self.disk_cache.flush()
        except Exception:  # noqa: BLE001
            pass

    def _google_translate(self, text: str, source: str, target: str) -> str:
        """Fast JSON Google endpoint with hard timeouts (shared Session)."""
        src = google_code(source)
        tgt = google_code(target)
        if not tgt:
            raise RuntimeError("Целевой язык не задан")
        chunk = text[:4500]
        try:
            resp = self._get_session().get(
                _GOOGLE_URL,
                params={
                    "client": "gtx",
                    "sl": src or "auto",
                    "tl": tgt,
                    "dt": "t",
                    "q": chunk,
                },
                timeout=_GOOGLE_TIMEOUT,
            )
        except requests.Timeout as exc:
            raise RuntimeError("Google: таймаут") from exc
        except requests.RequestException as exc:
            raise RuntimeError(_network_or_raw(exc)) from exc

        if resp.status_code == 429:
            raise RuntimeError("Google: слишком много запросов (429)")
        if resp.status_code >= 400:
            raise RuntimeError(f"Google: HTTP {resp.status_code}")

        try:
            data = resp.json()
        except ValueError as exc:
            raise RuntimeError("Google: неверный ответ") from exc

        # Shape: [[["translated","source",...], ...], ...]
        parts: list[str] = []
        try:
            for item in data[0] or []:
                if item and item[0]:
                    parts.append(str(item[0]))
        except (TypeError, IndexError, KeyError) as exc:
            raise RuntimeError("Google: не удалось разобрать ответ") from exc

        out = "".join(parts).strip()
        return out

    def _mymemory_translate(self, text: str, source: str, target: str) -> str:
        """MyMemory JSON API with hard timeouts (no deep_translator hang)."""
        concrete_src = source
        if not concrete_src or concrete_src.lower() == AUTO_CODE:
            try:
                from src.lang_detect import detect_language

                concrete_src = detect_language(text, default="en")
            except Exception:  # noqa: BLE001
                concrete_src = "en"

        src = _mymemory_code(concrete_src)
        tgt = _mymemory_code(target)
        if src.lower() == tgt.lower():
            raise RuntimeError(f"MyMemory: source=target ({src})")

        chunk = text[:_MYMEMORY_MAX_CHARS]
        try:
            resp = self._get_session().get(
                _MYMEMORY_URL,
                params={"q": chunk, "langpair": f"{src}|{tgt}"},
                timeout=_MYMEMORY_TIMEOUT,
            )
        except requests.Timeout as exc:
            raise RuntimeError("MyMemory: таймаут") from exc
        except requests.RequestException as exc:
            raise RuntimeError(_network_or_raw(exc)) from exc

        if resp.status_code >= 400:
            raise RuntimeError(f"MyMemory: HTTP {resp.status_code}")

        try:
            data = resp.json()
        except ValueError as exc:
            raise RuntimeError("MyMemory: неверный ответ") from exc

        try:
            out = (data.get("responseData") or {}).get("translatedText") or ""
        except AttributeError:
            out = ""
        out = str(out).strip()
        # MyMemory sometimes echoes the query or returns an error string
        if not out or out.casefold() == chunk.casefold():
            details = data.get("responseDetails") if isinstance(data, dict) else None
            if details:
                raise RuntimeError(f"MyMemory: {details}")
            return ""
        # Quota / error messages are often returned as the "translation"
        low = out.lower()
        if "query length limit" in low or "my memory" in low and "invalid" in low:
            raise RuntimeError(f"MyMemory: {out[:120]}")
        return out

    def _enrich_english_dictionary(
        self,
        result: TranslationResult,
        word: str,
        target_lang: str,
    ) -> None:
        """Phonetic (+ optional EN definitions). Never runs extra MT for defs."""
        url = f"https://api.dictionaryapi.dev/api/v2/entries/en/{word.lower()}"
        try:
            resp = self._get_session().get(url, timeout=_DICT_TIMEOUT)
        except requests.RequestException:
            return
        if resp.status_code != 200:
            return
        try:
            data = resp.json()
        except ValueError:
            return
        if not isinstance(data, list) or not data:
            return

        entry = data[0]
        for p in entry.get("phonetics") or []:
            if p.get("text"):
                result.phonetic = p["text"]
                break

        # Keep English definitions only (no second-wave MT) — overlay may use later
        defs: list[str] = []
        for meaning in (entry.get("meanings") or [])[:2]:
            pos = meaning.get("partOfSpeech") or ""
            for d in (meaning.get("definitions") or [])[:1]:
                definition = (d.get("definition") or "").strip()
                if not definition:
                    continue
                label = f"({pos}) {definition}" if pos else definition
                defs.append(label)
                if len(defs) >= 2:
                    break
            if len(defs) >= 2:
                break
        result.definitions = defs


def _is_english_source(code: str) -> bool:
    return normalize_code(code).lower() in {"en", "en-us", "en-gb"}


def _looks_like_en_word(word: str) -> bool:
    return bool(word and re.fullmatch(r"[A-Za-z][A-Za-z''-]*", word))


def _first_word(text: str, lang: str = "en") -> str:
    from src.ocr_engine import extract_words

    words = extract_words(text, lang)
    return words[0] if words else ""


# MyMemory expects BCP-47 style tags (en-GB, ru-RU), not bare ISO codes.
_MYMEMORY_LANG: dict[str, str] = {
    "en": "en-GB",
    "ru": "ru-RU",
    "uk": "uk-UA",
    "pl": "pl-PL",
    "de": "de-DE",
    "fr": "fr-FR",
    "es": "es-ES",
    "it": "it-IT",
    "pt": "pt-PT",
    "nl": "nl-NL",
    "cs": "cs-CZ",
    "sk": "sk-SK",
    "sv": "sv-SE",
    "no": "nb-NO",
    "nb": "nb-NO",
    "da": "da-DK",
    "fi": "fi-FI",
    "tr": "tr-TR",
    "ro": "ro-RO",
    "hu": "hu-HU",
    "el": "el-GR",
    "ja": "ja-JP",
    "ko": "ko-KR",
    "zh-cn": "zh-CN",
    "zh-tw": "zh-TW",
    "zh": "zh-CN",
    "ar": "ar-SA",
    "he": "he-IL",
    "hi": "hi-IN",
    "th": "th-TH",
    "vi": "vi-VN",
    "id": "id-ID",
}


def _mymemory_code(code: str) -> str:
    """Map app language codes to MyMemory BCP-47 tags."""
    if not code or code.lower() == AUTO_CODE:
        # MyMemory has no true auto; default source to English
        return "en-GB"
    key = normalize_code(code).lower()
    if key in _MYMEMORY_LANG:
        return _MYMEMORY_LANG[key]
    # Already regional (en-us) or unknown — pass through with best effort
    if "-" in key:
        parts = key.split("-", 1)
        return f"{parts[0]}-{parts[1].upper()}"
    return key


def _exc_msg(exc: BaseException) -> str:
    return (str(exc).strip() or type(exc).__name__)


def _network_or_raw(exc: BaseException) -> str:
    msg = _exc_msg(exc)
    low = msg.lower()
    if (
        "no connection" in msg
        or "timed out" in low
        or "timeout" in low
        or "таймаут" in low
        or "11001" in msg
        or "getaddrinfo" in low
        or "connection" in low
    ):
        return "Нет сети для перевода. Проверь интернет и попробуй снова."
    return msg


def _combine_mt_errors(errors: list[str]) -> str:
    if not errors:
        return "Переводчики недоступны."
    joined = " | ".join(errors)
    if any("Нет сети" in e or "таймаут" in e.lower() for e in errors):
        return f"Нет сети для перевода. Проверь интернет и попробуй снова. ({joined})"
    return f"Онлайн-перевод недоступен ({joined})"
