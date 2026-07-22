from __future__ import annotations

import asyncio
import re
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

from PIL import Image

from src.languages import ocr_tag_for, script_for, stopwords_for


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


class OcrEngine:
    """Windows built-in OCR (winocr) — language selectable, offline, low CPU."""

    def __init__(self, lang: str = "en") -> None:
        self.lang = lang
        self._lock = threading.Lock()
        self._error: str | None = None
        self._ready = False
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="ocr")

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
        try:
            from winrt.windows.media.ocr import OcrEngine

            out: list[tuple[str, str]] = []
            for lang in OcrEngine.available_recognizer_languages:
                out.append((lang.language_tag, lang.display_name))
            return out
        except Exception:  # noqa: BLE001
            return []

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
        self._ensure_loaded()
        if not self._ready:
            raise RuntimeError(self._error or "OCR engine not available")

        use_lang = lang if lang is not None else self.lang
        if (use_lang or "").lower() == "auto":
            # Auto pack search is expensive; use best full-text pack then re-run with boxes
            full = self.recognize(image, "auto")
            use_lang = full.used_lang or "en"

        if threading.current_thread().name.startswith("ocr"):
            return self._recognize_lines_sync(image, use_lang)
        future = self._executor.submit(self._recognize_lines_sync, image, use_lang)
        return future.result(timeout=45)

    def _recognize_lines_sync(self, image: Image.Image, lang: str) -> list[OcrLineBox]:
        import winocr

        tag = ocr_tag_for(lang)

        async def _run(ocr_lang: str):
            return await winocr.recognize_pil(image, ocr_lang)

        def _call(ocr_lang: str):
            try:
                return asyncio.run(_run(ocr_lang))
            except RuntimeError:
                loop = asyncio.new_event_loop()
                try:
                    return loop.run_until_complete(_run(ocr_lang))
                finally:
                    loop.close()

        try:
            result = _call(tag)
        except Exception:
            try:
                result = _call(tag.split("-")[0])
            except Exception:
                result = _call("en")

        lines_out: list[OcrLineBox] = []
        try:
            ocr_lines = list(result.lines or [])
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
        tags: list[str] = []
        seen: set[str] = set()
        for tag, _name in self.available_ocr_languages():
            t = tag
            base = tag.split("-")[0]
            for cand in (t, base):
                key = cand.lower()
                if key not in seen:
                    seen.add(key)
                    tags.append(cand)
        if not tags:
            tags = ["en"]
        return tags

    def _recognize_sync(self, image: Image.Image, lang: str) -> OcrResult:
        if (lang or "").lower() == "auto":
            return self._recognize_auto(image)
        return self._recognize_one(image, lang)

    def _recognize_auto(self, image: Image.Image) -> OcrResult:
        """Try all installed Windows OCR packs and pick the best text."""
        from src.lang_detect import detect_language

        tags = self._installed_ocr_tags()
        best: OcrResult | None = None
        best_score = -1.0
        tried = 0
        for tag in tags:
            tried += 1
            try:
                # Map pack tag to our app lang code for word extraction
                app_lang = tag.split("-")[0]
                if tag.lower().startswith("zh-hant"):
                    app_lang = "zh-TW"
                elif tag.lower().startswith("zh"):
                    app_lang = "zh-CN"
                cand = self._recognize_one(image, app_lang, force_tag=tag)
            except Exception:  # noqa: BLE001
                continue
            score = self._score_ocr_text(cand.text)
            if score > best_score:
                best_score = score
                best = cand
        if best is None or not best.text:
            # Last resort: plain English
            best = self._recognize_one(image, "en")
            tried = max(tried, 1)

        # Refine language label from text content
        detected = detect_language(best.text, default=best.used_lang or "en")
        words = extract_words(best.text, detected)
        return OcrResult(
            text=best.text,
            words=words,
            primary_word=words[0] if words else best.primary_word,
            used_lang=detected,
            candidates=tried,
        )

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
            try:
                return asyncio.run(_run(ocr_lang))
            except RuntimeError:
                loop = asyncio.new_event_loop()
                try:
                    return loop.run_until_complete(_run(ocr_lang))
                finally:
                    loop.close()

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
