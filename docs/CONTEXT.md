# CONTEXT — для следующих диалогов

Краткий снимок проекта. При новом чате достаточно прочитать этот файл + при необходимости `CODE.md`.

## Что это

**Game Hover Translate** — Windows-утилита для перевода текста **из игр и приложений** через OCR экрана. Работает в фоне (трей), без встраивания в процесс игры.

Язык UI: русский. Код: Python, пакет `src/`.

## Главные сценарии

1. **Ctrl+Shift+T** — snip-выделение области → OCR → перевод **чуть выше** исходника (таблетки как в авто). Закрытие: повтор hotkey / клик. Если исходник исчез — скрыть; если остался — TTL ~10 с.
2. **Ctrl+Shift+Q** — перевод области вокруг курсора (не системный Ctrl+Shift+S).
3. **Ctrl+Shift+A** — live авто-перевод: периодический OCR, подписи над строками, sticky-треки, frame-skip.
4. Окно настроек / история / трей.

**Не использовать:** `ctrl+shift+s` (системный скриншот Windows).  
**Не регистрировать глобально bare Esc** — ломает меню в играх.

## Архитектура одной строкой

```
hotkey → capture → preprocess → Windows OCR → Translator (offline/Google) → overlay pills
```

Host window в «tray mode»: 1×1 transparent off-screen, чтобы `Toplevel` оверлеи жили без видимого окна настроек.

## Важные файлы

| Путь | Роль |
|------|------|
| `main.py` | Entry, crash.log |
| `src/app.py` | Оркестратор `GameHoverApp` |
| `src/hotkeys.py` | Глобальные хоткеи (RegisterHotKey + poll) |
| `src/capture.py` | mss / PrintWindow / preprocess OCR |
| `src/ocr_engine.py` | winocr, lines+boxes |
| `src/translator.py` | Google + offline dict |
| `src/overlay.py` | Попап выделения (canvas pills) |
| `src/auto_overlay.py` | Live авто-оверлей + sticky |
| `src/region_select.py` | Полноэкранный snip |
| `src/config.py` + `config.json` | Настройки |
| `data/` | словари, vocabulary |

## Визуал перевода

- Chromakey `#ff00ff`, таблетка `#12121a`, текст `#b8f0c8`
- Позиция: **чуть выше** исходной строки (`_LABEL_GAP_ABOVE`), не поверх
- Авто: sticky только при **похожем source-тексте**; без перевода — **ничего не показывать** (не тащить старый перевод на новое место)

## Ограничения

- **Exclusive Fullscreen**: оверлей и захват часто не работают → Borderless/Windowed
- Игра от админа → приложение тоже от админа
- OCR зависит от языковых пакетов Windows
- Online-перевод нужен интернет (кроме hit офлайн-словаря)

## Недавние договорённости (UX)

- Только перевод на экране (без «шумных» карточек словаря в попапе)
- После snip не всплывает окно настроек (hotkey-путь)
- Авто не должен мигать: hide без clear; frame hash skip; match по тексту
- Старый перевод не переносится на новый текст по близости координат

## Как править дальше

1. Хоткеи / перехват клавиш → `hotkeys.py`, регистрация в `app._start_hotkeys`
2. Вид подписей → `overlay.py` + `auto_overlay.OverlayCanvas._redraw`
3. Стабильность авто → sticky / miss / frame hash в `auto_overlay.AutoTranslateService`
4. Качество OCR → `capture.preprocess_for_ocr`, `ocr_upscale`, `auto_ocr_max_width`
5. Скорость перевода → кэш translator, offline dict, parallel pool в auto
