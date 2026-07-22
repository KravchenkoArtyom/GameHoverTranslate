from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Language:
    """One supported language for OCR + translation."""

    code: str  # ISO-ish code used in config / Google Translate
    name_ru: str
    name_en: str
    ocr_tag: str  # Windows OCR / winocr language tag
    script: str  # latin | cyrillic | cjk | other


# Popular languages for games + language learning.
# Order = UI list order.
LANGUAGES: list[Language] = [
    Language("en", "Английский", "English", "en", "latin"),
    Language("ru", "Русский", "Russian", "ru", "cyrillic"),
    Language("uk", "Украинский", "Ukrainian", "uk", "cyrillic"),
    Language("pl", "Польский", "Polish", "pl", "latin"),
    Language("de", "Немецкий", "German", "de", "latin"),
    Language("fr", "Французский", "French", "fr", "latin"),
    Language("es", "Испанский", "Spanish", "es", "latin"),
    Language("it", "Итальянский", "Italian", "it", "latin"),
    Language("pt", "Португальский", "Portuguese", "pt", "latin"),
    Language("nl", "Нидерландский", "Dutch", "nl", "latin"),
    Language("cs", "Чешский", "Czech", "cs", "latin"),
    Language("sk", "Словацкий", "Slovak", "sk", "latin"),
    Language("sv", "Шведский", "Swedish", "sv", "latin"),
    Language("no", "Норвежский", "Norwegian", "nb", "latin"),
    Language("da", "Датский", "Danish", "da", "latin"),
    Language("fi", "Финский", "Finnish", "fi", "latin"),
    Language("tr", "Турецкий", "Turkish", "tr", "latin"),
    Language("ro", "Румынский", "Romanian", "ro", "latin"),
    Language("hu", "Венгерский", "Hungarian", "hu", "latin"),
    Language("el", "Греческий", "Greek", "el", "other"),
    Language("ja", "Японский", "Japanese", "ja", "cjk"),
    Language("ko", "Корейский", "Korean", "ko", "cjk"),
    Language("zh-CN", "Китайский (упр.)", "Chinese (Simplified)", "zh-Hans", "cjk"),
    Language("zh-TW", "Китайский (трад.)", "Chinese (Traditional)", "zh-Hant", "cjk"),
    Language("ar", "Арабский", "Arabic", "ar", "other"),
    Language("he", "Иврит", "Hebrew", "he", "other"),
    Language("hi", "Хинди", "Hindi", "hi", "other"),
    Language("th", "Тайский", "Thai", "th", "other"),
    Language("vi", "Вьетнамский", "Vietnamese", "vi", "latin"),
    Language("id", "Индонезийский", "Indonesian", "id", "latin"),
]

# Special pseudo-code: auto-detect source language for machine translation only
AUTO_CODE = "auto"

_BY_CODE: dict[str, Language] = {lang.code.lower(): lang for lang in LANGUAGES}
# Also index short forms
_BY_CODE["zh"] = _BY_CODE["zh-cn"]


def get_language(code: str) -> Language | None:
    if not code or code.lower() == AUTO_CODE:
        return None
    return _BY_CODE.get(code.lower())


def normalize_code(code: str) -> str:
    code = (code or "en").strip()
    if code.lower() == AUTO_CODE:
        return AUTO_CODE
    lang = get_language(code)
    return lang.code if lang else code.lower()


def display_name(code: str, *, russian: bool = True) -> str:
    if code.lower() == AUTO_CODE:
        return "Авто (определить)" if russian else "Auto-detect"
    lang = get_language(code)
    if not lang:
        return code
    return lang.name_ru if russian else lang.name_en


def ui_choices(*, include_auto: bool = False) -> list[tuple[str, str]]:
    """Return (code, label) pairs for dropdowns."""
    items: list[tuple[str, str]] = []
    if include_auto:
        items.append((AUTO_CODE, "Авто (определить язык)"))
    for lang in LANGUAGES:
        items.append((lang.code, f"{lang.name_ru} / {lang.name_en}"))
    return items


