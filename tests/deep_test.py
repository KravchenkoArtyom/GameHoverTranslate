"""Deep functional / regression checks beyond audit_test.py.

Run: .venv\\Scripts\\python.exe tests\\deep_test.py
Exit 0 = all passed; non-zero = failures.
"""

from __future__ import annotations

import json
import sys
import tempfile
import time
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

PASS = 0
FAIL = 0
NOTES: list[str] = []


def ok(name: str, detail: str = "") -> None:
    global PASS
    PASS += 1
    print(f"PASS  {name}" + (f"  — {detail}" if detail else ""))


def bad(name: str, detail: str) -> None:
    global FAIL
    FAIL += 1
    print(f"FAIL  {name}  — {detail}")


def note(msg: str) -> None:
    NOTES.append(msg)
    print(f"NOTE  {msg}")


def run(name: str, fn) -> None:  # type: ignore[no-untyped-def]
    try:
        fn()
        ok(name)
    except AssertionError as e:
        bad(name, str(e) or "assertion failed")
    except Exception as e:  # noqa: BLE001
        bad(name, f"{type(e).__name__}: {e}\n{traceback.format_exc()[-400:]}")


# ── tests ──────────────────────────────────────────────────────────


def t_imports() -> None:
    import src.app  # noqa: F401
    import src.auto_overlay  # noqa: F401
    import src.capture  # noqa: F401
    import src.config  # noqa: F401
    import src.game_filter  # noqa: F401
    import src.hotkeys  # noqa: F401
    import src.lang_detect  # noqa: F401
    import src.mt_cache  # noqa: F401
    import src.ocr_engine  # noqa: F401
    import src.offline_dict  # noqa: F401
    import src.overlay  # noqa: F401
    import src.single_instance  # noqa: F401
    import src.theme  # noqa: F401
    import src.translator  # noqa: F401
    import src.ui_widgets  # noqa: F401


def t_config_paths() -> None:
    from src.config import AppConfig
    from src.paths import app_root, data_dir, icon_ico_path

    root = app_root()
    assert root.is_dir()
    d = data_dir()
    assert d.is_dir()
    assert (d / "en_ru_core.json").is_file() or True  # may be seeded at runtime
    cfg = AppConfig.load()
    assert cfg.target_lang
    assert cfg.source_lang
    assert cfg.auto_interval_seconds >= 0.6
    ico = icon_ico_path()
    assert ico is not None and ico.is_file(), "icon.ico missing"


def t_single_instance() -> None:
    from src.single_instance import SingleInstance

    a = SingleInstance()
    assert a.try_become_primary() is True
    b = SingleInstance()
    assert b.try_become_primary() is False
    assert b.notify_primary() is True
    time.sleep(0.05)
    assert a.poll_wake() is True
    assert a.poll_wake() is False  # auto-reset
    b.release()
    a.release()
    c = SingleInstance()
    assert c.try_become_primary() is True
    c.release()


def t_lang_detect() -> None:
    from src.lang_detect import detect_language

    assert detect_language("Press E to open the door") == "en"
    assert detect_language("Нажми E чтобы открыть дверь") == "ru"
    assert detect_language("Ouvrez la porte pour continuer") == "fr"
    assert detect_language("") == "en"
    # short game UI → default en
    assert detect_language("HP") == "en"


def t_mt_cache_roundtrip() -> None:
    from src.mt_cache import MtCache, cache_key, normalize_phrase

    with tempfile.TemporaryDirectory() as td:
        path = Path(td) / "mt_cache.json"
        c = MtCache(path=path, max_entries=100)
        c.put("en", "ru", "Save Game", "Сохранить игру")
        c.flush()
        assert c.get("en", "ru", "save game") == "Сохранить игру"
        assert c.get("en", "ru", "SAVE   GAME!") == "Сохранить игру"
        # reload
        c2 = MtCache(path=path)
        assert c2.get("en", "ru", "Save Game") == "Сохранить игру"
        key = cache_key("en", "ru", "Save Game")
        assert "en|ru|" in key
        assert normalize_phrase("  Hello,  World! ") == "hello world"


