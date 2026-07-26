"""Comprehensive audit tests for Game Hover Translate."""

from __future__ import annotations

import json
import sys
import tempfile
import threading
import time
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

results: list[tuple[str, bool, str | None]] = []


def check(name: str, fn) -> None:
    try:
        fn()
        results.append((name, True, None))
        print(f"PASS  {name}")
    except Exception as e:  # noqa: BLE001
        results.append((name, False, f"{type(e).__name__}: {e}"))
        print(f"FAIL  {name}: {type(e).__name__}: {e}")
        traceback.print_exc()
        print("---")


def t_imports() -> None:
    from src.languages import LANGUAGES, ui_choices  # noqa: F401

    assert len(LANGUAGES) >= 20
    assert len(ui_choices(include_auto=True)) == len(LANGUAGES) + 1


def t_config() -> None:
    from src.config import AppConfig

    cfg = AppConfig.load()
    assert cfg.source_lang
    assert cfg.target_lang
    assert cfg.auto_games_only is True
    p = Path(tempfile.gettempdir()) / "ght_cfg_test.json"
    p.write_text(
        json.dumps({"source_lang": "EN", "target_lang": "PL", "hotkey": "ctrl+shift+t"}),
        encoding="utf-8",
    )
    c2 = AppConfig.load(p)
    assert c2.source_lang == "en", c2.source_lang
    assert c2.target_lang == "pl", c2.target_lang
    # Missing key → dataclass default
    assert c2.auto_games_only is True
    c2.source_lang = "de"
    c2.save(p)
    c3 = AppConfig.load(p)
    assert c3.source_lang == "de"
    p.unlink(missing_ok=True)


def t_game_filter() -> None:
    from src.game_filter import (
        ForegroundInfo,
        class_is_game_engine,
        class_is_shell,
        is_game_like,
        path_is_game_install,
        process_is_blocked,
    )

    assert process_is_blocked("explorer.exe")
    assert process_is_blocked("chrome.exe")
    assert process_is_blocked("code.exe")
    assert process_is_blocked("GameHoverTranslate.exe".lower())
    assert not process_is_blocked("my_cool_game.exe")
    assert not process_is_blocked("chrome.exe", games_only=False)

    assert class_is_shell("Progman")
    assert class_is_shell("WorkerW")
    assert class_is_shell("Shell_TrayWnd")
    assert not class_is_shell("UnityWndClass")
    assert class_is_game_engine("UnityWndClass")
    assert class_is_game_engine("UnrealWindow")

    assert path_is_game_install(r"C:\Program Files (x86)\Steam\steamapps\common\Game\game.exe")
    assert path_is_game_install(r"D:\Epic Games\Fortnite\FortniteGame.exe")
    assert not path_is_game_install(r"C:\Program Files\Google\Chrome\Application\chrome.exe")

    desktop = ForegroundInfo(
        hwnd=1,
        pid=1,
        process_name="explorer.exe",
        process_path=r"c:\windows\explorer.exe",
        class_name="progman",
        title="Program Manager",
        left=0,
        top=0,
        width=1920,
        height=1080,
    )
    assert not is_game_like(desktop, games_only=True)

    browser = ForegroundInfo(
        hwnd=2,
        pid=2,
        process_name="chrome.exe",
        process_path=r"c:\program files\google\chrome\application\chrome.exe",
        class_name="chrome_widgetwin_1",
        title="Google",
        left=0,
        top=0,
        width=1920,
        height=1080,
    )
    assert not is_game_like(browser, games_only=True)

    steam_game = ForegroundInfo(
        hwnd=3,
        pid=3,
        process_name="game.exe",
        process_path=r"c:\steam\steamapps\common\foo\game.exe",
        class_name="unitywndclass",
        title="Foo",
        left=100,
        top=50,
        width=1280,
        height=720,
    )
    assert is_game_like(steam_game, games_only=True)

    tiny_unknown = ForegroundInfo(
        hwnd=4,
        pid=4,
        process_name="weirdtool.exe",
        process_path=r"c:\tools\weirdtool.exe",
        class_name="someclass",
        title="x",
        left=10,
        top=10,
        width=300,
        height=200,
    )
    assert not is_game_like(tiny_unknown, games_only=True)


