# Объяснение кода

## Дерево

```
GameHoverTranslate/
  main.py                 # entry + crash handler
  config.json             # runtime settings
  run.bat / build_exe.bat
  data/                   # словари, vocabulary
  src/
    app.py                # GameHoverApp — мозг
    config.py             # AppConfig load/save/migrate
    paths.py              # app_root / resource_root (dev vs frozen)
    logutil.py            # app.log
    hotkeys.py            # GlobalHotkeyService
    capture.py            # screen grab + preprocess
    ocr_engine.py         # Windows OCR
    translator.py         # MT + offline
    offline_dict.py
    languages.py          # codes, OCR tags, stopwords
    lang_detect.py        # heuristic language detect
    region_select.py      # snip UI
    overlay.py            # selection / cursor popup pills
    auto_overlay.py       # live overlay
    tray_icon.py
    vocabulary.py
```

## Потоки и потокобезопасность

| Поток | Задачи |
|-------|--------|
| Main / tk mainloop | UI, оверлеи, status |
| GlobalHotkeyService | RegisterHotKey message pump + GetAsyncKeyState poll |
| OCR executor (`OcrEngine._executor`) | winocr async bridge |
| Worker threads | snip/cursor translate (`app._worker`) |
| auto-translate thread | `AutoTranslateService._loop` |
| presence-watch | периодический OCR региона snip-попапа |
| tray | pystray |

**Правило:** из фоновых потоков в tk только через `GameHoverApp._ui(fn)` → `root.after(0, ...)`.  
Языки/опции в auto брать из `config.*`, не из `StringVar` напрямую.

## `app.py` — `GameHoverApp`

Оркестратор:

- UI настроек, hotkeys, tray, OCR, translator, popup, region_selector, auto_service
- `_popup_gen` — отмена устаревших worker/UI после hide / нового snip
- `_hotkey_translate` — toggle close popup / cancel region / start region select
- `_hotkey_region` — under-cursor translate
- `_hotkey_auto` — toggle auto
- **Не** регистрирует bare Escape
- Tray host enter/leave для snip без flash настроек (`keep_window` только с кнопки UI)

### `_worker`

1. Image: selection crop **или** `capture_around_cursor`
2. `preprocess_for_ocr` + upscale
3. `recognize_lines` + `recognize` (full text)
4. `Translator.translate`
5. Собрать `PopupLabel` по строкам (multi-line) или одна таблетка
6. `popup.show_over_region(..., labels=..., watch_source=..., ocr_engine=...)`
7. Если перевода нет — `popup.hide()`, не оставлять старое

## `hotkeys.py`

- `parse_hotkey("ctrl+shift+t")` → MOD_* + VK
- `RegisterHotKey(None, id, mods|MOD_NOREPEAT, vk)` + `PeekMessage` WM_HOTKEY
- Параллельный poll: edge-detect Ctrl+Shift+T через `GetAsyncKeyState`
- Debounce ~350–400 ms
- **Refuse** bare Escape (mods=0, VK_ESCAPE)
- `get_cursor_pos()` — без pynput

Почему не pynput: в играх GlobalHotKeys часто молчит.

## `capture.py`

| Функция | Назначение |
|---------|------------|
| `capture_region` | mss virtual-desktop rect |
| `capture_primary_monitor` | монитор 1 |
| `capture_virtual_screen` | все мониторы (snip backdrop) |
| `capture_foreground_window` | PrintWindow + GetDIBits; reject almost-black |
| `capture_for_auto` | FG window else primary |
| `capture_around_cursor` | box around point |
| `preprocess_for_ocr` | L, invert dark UI, stretch, upscale |

`CaptureResult`: image, left/top/width/height, source tag.

## `ocr_engine.py`

- `OcrEngine.recognize` → `OcrResult` (text, words, primary, used_lang)
- `recognize_lines` → `list[OcrLineBox]` (text + bbox в координатах **изображения**)
- winocr `recognize_pil` + bounding_rect слов → union в line box
- `auto`: перебор installed packs, score текста
- `pick_focus_word` — content word для vocabulary

## `translator.py`

- `translate(text, focus_word, mode, source, target)`
- Offline lookup → Google `GoogleTranslator`
- In-memory cache
- Optional EN dictionary enrich (для mode ≠ phrase)

## `overlay.py` — snip/cursor UI

- Transparent Toplevel + Canvas chromakey `#ff00ff`
- `PopupLabel` + `_redraw`: таблетка **выше** source (`_LABEL_GAP_ABOVE`)
- Presence watch: withdraw → capture region → OCR → `source_still_present` → hide if gone; TTL
- Click closes; не WS_EX_TRANSPARENT (чтобы клик ловился)

## `auto_overlay.py`

### `OverlayCanvas`

Fullscreen-ish click-through canvas на область захвата + pad top.  
`hide_for_capture`: withdraw **без** clear.  
`set_labels`: host_top = top - `_HOST_PAD_TOP`, draw above lines.

### `AutoTranslateService`

Каждый tick:

1. Prefer `capture_foreground_window` (без hide оверлея)
2. Else hide → primary mss → show_after_capture
3. aHash frame-skip → keep existing tracks
4. OCR lines → candidates
5. Sticky match **только** `_text_similar(source, cand)` + разумная дистанция
6. Unmatched tracks → misses → drop
7. New lines → parallel `ThreadPoolExecutor` translate + cache
8. Paint only tracks with non-empty translation and misses==0
9. Empty candidates → clear tracks immediately (не держать старые pills на пустом UI)

## `region_select.py`

1. `capture_virtual_screen` dimmed
2. Fullscreen Toplevel grab
3. Drag rect → crop from frozen bitmap (без повторного grab)
4. `RegionSelection(image, left, top, width, height, popup_x, popup_y)`

## `config.py`

Dataclass `AppConfig`, JSON load/save. Миграции:

- `region_hotkey` ctrl+shift+s → ctrl+shift+q
- bare escape close_hotkey → `""`

## `paths.py`

- Dev: directory of project
- Frozen (PyInstaller): exe dir / `_MEIPASS` for resources

## Типичный data-flow: Ctrl+Shift+T

```
GlobalHotkeyService → _hotkey_translate
  → popup.hide, _popup_gen++
  → trigger_region_select(keep_window=False)
  → _prepare_for_region (withdraw root)
  → RegionSelector.start
  → user release
  → _on_region_selected
  → _restore_after_region → _enter_tray_host
  → show_loading_over_region
  → thread _worker(image, region, gen)
  → OCR + translate + PopupLabel[]
  → show_over_region + presence watch
```

## Типичный data-flow: Auto

```
toggle_auto_translate → AutoTranslateService.start
  → loop _tick
  → capture / OCR / sticky / translate pool
  → OverlayCanvas.set_labels (UI thread)
```

## Зависимости (`requirements.txt`)

mss, Pillow, pynput (legacy mouse — cursor через WinAPI), deep-translator, requests, numpy, pystray, winocr (+ winrt packages в сборке).

## Тесты

`tests/audit_test.py` — при наличии; основные проверки сейчас ручные / smoke import.