def ocr_tag_for(code: str) -> str:
    lang = get_language(code)
    if lang:
        return lang.ocr_tag
    # Fallback: use code as-is (winocr may accept it)
    return code.split("-")[0]


def google_code(code: str) -> str:
    """Map our codes to deep-translator / Google Translate codes."""
    if code.lower() == AUTO_CODE:
        return "auto"
    # deep-translator uses zh-CN / zh-TW already; some libs want 'zh-cn'
    mapping = {
        "zh-CN": "zh-CN",
        "zh-TW": "zh-TW",
        "no": "no",
    }
    return mapping.get(code, code)


def script_for(code: str) -> str:
    lang = get_language(code)
    return lang.script if lang else "latin"


# Common function words to skip when picking a focus lemma (learning mode)
STOPWORDS: dict[str, set[str]] = {
    "en": {
        "the", "a", "an", "to", "of", "and", "or", "in", "on", "at", "for",
        "is", "are", "was", "were", "be", "as", "by", "with", "from", "it",
        "this", "that", "you", "your", "my", "we", "they", "he", "she", "not",
        "do", "does", "did", "have", "has", "had", "will", "would", "can",
    },
    "ru": {
        "и", "в", "во", "не", "на", "я", "что", "тот", "быть", "с", "со", "а",
        "как", "это", "по", "но", "они", "к", "у", "же", "вы", "за", "бы", "от",
        "из", "он", "мы", "то", "о", "она", "для", "ты", "или", "если", "уже",
    },
    "pl": {
        "i", "w", "z", "na", "do", "to", "nie", "się", "że", "o", "a", "jak",
        "jest", "co", "po", "za", "od", "dla", "czy", "ale", "już", "tak", "tylko",
    },
    "de": {
        "der", "die", "das", "und", "in", "den", "von", "zu", "mit", "sich",
        "des", "auf", "für", "ist", "im", "dem", "nicht", "ein", "eine", "als",
        "auch", "es", "an", "werden", "aus", "er", "hat", "dass", "sie", "nach",
    },
    "fr": {
        "le", "la", "les", "de", "des", "un", "une", "et", "en", "à", "a", "est",
        "dans", "pour", "du", "au", "que", "qui", "ne", "pas", "ce", "se", "il",
        "sur", "avec", "son", "plus", "par", "je", "ou", "mais",
    },
    "es": {
        "el", "la", "los", "las", "de", "del", "y", "en", "un", "una", "que",
        "a", "por", "con", "no", "se", "es", "para", "su", "al", "lo", "como",
        "más", "pero", "sus", "le", "ya", "o", "este", "sí", "porque",
    },
    "it": {
        "il", "lo", "la", "i", "gli", "le", "di", "a", "da", "in", "con", "su",
        "per", "tra", "fra", "e", "che", "non", "un", "una", "è", "sono", "si",
        "come", "più", "ma", "o", "questo", "questa",
    },
    "pt": {
        "o", "a", "os", "as", "de", "do", "da", "em", "um", "uma", "e", "que",
        "para", "com", "não", "por", "se", "na", "no", "é", "mais", "as", "dos",
        "como", "mas", "ao", "ele", "das", "seu", "sua",
    },
    "uk": {
        "і", "й", "в", "у", "на", "з", "із", "та", "не", "що", "це", "як", "до",
        "за", "від", "для", "про", "але", "чи", "він", "вона", "вони", "ми", "ти",
    },
    "ja": set(),
    "ko": set(),
    "zh-CN": set(),
    "zh-TW": set(),
}


def stopwords_for(code: str) -> set[str]:
    code = normalize_code(code)
    if code == AUTO_CODE:
        return STOPWORDS["en"]
    return STOPWORDS.get(code, set()) | STOPWORDS.get(code.split("-")[0], set())
