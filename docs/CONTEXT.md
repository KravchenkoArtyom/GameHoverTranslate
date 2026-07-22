# Обзор проекта

Краткий снимок **Game Hover Translate** — что это, как устроено, куда смотреть в коде.

## Что это

Windows-утилита для перевода текста **из игр и приложений** через OCR экрана. Работает в фоне (трей), без встраивания в процесс игры.

- Язык UI: русский  
- Код: Python, пакет `src/`

## Главные сценарии

1. **Ctrl+Shift+T** — выделение области → OCR → перевод чуть выше исходника (таблетки). Закрытие: повтор hotkey / клик. Если исходник исчез — скрыть; если остался — TTL ~10 с.
2. **Ctrl+Shift+Q** — перевод области вокруг курсора.
3. **Ctrl+Shift+A** — live авто-перевод: периодический OCR, подписи над строками, sticky-треки.
4. Окно настроек, история слов, меню трея.

**Не использовать:** `ctrl+shift+s` (системный скриншот Windows).  
**Не регистрировать глобально bare Esc** — ломает меню в играх.

## Архитектура

```
hotkey → capture → preprocess → Windows OCR → Translator (offline/Google) → overlay pills
```

Host window в tray-режиме: 1×1 transparent off-screen, чтобы `Toplevel`-оверлеи жили без видимого окна настроек.

## Важные файлы

| Путь | Роль |
|------|------|
| `main.py` | Точка входа, crash.log |
| `src/app.py` | Оркестратор `GameHoverApp` |
| `src/hotkeys.py` | Глобальные хоткеи (RegisterHotKey + poll) |
| `src/capture.py` | mss / PrintWindow / preprocess OCR |
| `src/ocr_engine.py` | winocr, lines + boxes |
| `src/translator.py` | Google + offline dict |
| `src/overlay.py` | Попап выделения (canvas pills) |
| `src/auto_overlay.py` | Live авто-оверлей + sticky |
| `src/region_select.py` | Полноэкранный snip |
| `src/config.py` + `config.json` | Настройки |
| `data/` | Словари, vocabulary |

## Визуал перевода

- Chromakey `#ff00ff`, таблетка `#12121a`, текст `#b8f0c8`
- Позиция: **чуть выше** исходной строки, не поверх
- Авто: sticky только при похожем source-тексте; без перевода — ничего не показывать

## Ограничения (кратко)

- **Exclusive Fullscreen**: оверлей и захват часто не работают → Borderless/Windowed
- Игра от админа → приложение тоже от админа
- OCR зависит от языковых пакетов Windows
- Online-перевод нужен интернет (кроме hit офлайн-словаря)

Подробнее: [LIMITATIONS.md](LIMITATIONS.md), [FUNCTIONALITY.md](FUNCTIONALITY.md), [CODE.md](CODE.md).
