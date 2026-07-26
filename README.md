# Game Hover Translate

Windows-утилита для перевода текста **с экрана** (игры, лаунчеры, UI) через OCR — без копирования в буфер и без встраивания в процесс игры.

Работает в фоне (системный трей), показывает перевод поверх экрана.

## Быстрый старт

```bat
run.bat
```

Сборка exe: `build_exe.bat` → папка `dist/GameHoverTranslate/`.

После сборки внутри релиза:

```
dist/GameHoverTranslate/
  GameHoverTranslate.exe
  README.txt
  Создать ярлык на рабочий стол.bat
  config.json
  assets/          # иконка (multi-size .ico)
  data/            # словари, vocabulary, mt_cache.json (кэш переводов)
  logs/            # логи при работе
  _internal/       # runtime PyInstaller
```

Производительность: один OCR-проход, параллельный MT строк, disk-кэш фраз в `data/mt_cache.json`, hash-skip для presence-watch и auto.

Иконку пересобрать: `scripts\generate_icon.py` (или с AI-мастером: `scripts\generate_icon.py assets\icon_master_src.jpg`).

Требования: **Windows**, Python 3.x (для запуска из исходников), языковые пакеты OCR Windows для нужных языков.

## Хоткеи по умолчанию

| Комбинация | Действие |
|------------|----------|
| `Ctrl+Shift+T` | Выделить область → OCR → перевод |
| `Ctrl+Shift+Q` | Перевод области вокруг курсора |
| `Ctrl+Shift+A` | Авто-перевод ON/OFF (live-подписи) |

Хоткеи можно сменить в окне настроек.

## Важно для игр

- Режим окна: **Borderless** или **Windowed**, не Exclusive Fullscreen.
- Если игра запущена от администратора — запускайте и переводчик от администратора.
- Для online-перевода нужен интернет (кроме попаданий в офлайн-словарь).

## Документация

| Файл | Содержание |
|------|------------|
| [docs/CONTEXT.md](docs/CONTEXT.md) | Краткий обзор проекта |
| [docs/FUNCTIONALITY.md](docs/FUNCTIONALITY.md) | Функции с точки зрения пользователя |
| [docs/CODE.md](docs/CODE.md) | Структура кода и потоки данных |
| [docs/CONFIG.md](docs/CONFIG.md) | `config.json`, хоткеи, пути к данным |
| [docs/LIMITATIONS.md](docs/LIMITATIONS.md) | Fullscreen, OCR, сеть, ограничения |

## Стек

- Python, **tkinter**
- **Windows OCR** (`winocr`)
- Захват: **mss**, `PrintWindow`
- Перевод: Google → MyMemory fallback через `deep-translator` + локальный словарь
- Глобальные хоткеи: Win32 `RegisterHotKey` + poll
- Трей: `pystray`

## Лицензия / использование

Внешний OCR и оверлей — ответственность пользователя в контексте ToS конкретной игры.
