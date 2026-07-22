# Документация Game Hover Translate

Папка для людей и для следующих диалогов с ИИ: что умеет приложение, как устроен код, хоткеи, конфиг, ограничения.

| Файл | Содержание |
|------|------------|
| [CONTEXT.md](CONTEXT.md) | **Краткий контекст для новых сессий** (читать первым) |
| [FUNCTIONALITY.md](FUNCTIONALITY.md) | Полное описание функций с точки зрения пользователя |
| [CODE.md](CODE.md) | Модули, потоки данных, важные решения |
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
- Хоткеи: Win32 `RegisterHotKey` + poll `GetAsyncKeyState` (не pynput)
- Трей: `pystray`