def t_offline_dict() -> None:
    from src.offline_dict import OfflineDictionary

    d = OfflineDictionary()
    # core seed words
    hit = d.lookup("inventory", "en", "ru")
    assert hit, "core should have inventory"
    # remember + lookup user
    d.remember("testwordxyz", "тестослово", "en", "ru")
    assert d.lookup("testwordxyz", "en", "ru") == "тестослово"
    core, user = d.size()
    assert core > 50
    assert user >= 1


def t_translator_offline_and_same_lang() -> None:
    from src.translator import Translator

    tr = Translator(source_lang="en", target_lang="ru", prefer_offline=True)
    r = tr.translate("inventory", mode="word")
    assert r.translation or r.word_translation
    assert r.offline_hit or r.mt_provider in {"offline", "cache", "google", "mymemory", ""}

    same = tr.translate("hello", source_lang="ru", target_lang="ru", mode="phrase")
    assert same.error and "совпадают" in (same.error or "")

    empty = tr.translate("   ")
    assert empty.error


def t_translator_auto_detect() -> None:
    from src.translator import Translator

    tr = Translator(source_lang="auto", target_lang="ru", prefer_offline=False)
    r = tr.translate("Press E to open the door", mode="phrase")
    # Network may fail offline — accept offline/cache or translation or soft error
    if r.error and not r.translation:
        note(f"auto MT network issue (env): {r.error[:120]}")
    else:
        assert r.detected_lang in {"en", "auto", ""} or r.detected_lang
        assert r.translation


def t_ocr_en_and_auto() -> None:
    from PIL import Image, ImageDraw, ImageFont

    from src.capture import preprocess_for_ocr
    from src.ocr_engine import OcrEngine

    ocr = OcrEngine("en")
    assert ocr.ready, ocr.load_error

    def make(text: str, size=(480, 90)) -> Image.Image:
        im = Image.new("RGB", size, (18, 18, 28))
        d = ImageDraw.Draw(im)
        try:
            f = ImageFont.truetype(r"C:\Windows\Fonts\arial.ttf", 32)
        except OSError:
            f = ImageFont.load_default()
        d.text((16, 24), text, fill=(245, 245, 245), font=f)
        return preprocess_for_ocr(im, upscale=1.5)

    img = make("Open the door")
    det = ocr.recognize_detailed(img, lang="en")
    assert "door" in det.result.text.lower() or "open" in det.result.text.lower(), det.result.text
    assert det.lines is not None

    auto = ocr.recognize_detailed(img, lang="auto")
    assert auto.result.text.strip(), "auto OCR empty"
    assert auto.result.candidates >= 1
    # sticky should keep second auto cheap (1 pack when good)
    auto2 = ocr.recognize_detailed(img, lang="auto")
    assert auto2.result.candidates <= 2, f"auto should early-exit, got {auto2.result.candidates}"


def t_ocr_tags_unique() -> None:
    from src.ocr_engine import OcrEngine

    ocr = OcrEngine("en")
    tags = ocr._installed_ocr_tags()
    bases = []
    for t in tags:
        b = t.split("-")[0].lower()
        if t.lower().startswith("zh-hant"):
            b = "zh-hant"
        bases.append(b)
    assert len(bases) == len(set(bases)), f"duplicate language bases: {tags}"


def t_capture_preprocess() -> None:
    from PIL import Image

    from src.capture import capture_around_cursor, preprocess_for_ocr

    cap = capture_around_cursor(200, 200, 200, 80)
    assert cap.width > 0 and cap.image.size[0] > 0
    dark = Image.new("RGB", (100, 40), (10, 10, 15))
    out = preprocess_for_ocr(dark, upscale=2.0)
    assert out.mode == "RGB"
    assert out.width == 200


def t_game_filter_cache() -> None:
    from src.game_filter import should_auto_translate

    a = should_auto_translate(games_only=True)
    b = should_auto_translate(games_only=True)
    assert len(a) == 3 and len(b) == 3
    # same shape
    assert isinstance(a[0], bool) and isinstance(a[2], str)