def t_capture() -> None:
    from PIL import Image, ImageDraw
    from pynput.mouse import Controller

    from src.capture import capture_around_cursor, preprocess_for_ocr

    pos = Controller().position
    x, y = pos if pos is not None else (100, 100)
    cap = capture_around_cursor(int(x), int(y), 200, 80)

    assert cap.image.size[0] > 0 and cap.image.size[1] > 0
    dark = Image.new("RGB", (100, 40), (10, 10, 10))
    d = ImageDraw.Draw(dark)
    d.text((5, 10), "Test", fill=(255, 255, 255))
    out = preprocess_for_ocr(dark, 2.0)
    assert out.mode == "RGB"
    assert out.size[0] >= 100


def t_words() -> None:
    from src.ocr_engine import extract_words, pick_focus_word

    en = extract_words("Press the latch carefully", "en")
    assert "Press" in en or "latch" in en
    focus = pick_focus_word(en, "", "en")
    assert focus.lower() not in {"the", "a", "an"} or len(en) == 1
    pl = extract_words("Naciśnij dźwignię aby otworzyć drzwi", "pl")
    assert len(pl) > 0
    ru = extract_words("Нажми на рычаг", "ru")
    assert any("рычаг" in w or "Нажми" in w for w in ru)
    ja = extract_words("ドアを開けて", "ja")
    assert len(ja) >= 1


def t_ocr() -> None:
    from PIL import Image, ImageDraw

    from src.capture import preprocess_for_ocr
    from src.ocr_engine import OcrEngine

    eng = OcrEngine("en")
    assert eng.ready, eng.load_error
    img = Image.new("RGB", (500, 80), (20, 20, 20))
    d = ImageDraw.Draw(img)
    d.text((20, 28), "Open the door carefully", fill=(240, 240, 240))
    img = preprocess_for_ocr(img, 2.5)
    res = eng.recognize(img, "en")
    print("   OCR text:", repr(res.text))
    assert res.text, "empty OCR"
    low = res.text.lower()
    assert any(x in low for x in ["open", "door", "care", "the"]), res.text
    langs = eng.available_ocr_languages()
    print("   OCR packs:", langs)


def t_translate() -> None:
    from src.translator import Translator

    r = Translator("en", "ru").translate("")
    assert r.error
    r = Translator("en", "en").translate("hello")
    assert r.error or r.translation == "hello"
    r = Translator("en", "ru").translate(
        "Open the latch", focus_word="latch", use_dictionary=True
    )
    assert r.translation, r
    print("   EN->RU:", r.translation, r.word_translation, r.phonetic)
    assert r.word_translation or r.translation
    r = Translator("pl", "en").translate("Otwórz drzwi", use_dictionary=False)
    assert r.translation
    print("   PL->EN:", r.translation)
    tr = Translator("en", "ru")
    tr.translate("cache test unique xyz")
    t0 = time.time()
    tr.translate("cache test unique xyz")
    dt = time.time() - t0
    assert dt < 0.5, f"cache slow {dt}"


def t_lang() -> None:
    from src.languages import (
        display_name,
        get_language,
        google_code,
        normalize_code,
        ocr_tag_for,
    )

    assert normalize_code("EN") == "en"
    assert normalize_code("zh-CN") == "zh-CN"
    assert ocr_tag_for("pl") == "pl"
    assert ocr_tag_for("zh-CN") == "zh-Hans"
    assert google_code("auto") == "auto"
    assert get_language("pl").name_en == "Polish"
    assert "Polish" in display_name("pl", russian=False)


def t_hotkey() -> None:
    from src.app import GameHoverApp
    from src.hotkeys import (
        format_hotkey_display,
        is_forbidden_global_hotkey,
        normalize_hotkey,
        parse_hotkey,
    )

    # Config form (what RegisterHotKey uses)
    assert GameHoverApp._normalize_hotkey("ctrl+shift+t") == "ctrl+shift+t"
    assert GameHoverApp._normalize_hotkey("CTRL + ALT + Q") == "ctrl+alt+q"
    # Legacy pynput form still accepted
    assert normalize_hotkey("<ctrl>+<shift>+t") == "ctrl+shift+t"
    assert format_hotkey_display("ctrl+shift+t") == "Ctrl + Shift + T"
    mods, vk = parse_hotkey("ctrl+shift+t")
    assert mods != 0 and vk == ord("T")
    assert is_forbidden_global_hotkey("escape")
    assert is_forbidden_global_hotkey("ctrl+shift+s")
    assert is_forbidden_global_hotkey("alt+f1") is None


