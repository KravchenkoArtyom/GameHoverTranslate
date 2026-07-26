from __future__ import annotations

import asyncio
import logging
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

from PIL import Image

from src.languages import ocr_tag_for, script_for, stopwords_for

log = logging.getLogger("ght")

# Auto OCR: stop trying more packs once we have a solid hit (saves multi-lang cost)
_AUTO_GOOD_ENOUGH = 18.0
_AUTO_EXCELLENT = 48.0
_AUTO_MAX_PACKS = 3
_TAGS_CACHE_TTL = 90.0


@dataclass
class OcrResult:
    text: str
    words: list[str]
    primary_word: str
    used_lang: str = "en"
    candidates: int = 1


@dataclass
class OcrLineBox:
    """One OCR line with axis-aligned box in image pixel coordinates."""

    text: str
    left: float
    top: float
    width: float
    height: float

    @property
    def right(self) -> float:
        return self.left + self.width

    @property
    def bottom(self) -> float:
        return self.top + self.height


@dataclass
class OcrDetailed:
    """Single OCR pass: full text + line boxes (no double recognition)."""

    result: OcrResult
    lines: list[OcrLineBox]


class OcrEngine:
    """Windows built-in OCR (winocr) — language selectable, offline, low CPU."""

    def __init__(self, lang: str = "en") -> None:
        self.lang = lang
        self._lock = threading.Lock()
        self._error: str | None = None
        self._ready = False
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="ocr")
        # Reuse one asyncio loop on the OCR worker thread (asyncio.run is expensive)
        self._loop: asyncio.AbstractEventLoop | None = None
        self._loop_thread_id: int | None = None
        # Auto mode: sticky pack + cached install list
        self._last_auto_tag: str | None = None
        self._tags_cache: list[str] | None = None
        self._tags_cache_at: float = 0.0
        self._avail_cache: list[tuple[str, str]] | None = None
        self._avail_cache_at: float = 0.0

    def set_language(self, lang: str) -> None:
        """Switch OCR language (e.g. pl, en, ja). Takes effect on next recognize()."""
        self.lang = lang

    def _ensure_loaded(self) -> None:
        if self._ready or self._error:
            return
        with self._lock:
            if self._ready or self._error:
                return
            try:
                import winocr  # noqa: F401

                self._ready = True
            except Exception as exc:  # noqa: BLE001
                self._error = f"OCR failed to load: {exc}"

    def _get_loop(self) -> asyncio.AbstractEventLoop:
        tid = threading.get_ident()
        if self._loop is not None and self._loop_thread_id == tid and not self._loop.is_closed():
            return self._loop
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        self._loop = loop
        self._loop_thread_id = tid
        return loop

    def _run_async(self, coro):  # type: ignore[no-untyped-def]
        """Run a winocr coroutine on a reused event loop (worker thread)."""
        loop = self._get_loop()
        return loop.run_until_complete(coro)

    @property
    def ready(self) -> bool:
        self._ensure_loaded()
        return self._ready

    @property
    def load_error(self) -> str | None:
        self._ensure_loaded()
        return self._error

    def available_ocr_languages(self) -> list[tuple[str, str]]:
        """Return (tag, display_name) installed in Windows OCR packs."""
        now = time.monotonic()
        if self._avail_cache is not None and (now - self._avail_cache_at) < _TAGS_CACHE_TTL:
            return self._avail_cache
        try:
            from winrt.windows.media.ocr import OcrEngine

            out: list[tuple[str, str]] = []
            for lang in OcrEngine.available_recognizer_languages:
                out.append((lang.language_tag, lang.display_name))
            self._avail_cache = out
            self._avail_cache_at = now
            return out
        except Exception:  # noqa: BLE001
            return self._avail_cache or []

    def has_language_pack(self, lang: str) -> bool:
        """True if Windows OCR has a pack matching our language code."""
        from src.languages import ocr_tag_for

        if not lang or lang == "auto":
            return True
        want = ocr_tag_for(lang).lower()
        want_base = want.split("-")[0]
        for tag, _name in self.available_ocr_languages():
            t = tag.lower()
            if t == want or t.startswith(want + "-") or t.split("-")[0] == want_base:
                return True
            if want_base == "zh" and t.startswith("zh"):
                return True
        return False

    def shutdown(self) -> None:
        """Stop background OCR worker (call on app exit)."""
        try:
            self._executor.shutdown(wait=False, cancel_futures=True)
        except TypeError:
            # Python < 3.9 cancel_futures
            self._executor.shutdown(wait=False)
        except Exception:  # noqa: BLE001
            pass
        loop = self._loop
        self._loop = None
        if loop is not None and not loop.is_closed():
            try:
                loop.call_soon_threadsafe(loop.stop)
            except Exception:  # noqa: BLE001
                pass
            try:
                loop.close()
            except Exception:  # noqa: BLE001
                pass

    def recognize(self, image: Image.Image, lang: str | None = None) -> OcrResult:
        self._ensure_loaded()
        if not self._ready:
            raise RuntimeError(self._error or "OCR engine not available")

        use_lang = lang if lang is not None else self.lang
        # Avoid deadlock if somehow called from the OCR worker thread itself
        if threading.current_thread().name.startswith("ocr"):
            return self._recognize_sync(image, use_lang)
        # Auto may try several packs — allow more time
        timeout = 60 if (use_lang or "").lower() == "auto" else 30
        future = self._executor.submit(self._recognize_sync, image, use_lang)
        return future.result(timeout=timeout)

    def recognize_lines(
        self, image: Image.Image, lang: str | None = None
    ) -> list[OcrLineBox]:
        """OCR returning each line with a bounding box (image coordinates)."""
        return self.recognize_detailed(image, lang).lines

    def recognize_detailed(
        self, image: Image.Image, lang: str | None = None
    ) -> OcrDetailed:
        """One Windows OCR pass → full text + line boxes (avoids double OCR)."""
        self._ensure_loaded()
        if not self._ready:
            raise RuntimeError(self._error or "OCR engine not available")

        use_lang = lang if lang is not None else self.lang
        timeout = 60 if (use_lang or "").lower() == "auto" else 45
        if threading.current_thread().name.startswith("ocr"):
            return self._recognize_detailed_sync(image, use_lang)
        future = self._executor.submit(self._recognize_detailed_sync, image, use_lang)
        return future.result(timeout=timeout)

    def _recognize_detailed_sync(self, image: Image.Image, lang: str) -> OcrDetailed:
        if (lang or "").lower() == "auto":
            # Pack search once; keep lines from the winning pass (no second OCR).
            best = self._recognize_auto_detailed(image)
            return best

        raw_result, lines = self._ocr_raw_with_lines(image, lang)
        text = (getattr(raw_result, "text", None) or "").strip()
        if not text and lines:
            text = " ".join(lb.text for lb in lines)
        text = re.sub(r"\s+", " ", text).strip()
        words = extract_words(text, lang)
        ocr = OcrResult(
            text=text,
            words=words,
            primary_word=words[0] if words else "",
            used_lang=lang,
            candidates=1,
        )
        return OcrDetailed(result=ocr, lines=lines)

    def _recognize_auto_detailed(self, image: Image.Image) -> OcrDetailed:
        """Try installed OCR packs (sticky + early exit); return best text + boxes."""
        from src.lang_detect import detect_language

        tags = self._auto_tag_order()
        best: OcrDetailed | None = None
        best_score = -1.0
        best_tag = "en"
        tried = 0
        for tag in tags:
            tried += 1
            try:
                app_lang = self._app_lang_from_tag(tag)
                raw, lines = self._ocr_raw_with_lines(image, app_lang, force_tag=tag)
                text = re.sub(r"\s+", " ", (getattr(raw, "text", None) or "")).strip()
                if not text and lines:
                    text = " ".join(lb.text for lb in lines)
                text = re.sub(r"\s+", " ", text).strip()
                words = extract_words(text, app_lang)
                cand = OcrDetailed(
                    result=OcrResult(
                        text=text,
                        words=words,
                        primary_word=words[0] if words else "",
                        used_lang=app_lang,
                        candidates=tried,
                    ),
                    lines=lines,
                )
            except Exception:  # noqa: BLE001
                continue
            score = self._score_ocr_text(cand.result.text)
            if score > best_score:
                best_score = score
                best = cand
                best_tag = tag
            # Sticky / first pack already readable → skip other languages
            if tried == 1 and best_score >= _AUTO_GOOD_ENOUGH:
                break
            if best_score >= _AUTO_EXCELLENT:
                break
            if tried >= _AUTO_MAX_PACKS and best_score > 0:
                break

        if best is None or not best.result.text:
            raw, lines = self._ocr_raw_with_lines(image, "en")
            text = re.sub(r"\s+", " ", (getattr(raw, "text", None) or "")).strip()
            words = extract_words(text, "en")
            best = OcrDetailed(
                result=OcrResult(
                    text=text,
                    words=words,
                    primary_word=words[0] if words else "",
                    used_lang="en",
                    candidates=max(tried, 1),
                ),
                lines=lines,
            )
            best_tag = "en"
        else:
            self._last_auto_tag = best_tag

        detected = detect_language(best.result.text, default=best.result.used_lang or "en")
        words = extract_words(best.result.text, detected)
        best.result = OcrResult(
            text=best.result.text,
            words=words,
            primary_word=words[0] if words else best.result.primary_word,
            used_lang=detected,
            candidates=best.result.candidates,
        )
        return best

    @staticmethod
    def _app_lang_from_tag(tag: str) -> str:
        t = (tag or "").lower()
        if t.startswith("zh-hant") or t.startswith("zh-tw"):
            return "zh-TW"
        if t.startswith("zh"):
            return "zh-CN"
        return tag.split("-")[0] if tag else "en"

    def _ocr_raw_with_lines(
        self,
        image: Image.Image,
        lang: str,
        force_tag: str | None = None,
    ) -> tuple[object, list[OcrLineBox]]:
        import winocr

        tag = force_tag or ocr_tag_for(lang)

        async def _run(ocr_lang: str):
            return await winocr.recognize_pil(image, ocr_lang)

        def _call(ocr_lang: str):
            return self._run_async(_run(ocr_lang))

        try:
            result = _call(tag)
        except Exception:
            try:
                result = _call(tag.split("-")[0])
            except Exception:
                result = _call("en")

        return result, _lines_from_winocr(result)

    def _recognize_lines_sync(self, image: Image.Image, lang: str) -> list[OcrLineBox]:
        return self._recognize_detailed_sync(image, lang).lines

    def _score_ocr_text(self, text: str) -> float:
        """Higher is better: prefer longer, letter-rich results."""
        text = (text or "").strip()
        if not text:
            return 0.0
        letters = sum(1 for c in text if c.isalpha())
        alnum = sum(1 for c in text if c.isalnum())
        junk = sum(1 for c in text if c in r"@#$%^&*_=+[]{}|\\<>~`")
        words = [w for w in re.split(r"\s+", text) if w]
        score = letters * 1.5 + alnum * 0.3 + len(words) * 2.0 - junk * 3.0
        # Slight boost for multi-word UI lines
        if len(words) >= 2:
            score += 2.0
        return score

    def _installed_ocr_tags(self) -> list[str]:
        """One pack tag per language family (prefer en-US over bare en)."""
        now = time.monotonic()
        if self._tags_cache is not None and (now - self._tags_cache_at) < _TAGS_CACHE_TTL:
            return self._tags_cache

        # Prefer longer/locale tags first so we keep en-US, not both en-US and en
        raw_tags = sorted(
            (tag for tag, _ in self.available_ocr_languages()),
            key=lambda t: (-len(t), t.lower()),
        )
        tags: list[str] = []
        seen_base: set[str] = set()
        for tag in raw_tags:
            base = tag.split("-")[0].lower()
            if tag.lower().startswith("zh-hant"):
                base = "zh-hant"
            elif tag.lower().startswith("zh"):
                base = "zh-hans"
            if base in seen_base:
                continue
            seen_base.add(base)
            tags.append(tag)
        if not tags:
            tags = ["en"]
        self._tags_cache = tags
        self._tags_cache_at = now
        return tags

    def _auto_tag_order(self) -> list[str]:
        """Sticky last-good pack first, then other unique packs (capped later)."""
        tags = list(self._installed_ocr_tags())
        sticky = self._last_auto_tag
        if sticky:
            # Match sticky even if only base form was stored
            sticky_l = sticky.lower()
            for i, t in enumerate(tags):
                if t.lower() == sticky_l or t.lower().startswith(sticky_l + "-"):
                    tags.insert(0, tags.pop(i))
                    break
            else:
                tags.insert(0, sticky)
        return tags

    def _recognize_sync(self, image: Image.Image, lang: str) -> OcrResult:
        if (lang or "").lower() == "auto":
            return self._recognize_auto(image)
        return self._recognize_one(image, lang)

    def _recognize_auto(self, image: Image.Image) -> OcrResult:
        """Auto pack selection with sticky + early exit (same policy as detailed)."""
        return self._recognize_auto_detailed(image).result

    def _recognize_one(
        self,
        image: Image.Image,
        lang: str,
        force_tag: str | None = None,
    ) -> OcrResult:
        import winocr

        tag = force_tag or ocr_tag_for(lang)

        async def _run(ocr_lang: str) -> str:
            result = await winocr.recognize_pil(image, ocr_lang)
            return (result.text or "").strip()

        def _call(ocr_lang: str) -> str:
            return self._run_async(_run(ocr_lang))

        try:
            raw = _call(tag)
        except Exception as primary_err:  # noqa: BLE001
            fallbacks = []
            base = tag.split("-")[0]
            if base != tag:
                fallbacks.append(base)
            if tag.lower() not in {"en", "en-us"}:
                fallbacks.append("en")
            raw = ""
            last_err: Exception | None = primary_err
            for fb in fallbacks:
                try:
                    raw = _call(fb)
                    tag = fb
                    last_err = None
                    break
                except Exception as exc:  # noqa: BLE001
                    last_err = exc
            if last_err and not raw:
                raise RuntimeError(
                    f"OCR не смог распознать язык «{lang}» (pack: {tag}). "
                    f"Установите языковой пакет OCR Windows: "
                    f"Параметры → Время и язык → Язык и регион → добавьте язык. "
                    f"Детали: {last_err}"
                ) from last_err

        raw = re.sub(r"\s+", " ", raw).strip()
        words = extract_words(raw, lang)
        primary = words[0] if words else ""
        return OcrResult(
            text=raw,
            words=words,
            primary_word=primary,
            used_lang=lang,
            candidates=1,
        )