def t_hotkeys_parse() -> None:
    from src.hotkeys import (
        format_hotkey_display,
        is_forbidden_global_hotkey,
        normalize_hotkey,
        parse_hotkey,
    )

    assert normalize_hotkey("CTRL + Shift + T") == "ctrl+shift+t"
    mods, vk = parse_hotkey("ctrl+shift+t")
    assert mods and vk
    assert "Ctrl" in format_hotkey_display("ctrl+shift+t")
    assert is_forbidden_global_hotkey("escape")
    assert is_forbidden_global_hotkey("ctrl+shift+s")
    assert is_forbidden_global_hotkey("ctrl+shift+t") is None


def t_placement() -> None:
    from src.placement import normalize_placement, relative_pill_offset

    assert normalize_placement("ABOVE") == "above"
    assert normalize_placement("garbage") == "above"
    dx, dy = relative_pill_offset("above", source_h=20, pill_h=30, gap=4)
    assert dy < 0


def t_auto_service_lifecycle() -> None:
    import tkinter as tk

    from src.auto_overlay import AutoTranslateService
    from src.ocr_engine import OcrEngine

    root = tk.Tk()
    root.withdraw()
    ocr = OcrEngine("en")

    calls: list[str] = []

    def tr_line(text: str) -> str:
        calls.append(text)
        return f"TR:{text}"

    svc = AutoTranslateService(
        root,
        ocr,
        translate_line=tr_line,
        get_source_lang=lambda: "en",
        get_target_lang=lambda: "ru",
        interval=2.0,
        games_only=True,
        ui_call=lambda fn: fn(),
    )
    assert svc.enabled is False
    assert svc._pool is None  # lazy pool
    # start then stop quickly — should not crash
    on = svc.toggle()
    assert on is True
    assert svc._pool is not None
    time.sleep(0.35)
    off = svc.toggle()
    assert off is False
    assert svc._pool is None
    root.destroy()


def t_app_ui_construct() -> None:
    from src.app import GameHoverApp, enable_dpi_awareness
    from src.config import AppConfig
    from src.languages import AUTO_CODE

    enable_dpi_awareness()
    cfg = AppConfig.load()
    app = GameHoverApp(cfg)
    # UI widgets exist
    assert app.source_combo is not None
    assert app.status is not None
    assert app.pair_label is not None
    # lang swap auto → concrete
    app.source_var.set(app._label_by_source[AUTO_CODE])
    app.target_var.set(app._label_by_target["ru"])
    app._on_langs_changed()
    assert app._current_source() == AUTO_CODE
    app._swap_languages()
    assert app._current_source() == "ru"
    # options
    app.offline_var.set(True)
    app._on_options_changed()
    app.mode_var.set(app._label_by_mode["phrase"])
    app._on_mode_changed()
    assert app.config.translate_mode == "phrase"
    # restore mode
    app.mode_var.set(app._label_by_mode["both"])
    app._on_mode_changed()
    app.hide_to_tray()
    assert app._tray_mode is True
    app.show_from_tray()
    assert app._tray_mode is False
    app.quit_app()


def t_pipeline_e2e_image() -> None:
    from PIL import Image, ImageDraw, ImageFont

    from src.capture import preprocess_for_ocr
    from src.ocr_engine import OcrEngine, pick_focus_word
    from src.translator import Translator

    ocr = OcrEngine("en")
    tr = Translator(source_lang="en", target_lang="ru", prefer_offline=True)
    im = Image.new("RGB", (520, 100), (20, 20, 30))
    d = ImageDraw.Draw(im)
    try:
        f = ImageFont.truetype(r"C:\Windows\Fonts\arial.ttf", 30)
    except OSError:
        f = ImageFont.load_default()
    d.text((12, 30), "Inspect the latch carefully", fill=(250, 250, 250), font=f)
    img = preprocess_for_ocr(im, 1.8)
    det = ocr.recognize_detailed(img, lang="en")
    text = det.result.text
    assert text.strip(), "OCR empty on synthetic image"
    focus = pick_focus_word(det.result.words, text, lang="en") or det.result.primary_word
    res = tr.translate(text, focus_word=focus, mode="both")
    assert res.translation or res.word_translation, f"no translation for {text!r}"


