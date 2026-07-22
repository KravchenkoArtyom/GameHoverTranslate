# Конфигурация и хоткеи

## Файл

- Путь: `config.json` рядом с приложением (`AppConfig` / `src/config.py`)
- Создаётся/дополняется при первом запуске
- При load неизвестные ключи игнорируются; есть миграции хоткеев

## Хоткеи (по умолчанию)

| Действие | Комбинация | Поле config |
|----------|------------|-------------|
| Выделить область + toggle close | `ctrl+shift+t` | `hotkey` |
| Под курсором | `ctrl+shift+q` | `region_hotkey` |
| Авто-перевод ON/OFF | `ctrl+shift+a` | `auto_hotkey` |
| Глобальное закрытие | *(пусто)* | `close_hotkey` |

### Важно

- **Не** `ctrl+shift+s` — системный screenshot/snip Windows (миграция на `q`)
- **Не** глобальный `escape` — крадёт Esc у игр
- Формат строки: `ctrl+shift+t`, `alt+f1`, регистр не важен
- Реализация: `src/hotkeys.py` (`RegisterHotKey` + poll)
- **UI:** окно настроек → блок «Горячие клавиши» → «Сменить» → нажать комбинацию (Esc — отмена)

## Параметры

| Ключ | Default | Смысл |
|------|---------|--------|
| `source_lang` | `en` | Язык OCR/источника; `auto` = определить |
| `target_lang` | `ru` | Язык перевода |
| `translate_mode` | `both` | `word` / `phrase` / `both` |
| `capture_width` / `capture_height` | 480 / 100 | Box вокруг курсора |
| `ocr_upscale` | 2.0 | Масштаб перед OCR (snip/cursor) |
| `popup_font_size` | 12 | Размер шрифта таблеток |
| `popup_max_width` | 420 | Max wrap перевода |
| `auto_hide_seconds` | 10 | TTL snip-попапа, если source на месте |
| `use_dictionary` | true | Словарные extras в Translator |
| `prefer_offline_dict` | true | Сначала offline glossary |
| `save_vocabulary` | true | Писать историю слов |
| `close_to_tray` | true | Крестик → трей |
| `start_in_tray` | true* | Старт в host-mode без окна (*в репозитории json может отличаться) |
| `auto_interval_seconds` | ~1.0–1.2 | Период auto tick |
| `auto_max_lines` | 20–25 | Max строк на кадр auto |
| `auto_min_chars` | 2 | Мин. длина OCR-строки |
| `auto_ocr_max_width` | 1024–1280 | Downscale кадра для OCR auto |

\* Смотри актуальный `config.json` в корне — он перекрывает dataclass defaults.

## Данные

| Путь | Содержимое |
|------|------------|
| `data/en_ru_core.json` | Базовый EN→RU словарь |
| `data/user_dict.json` | Пользовательские / запомненные глоссы |
| `data/vocabulary.json` | История слов (runtime) |
| `app.log` | Лог работы |
| `crash.log` | Фатальные ошибки старта |

## Логи полезные маркеры

- `Hotkey fired [ctrl+shift+t] via RegisterHotKey|poll`
- `Region select start`
- `OCR: '...' (lang=..., lines=...)`
- `TR: '...'`
- `Source text gone/changed`
- `Auto-translate started/stopped`
- `Авто-перевод: N строк`
