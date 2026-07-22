from __future__ import annotations

import re
from collections import Counter

# Common function words for Latin-script disambiguation
_MARKERS: dict[str, set[str]] = {
    "en": {
        "the", "and", "you", "that", "with", "for", "this", "have", "from",
        "not", "are", "was", "were", "been", "will", "your", "what", "when",
        "open", "close", "press", "door", "item", "use", "take",
    },
    "de": {
        "der", "die", "das", "und", "ist", "nicht", "ein", "eine", "mit",
        "auf", "für", "von", "den", "dem", "sich", "auch", "oder", "werden",
        "tür", "öffnen", "drücken", "nehmen",
    },
    "fr": {
        "les", "des", "une", "est", "dans", "pour", "que", "qui", "pas",
        "avec", "sur", "plus", "vous", "nous", "porte", "ouvrir", "appuyer",
    },
    "es": {
        "los", "las", "del", "una", "por", "con", "para", "que", "como",
        "más", "pero", "este", "esta", "puerta", "abrir", "presionar",
    },
    "it": {
        "che", "non", "una", "per", "con", "sono", "della", "questo",
        "questa", "porta", "aprire", "premere", "prendere",
    },
    "pt": {
        "não", "uma", "para", "com", "por", "que", "mais", "este", "esta",
        "porta", "abrir", "pressionar",
    },
    "pl": {
        "nie", "się", "jest", "jak", "czy", "tylko", "przez", "oraz",
        "drzwi", "otwórz", "naciśnij", "weź", "użyj", "przedmiot",
    },
    "nl": {
        "het", "een", "van", "niet", "met", "voor", "dat", "zijn", "ook",
        "deur", "openen", "druk",
    },
    "ru": {
        "и", "в", "не", "на", "что", "это", "как", "для", "он", "она",
        "дверь", "открыть", "нажми", "взять", "использовать", "предмет",
    },
    "uk": {
        "і", "в", "не", "на", "що", "це", "як", "для", "він", "вона",
        "двері", "відкрити", "натисни", "взяти",
    },
}


def _script_votes(text: str) -> Counter:
    counts: Counter = Counter()
    for ch in text:
        o = ord(ch)
        if "A" <= ch <= "Z" or "a" <= ch <= "z" or ch in "ÀÁÂÃÄÅÆÇÈÉÊËÌÍÎÏÐÑÒÓÔÕÖØÙÚÛÜÝÞßàáâãäåæçèéêëìíîïðñòóôõöøùúûüýþÿ":
            counts["latin"] += 1
        elif 0x0400 <= o <= 0x04FF or 0x0500 <= o <= 0x052F:
            counts["cyrillic"] += 1
        elif 0x3040 <= o <= 0x30FF:
            counts["japanese"] += 1  # hiragana/katakana
        elif 0x4E00 <= o <= 0x9FFF or 0x3400 <= o <= 0x4DBF:
            counts["cjk"] += 1
        elif 0xAC00 <= o <= 0xD7AF:
            counts["korean"] += 1
        elif 0x0600 <= o <= 0x06FF:
            counts["arabic"] += 1
        elif 0x0590 <= o <= 0x05FF:
            counts["hebrew"] += 1
        elif 0x0E00 <= o <= 0x0E7F:
            counts["thai"] += 1
        elif 0x0900 <= o <= 0x097F:
            counts["hindi"] += 1
        elif 0x0370 <= o <= 0x03FF:
            counts["greek"] += 1
    return counts


def _tokenize(text: str) -> list[str]:
    return re.findall(r"[^\W\d_]+", text.lower(), flags=re.UNICODE)


def _score_markers(tokens: list[str], lang: str) -> int:
    marks = _MARKERS.get(lang, set())
    if not marks:
        return 0
    return sum(1 for t in tokens if t in marks)


def detect_language(text: str, default: str = "en") -> str:
    """
    Lightweight offline language guess for game UI strings.
    Returns ISO-ish code used by this app (en, ru, pl, ja, zh-CN, ...).
    """
    text = (text or "").strip()
    if not text:
        return default

    scripts = _script_votes(text)
    if not scripts:
        return default

    top_script, top_n = scripts.most_common(1)[0]
    total = sum(scripts.values()) or 1

    # Strong non-Latin scripts
    if top_script == "korean" and top_n / total > 0.2:
        return "ko"
    if top_script == "japanese" and top_n / total > 0.15:
        return "ja"
    if top_script == "cjk" and top_n / total > 0.3:
        # Simplified vs traditional hard offline → simplified default
        return "zh-CN"
    if top_script == "arabic" and top_n / total > 0.3:
        return "ar"
    if top_script == "hebrew" and top_n / total > 0.3:
        return "he"
    if top_script == "thai" and top_n / total > 0.3:
        return "th"
    if top_script == "hindi" and top_n / total > 0.3:
        return "hi"
    if top_script == "greek" and top_n / total > 0.3:
        return "el"

    if top_script == "cyrillic" and top_n / total > 0.25:
        tokens = _tokenize(text)
        ru = _score_markers(tokens, "ru")
        uk = _score_markers(tokens, "uk")
        # Ukrainian-specific letters
        if re.search(r"[іїєґІЇЄҐ]", text):
            uk += 3
        if re.search(r"[ыэъёЫЭЪЁ]", text):
            ru += 3
        return "uk" if uk > ru else "ru"

    # Latin family
    tokens = _tokenize(text)
    if not tokens:
        return default

    scores = {lang: _score_markers(tokens, lang) for lang in _MARKERS if lang not in {"ru", "uk"}}
    # Diacritic hints
    if re.search(r"[ąćęłńóśźżĄĆĘŁŃÓŚŹŻ]", text):
        scores["pl"] = scores.get("pl", 0) + 4
    if re.search(r"[äöüßÄÖÜ]", text):
        scores["de"] = scores.get("de", 0) + 3
    if re.search(r"[àâçéèêëîïôùûüÿœæ]", text, re.I):
        scores["fr"] = scores.get("fr", 0) + 2
    if re.search(r"[ñ¿¡]", text, re.I):
        scores["es"] = scores.get("es", 0) + 2
    if re.search(r"[ãõáéíóúâêôç]", text, re.I):
        scores["pt"] = scores.get("pt", 0) + 1

    best_lang, best_score = max(scores.items(), key=lambda kv: kv[1])
    if best_score <= 0:
        return default
    # Require at least one clear hit for short strings
    if len(tokens) <= 2 and best_score < 1:
        return default
    return best_lang


def detect_language_online(text: str, default: str = "en") -> str:
    """Try online detector; fall back to offline heuristics."""
    text = (text or "").strip()
    if not text:
        return default
    offline = detect_language(text, default=default)
    # For strong script signals offline is enough
    scripts = _script_votes(text)
    if scripts:
        top, n = scripts.most_common(1)[0]
        if top in {"cyrillic", "cjk", "japanese", "korean", "arabic"} and n >= 2:
            return offline
    try:
        from deep_translator import single_detection

        # deep_translator single_detection may need API key for some backends;
        # try without first — if fails, offline.
        code = single_detection(text[:200], api_key=None)  # type: ignore[arg-type]
        if isinstance(code, str) and code:
            code = code.lower().split("-")[0]
            mapping = {
                "zh": "zh-CN",
                "zh-cn": "zh-CN",
                "zh-tw": "zh-TW",
                "nb": "no",
                "nn": "no",
            }
            return mapping.get(code, code)
    except Exception:
        pass
    # Alternate: GoogleTranslator source auto doesn't expose lang easily.
    return offline