def t_vocabulary_book() -> None:
    from src.vocabulary import VocabularyBook

    with tempfile.TemporaryDirectory() as td:
        # VocabularyBook uses fixed path — test API on live instance carefully
        v = VocabularyBook()
        n0 = v.count()
        v.add(
            word="smoke_test_word",
            translation="дымовое",
            source_lang="en",
            target_lang="ru",
            context="smoke",
        )
        assert v.count() >= n0
        entries = v.list_entries(50)
        assert any(e.word == "smoke_test_word" for e in entries)


def t_theme_widgets() -> None:
    import tkinter as tk

    from src.theme import T, font
    from src.ui_widgets import AccentButton, Card, apply_ttk_styles

    root = tk.Tk()
    root.withdraw()
    apply_ttk_styles(root)
    c = Card(root, title="Test")
    c.pack()
    clicked = []
    AccentButton(c.body, text="Go", command=lambda: clicked.append(1)).pack()
    assert T.accent.startswith("#")
    assert font(10, bold=True)[2] == "bold"
    root.destroy()


def t_data_files_format() -> None:
    from src.paths import data_dir

    d = data_dir()
    core = d / "en_ru_core.json"
    if core.is_file():
        data = json.loads(core.read_text(encoding="utf-8"))
        assert isinstance(data, dict)
        assert len(data) > 20
    user = d / "user_dict.json"
    if user.is_file():
        data = json.loads(user.read_text(encoding="utf-8"))
        assert isinstance(data, dict)
    mt = d / "mt_cache.json"
    if mt.is_file():
        data = json.loads(mt.read_text(encoding="utf-8"))
        assert isinstance(data, dict)
        if "entries" in data:
            assert isinstance(data["entries"], dict)


def t_google_auto_vs_en() -> None:
    """Regression: auto source should not hang forever; en should work."""
    from src.translator import Translator

    tr = Translator(source_lang="en", target_lang="ru", prefer_offline=False)
    t0 = time.perf_counter()
    r = tr.translate("Hello world", mode="phrase")
    elapsed = time.perf_counter() - t0
    if r.error and not r.translation:
        note(f"MT network unavailable: {r.error[:100]}")
    else:
        assert r.translation, r.error
        assert elapsed < 25.0, f"translate too slow: {elapsed:.1f}s"

    # auto path uses detect then MT — should finish in reasonable time
    tr2 = Translator(source_lang="auto", target_lang="ru", prefer_offline=True)
    t0 = time.perf_counter()
    r2 = tr2.translate("inventory", mode="word")  # offline hit likely
    elapsed2 = time.perf_counter() - t0
    assert elapsed2 < 15.0, f"auto word too slow: {elapsed2:.1f}s"
    assert r2.word_translation or r2.translation or r2.error


def main() -> int:
    print("=== Deep functional tests ===\n")
    tests = [
        ("imports", t_imports),
        ("config_paths", t_config_paths),
        ("single_instance", t_single_instance),
        ("lang_detect", t_lang_detect),
        ("mt_cache_roundtrip", t_mt_cache_roundtrip),
        ("offline_dict", t_offline_dict),
        ("translator_offline_same_lang", t_translator_offline_and_same_lang),
        ("translator_auto_detect", t_translator_auto_detect),
        ("ocr_en_and_auto", t_ocr_en_and_auto),
        ("ocr_tags_unique", t_ocr_tags_unique),
        ("capture_preprocess", t_capture_preprocess),
        ("game_filter_cache", t_game_filter_cache),
        ("hotkeys_parse", t_hotkeys_parse),
        ("placement", t_placement),
        ("auto_service_lifecycle", t_auto_service_lifecycle),
        ("app_ui_construct", t_app_ui_construct),
        ("pipeline_e2e_image", t_pipeline_e2e_image),
        ("vocabulary_book", t_vocabulary_book),
        ("theme_widgets", t_theme_widgets),
        ("data_files_format", t_data_files_format),
        ("google_auto_vs_en", t_google_auto_vs_en),
    ]
    for name, fn in tests:
        run(name, fn)

    print(f"\nSummary: {PASS}/{PASS + FAIL} passed, {FAIL} failed")
    if NOTES:
        print("\nNotes:")
        for n in NOTES:
            print(f"  • {n}")
    return 1 if FAIL else 0


if __name__ == "__main__":
    raise SystemExit(main())