def t_overlay() -> None:
    import tkinter as tk

    from src.overlay import OverlayPopup

    root = tk.Tk()
    root.withdraw()
    pop = OverlayPopup(root, font_size=11, max_width=400)
    pop.show_loading(100, 100)
    assert pop._win is not None
    pop.show_result(
        100,
        100,
        source="Hello",
        translation="Привет",
        focus_word="Hello",
        word_translation="Привет",
        pair_label="EN → RU",
    )
    assert pop._win is not None
    pop.hide()
    assert pop._win is None
    root.destroy()


def t_app_construct() -> None:
    from src.app import GameHoverApp, enable_dpi_awareness
    from src.config import AppConfig

    enable_dpi_awareness()
    cfg = AppConfig.load()
    # Remember original so we restore after test
    orig_src, orig_tgt = cfg.source_lang, cfg.target_lang
    app = GameHoverApp(cfg)
    app.source_var.set(app._label_by_source["pl"])
    app.target_var.set(app._label_by_target["en"])
    app._on_langs_changed()
    assert app._current_source() == "pl"
    assert app._current_target() == "en"
    app._swap_languages()
    assert app._current_source() == "en"
    assert app._current_target() == "pl"
    # restore
    app.source_var.set(
        app._label_by_source.get(orig_src, app._label_by_source["en"])
    )
    app.target_var.set(
        app._label_by_target.get(orig_tgt, app._label_by_target["ru"])
    )
    app._on_langs_changed()
    app.quit_app()


def t_capture_edges() -> None:
    from src.capture import capture_around_cursor

    cap = capture_around_cursor(-9999, -9999, 300, 100)
    assert cap.width > 0 and cap.height > 0
    cap2 = capture_around_cursor(999999, 999999, 300, 100)
    assert cap2.width > 0


def t_ocr_thread() -> None:
    from PIL import Image, ImageDraw

    from src.capture import preprocess_for_ocr
    from src.ocr_engine import OcrEngine

    eng = OcrEngine("en")
    img = Image.new("RGB", (300, 60), (255, 255, 255))
    ImageDraw.Draw(img).text((10, 20), "Hello World", fill=(0, 0, 0))
    img = preprocess_for_ocr(img, 2.0)
    errs: list[BaseException] = []

    def work() -> None:
        try:
            eng.recognize(img)
        except BaseException as e:  # noqa: BLE001
            errs.append(e)

    threads = [threading.Thread(target=work) for _ in range(3)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=60)
    assert not errs, errs


def t_pipeline_e2e() -> None:
    """Synthetic game UI: capture preprocess + OCR + translate."""
    from PIL import Image, ImageDraw

    from src.capture import preprocess_for_ocr
    from src.ocr_engine import OcrEngine, pick_focus_word
    from src.translator import Translator

    img = Image.new("RGB", (560, 90), (15, 15, 18))
    d = ImageDraw.Draw(img)
    d.text((18, 32), "Inspect the latch carefully", fill=(235, 235, 240))
    img = preprocess_for_ocr(img, 2.5)
    ocr = OcrEngine("en").recognize(img)
    assert ocr.text
    focus = pick_focus_word(ocr.words, ocr.text, "en")
    tr = Translator("en", "ru").translate(ocr.text, focus_word=focus)
    assert tr.translation
    print("   E2E OCR:", ocr.text)
    print("   E2E TR :", tr.translation, "|", tr.focus_word, "->", tr.word_translation)


def t_normalize_zh() -> None:
    from src.languages import normalize_code

    # zh short form maps to simplified entry
    assert normalize_code("zh").lower() in {"zh-cn", "zh"}


def t_safe_close_no_mainloop() -> None:
    """Regression: warmup/close must not raise when mainloop never started."""
    import time

    from src.app import GameHoverApp, enable_dpi_awareness
    from src.config import AppConfig

    enable_dpi_awareness()
    app = GameHoverApp(AppConfig.load())
    time.sleep(0.3)  # let warmup schedule _ui
    # Window close should hide to tray host, not quit
    app.config.close_to_tray = True
    app._on_window_close()
    assert app._closed is False
    assert app._tray_mode is True
    app.quit_app()
    assert app._closed is True
    app.quit_app()