def _lines_from_winocr(result: object) -> list[OcrLineBox]:
    lines_out: list[OcrLineBox] = []
    try:
        ocr_lines = list(getattr(result, "lines", None) or [])
    except Exception:  # noqa: BLE001
        ocr_lines = []

    for line in ocr_lines:
        text = re.sub(r"\s+", " ", (getattr(line, "text", None) or "")).strip()
        if not text:
            continue
        try:
            words = list(line.words or [])
        except Exception:  # noqa: BLE001
            words = []
        if not words:
            # Fallback box: skip geometry if no words
            continue
        try:
            lefts = [float(w.bounding_rect.x) for w in words]
            tops = [float(w.bounding_rect.y) for w in words]
            rights = [
                float(w.bounding_rect.x) + float(w.bounding_rect.width) for w in words
            ]
            bottoms = [
                float(w.bounding_rect.y) + float(w.bounding_rect.height) for w in words
            ]
        except Exception:  # noqa: BLE001
            continue
        x0, y0 = min(lefts), min(tops)
        x1, y1 = max(rights), max(bottoms)
        lines_out.append(
            OcrLineBox(
                text=text,
                left=x0,
                top=y0,
                width=max(1.0, x1 - x0),
                height=max(1.0, y1 - y0),
            )
        )
    return lines_out


