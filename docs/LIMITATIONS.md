# Ограничения и известные нюансы

## Exclusive Fullscreen

| | Windowed / Borderless | Exclusive Fullscreen |
|--|----------------------|----------------------|
| Захват mss/PrintWindow | обычно OK | часто чёрный/пусто |
| Topmost оверлей | обычно OK | игра занимает display |
| Хоткеи | OK (poll помогает) | зависит от raw input / anti-cheat |

**Рекомендация пользователю:** Borderless Windowed.  
Настоящий оверлей в exclusive без инжекта (DLL/ReShade) недоступен — это не баг приложения.

## Права администратора

Если игра elevated, а переводчик нет — хуки/иногда ввод и захват режутся.  
Запускать оба «от имени администратора» или оба без elevation.

## OCR

- Нужны **языковые пакеты OCR** Windows (Параметры → Язык)
- Игровые шрифты / low contrast / motion blur → мусор или пусто
- Preprocess помогает, но не магия
- `auto` language перебирает packs → медленнее

## Перевод

- Google через deep-translator: нужен интернет, возможны rate limit / блокировки
- Offline dict покрывает не все фразы
- Latency: сеть + OCR — главные узкие места auto-режима

## Авто-оверлей

- OCR-шум: строки «прыгают» → sticky + text similarity смягчают, но не идеально
- HUD/числа/иконки могут распознаваться как текст — фильтры min_chars / target-lang skip
- Слишком частый interval + max_lines → нагрузка CPU/сеть

## Snip presence-watch

- Перед OCR временно прячет попап (чтобы не читать свой перевод)
- Ложные «source gone» при анимации UI / fade

## UI / tkinter

- Host window должен оставаться mapped (tray 1×1) — иначе Toplevel не рисуется
- DPI: `SetProcessDpiAwareness` при старте
- Multi-monitor: virtual desktop coords через mss

## Античит

- Внешний OCR/скрин обычно менее токсичен, чем inject
- Всё равно: ToS конкретной игры — ответственность пользователя

## Не реализовано (идеи)

- Локальная MT-модель (быстрее/офлайн)
- Перевод только ROI «диалоговое окно»
- Batch API DeepL/Google Cloud
- ~~Настройка hotkey из UI~~ (есть: «Сменить» в окне настроек)
- Linux/macOS (завязка на WinOCR/Win32)