def t_same_language_guard() -> None:
    from src.translator import Translator

    r = Translator("pl", "pl").translate("drzwi")
    assert r.error
    assert "совпадают" in (r.error or "")


def t_empty_ocr_message() -> None:
    from src.translator import Translator

    r = Translator("en", "ru").translate("   ")
    assert r.error
    assert "не распознан" in (r.error or "").lower() or "Текст" in (r.error or "")


def t_capture_region() -> None:
    from src.capture import capture_region, capture_virtual_screen, virtual_screen_bounds

    left, top, w, h = virtual_screen_bounds()
    assert w > 0 and h > 0
    # tiny region in corner of virtual desktop
    cap = capture_region(left + 10, top + 10, 120, 40)
    assert cap.image.size[0] > 0
    full = capture_virtual_screen()
    assert full.width >= cap.width


def t_offline_dict() -> None:
    from src.offline_dict import OfflineDictionary

    d = OfflineDictionary()
    assert d.lookup("door", "en", "ru")
    d.remember("testhashword", "тестслово", "en", "ru")
    assert d.lookup("testhashword", "en", "ru") == "тестслово"


def t_vocabulary() -> None:
    import tempfile
    from pathlib import Path

    from src.vocabulary import VocabularyBook

    p = Path(tempfile.gettempdir()) / "ght_vocab_test.json"
    if p.exists():
        p.unlink()
    book = VocabularyBook(path=p)
    book.add("latch", "защёлка", "en", "ru", context="open the latch")
    book.add("latch", "защёлка", "en", "ru")
    entries = book.list_entries()
    assert len(entries) == 1
    assert entries[0].count == 2
    book.clear()
    assert book.count() == 0
    p.unlink(missing_ok=True)


def t_region_selector_lifecycle() -> None:
    import tkinter as tk

    from src.region_select import RegionSelector

    root = tk.Tk()
    root.withdraw()
    selected = {"v": None}
    cancelled = {"v": False}

    def on_sel(sel) -> None:
        selected["v"] = sel

    def on_cancel() -> None:
        cancelled["v"] = True

    sel = RegionSelector(root, on_selected=on_sel, on_cancel=on_cancel)
    assert sel.active is False
    sel.start()
    assert sel.active is True
    assert sel._base_rgb is not None
    # simulate a valid drag release via internal path
    from PIL import Image

    img = sel._base_rgb
    assert img is not None
    # cancel path
    sel.cancel()
    assert sel.active is False
    assert cancelled["v"] is True

    # restart and close without cancel callback side effects on exit
    cancelled["v"] = False
    sel.start()
    sel.close()
    assert sel.active is False
    assert cancelled["v"] is False
    root.destroy()


def main() -> int:
    tests = [
        ("imports", t_imports),
        ("config_roundtrip", t_config),
        ("game_filter", t_game_filter),
        ("capture_preprocess", t_capture),
        ("word_extraction", t_words),
        ("ocr_english", t_ocr),
        ("translator", t_translate),
        ("languages", t_lang),
        ("hotkey_normalize", t_hotkey),
        ("overlay_ui", t_overlay),
        ("app_construct_swap", t_app_construct),
        ("capture_edges", t_capture_edges),
        ("ocr_threaded", t_ocr_thread),
        ("pipeline_e2e", t_pipeline_e2e),
        ("normalize_zh", t_normalize_zh),
        ("safe_close_no_mainloop", t_safe_close_no_mainloop),
        ("same_language_guard", t_same_language_guard),
        ("empty_ocr_message", t_empty_ocr_message),
        ("capture_region", t_capture_region),
        ("region_selector_lifecycle", t_region_selector_lifecycle),
        ("offline_dict", t_offline_dict),
        ("vocabulary", t_vocabulary),
    ]
    for name, fn in tests:
        check(name, fn)

    print()
    failed = [r for r in results if not r[1]]
    print(f"Summary: {len(results) - len(failed)}/{len(results)} passed")
    for name, _ok, err in failed:
        print(f"  FAIL: {name}: {err}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