# Letters from major scripts used in games (Unicode-aware, no external regex lib)
_WORD_RE = re.compile(
    r"[A-Za-zÀ-ÖØ-öø-ÿĀ-žȘșȚțЁёА-яІіЇїЄєҐґ"
    r"Α-ωάέήίόύώΆ-Ώ"
    r"\u0400-\u04FF\u0500-\u052F"  # Cyrillic blocks
    r"\u0600-\u06FF"  # Arabic
    r"\u3040-\u30FF\u4E00-\u9FFF\u3400-\u4DBF"  # JP/CN
    r"\uAC00-\uD7AF"  # Korean Hangul
    r"\u0E00-\u0E7F"  # Thai
    r"\u0590-\u05FF"  # Hebrew
    r"\u0900-\u097F"  # Devanagari
    r"]+"
    r"(?:[''\-][A-Za-zÀ-ÖØ-öø-ÿĀ-žА-яЁё]+)?"
)


def extract_words(text: str, lang: str = "en") -> list[str]:
    script = script_for(lang)
    if script == "cjk":
        # Prefer whole text segments; also split CJK chars for focus if short
        parts = [p for p in re.split(r"\s+", text) if p]
        if parts:
            return parts
        # Character-level for pure CJK strings without spaces
        chars = re.findall(r"[\u3040-\u30FF\u4E00-\u9FFF\uAC00-\uD7AF]+", text)
        return chars

    words = [m.group(0).strip("-'") for m in _WORD_RE.finditer(text)]
    return [w for w in words if len(w) > 1 or script == "cjk"]


def pick_focus_word(words: list[str], full_text: str, lang: str = "en") -> str:
    """Prefer a content word near the middle of the captured phrase."""
    if not words:
        return ""
    stop = {w.lower() for w in stopwords_for(lang)}
    content = [w for w in words if w.lower() not in stop]
    pool = content or words
    return pool[len(pool) // 2]
