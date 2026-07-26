from __future__ import annotations

import threading
from collections.abc import Callable
from typing import Any

from PIL import Image, ImageDraw

from src.paths import icon_ico_path, icon_png_path


def make_tray_image(size: int = 64) -> Image.Image:
    """Brand icon for the notification area (file asset, else drawn fallback)."""
    for loader in (_load_png, _load_ico):
        im = loader(size)
        if im is not None:
            return im
    return _draw_fallback(size)


def _load_png(size: int) -> Image.Image | None:
    path = icon_png_path()
    if path is None:
        return None
    try:
        im = Image.open(path).convert("RGBA")
        return im.resize((size, size), Image.Resampling.LANCZOS)
    except OSError:
        return None


def _load_ico(size: int) -> Image.Image | None:
    path = icon_ico_path()
    if path is None:
        return None
    try:
        im = Image.open(path)
        # Prefer largest frame then scale
        best = im
        try:
            i = 0
            while True:
                im.seek(i)
                if im.size[0] >= size:
                    best = im.copy()
                i += 1
        except EOFError:
            pass
        return best.convert("RGBA").resize((size, size), Image.Resampling.LANCZOS)
    except OSError:
        return None


def _draw_fallback(size: int) -> Image.Image:
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    margin = size // 10
    d.rounded_rectangle(
        [margin, margin, size - margin, size - margin],
        radius=size // 5,
        fill=(42, 58, 92, 255),
        outline=(138, 180, 255, 255),
        width=max(2, size // 32),
    )
    cx, cy = size // 2, size // 2
    bar_w = size // 2
    bar_h = max(3, size // 12)
    stem_w = max(3, size // 10)
    d.rectangle(
        [cx - bar_w // 2, cy - size // 5, cx + bar_w // 2, cy - size // 5 + bar_h],
        fill=(184, 240, 200, 255),
    )
    d.rectangle(
        [cx - stem_w // 2, cy - size // 5, cx + stem_w // 2, cy + size // 5],
        fill=(184, 240, 200, 255),
    )
    return img


class TrayController:
    """pystray icon running on a daemon thread."""

    def __init__(
        self,
        *,
        on_show: Callable[[], None],
        on_translate: Callable[[], None],
        on_region: Callable[[], None],
        on_auto: Callable[[], None] | None = None,
        on_vocab: Callable[[], None],
        on_quit: Callable[[], None],
        tooltip: str = "Game Hover Translate",
    ) -> None:
        self.on_show = on_show
        self.on_translate = on_translate
        self.on_region = on_region
        self.on_auto = on_auto
        self.on_vocab = on_vocab
        self.on_quit = on_quit
        self.tooltip = tooltip
        self._icon: Any = None
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return

        def runner() -> None:
            import pystray
            from pystray import MenuItem as Item

            items = [
                Item("Показать настройки", lambda: self.on_show(), default=True),
                Item("Выделить и перевести", lambda: self.on_region()),
                Item("Под курсором", lambda: self.on_translate()),
            ]
            if self.on_auto is not None:
                items.append(Item("Авто-перевод ON/OFF", lambda: self.on_auto()))
            items.extend(
                [
                    Item("История слов", lambda: self.on_vocab()),
                    pystray.Menu.SEPARATOR,
                    Item("Выход", lambda: self.on_quit()),
                ]
            )
            menu = pystray.Menu(*items)
            self._icon = pystray.Icon(
                "GameHoverTranslate",
                make_tray_image(),
                self.tooltip,
                menu,
            )
            self._icon.run()

        self._thread = threading.Thread(target=runner, name="tray", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        icon = self._icon
        if icon is not None:
            try:
                icon.stop()
            except Exception:  # noqa: BLE001
                pass
        self._icon = None

    def notify(self, title: str, message: str) -> None:
        icon = self._icon
        if icon is None:
            return
        try:
            icon.notify(message, title)
        except Exception:  # noqa: BLE001
            pass
