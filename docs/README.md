# Документация Game Hover Translate

| Файл | Содержание |
|------|------------|
| [CONTEXT.md](CONTEXT.md) | Краткий обзор: сценарии, архитектура, ключевые файлы |
| [FUNCTIONALITY.md](FUNCTIONALITY.md) | Полное описание функций для пользователя |
| [CODE.md](CODE.md) | Модули, потоки, data-flow |
| [CONFIG.md](CONFIG.md) | `config.json`, хоткеи, пути к данным |
| [LIMITATIONS.md](LIMITATIONS.md) | Fullscreen, OCR, сеть, античиты |

## Запуск

- Разработка: `run.bat` (venv + `main.py`)
- Сборка exe: `build_exe.bat` → `dist/GameHoverTranslate/`
- Логи: `app.log`, `crash.log` в корне приложения

## Стек

- Python 3.x, **tkinter** UI
- **Windows OCR** (`winocr` / WinRT)
- Захват: **mss**, `PrintWindow` (foreground)
- Перевод: Google через `deep-translator` + офлайн-словарь
- Хоткеи: Win32 `RegisterHotKey` + poll `GetAsyncKeyState`
- Трей: `pystray`
