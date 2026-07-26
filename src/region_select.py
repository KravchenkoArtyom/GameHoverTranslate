from __future__ import annotations

import tkinter as tk
from collections.abc import Callable
from dataclasses import dataclass

from PIL import Image, ImageEnhance, ImageTk

from src.capture import capture_virtual_screen


@dataclass
class RegionSelection:
    """Result of a mouse region drag on a frozen screenshot."""

    image: Image.Image
    left: int
    top: int
    width: int
    height: int
    # Good place to show the translation popup (screen coords)
    popup_x: int
    popup_y: int


class RegionSelector:
    """
    Fullscreen snipping overlay:
    1) freezes the desktop into a screenshot,
    2) lets the user drag a rectangle,
    3) returns the cropped image (no re-grab → no self-capture).
    """

    MIN_SIZE = 8

    def __init__(
        self,
        root: tk.Tk,
        on_selected: Callable[[RegionSelection], None],
        on_cancel: Callable[[], None] | None = None,
    ) -> None:
        self.root = root
        self.on_selected = on_selected
        self.on_cancel = on_cancel
        self._win: tk.Toplevel | None = None
        self._canvas: tk.Canvas | None = None
        self._photo: ImageTk.PhotoImage | None = None
        self._base_rgb: Image.Image | None = None
        self._screen_left = 0
        self._screen_top = 0
        self._start: tuple[int, int] | None = None
        self._rect_id: int | None = None
        self._fill_id: int | None = None
        self._hint_id: int | None = None
        self._size_id: int | None = None
        self._active = False

    @property
    def active(self) -> bool:
        return self._active

    def start(self) -> None:
        if self._active:
            return
        self._teardown()

        shot = capture_virtual_screen()
        self._screen_left = shot.left
        self._screen_top = shot.top
        self._base_rgb = shot.image.convert("RGB")

        # Dimmed backdrop for focus on the selection rect
        dimmed = ImageEnhance.Brightness(self._base_rgb).enhance(0.42)

        win = tk.Toplevel(self.root)
        win.overrideredirect(True)
        win.attributes("-topmost", True)
        win.configure(bg="#000000", cursor="crosshair")
        win.geometry(f"{shot.width}x{shot.height}+{shot.left}+{shot.top}")
        try:
            win.focus_force()
            win.grab_set()
        except tk.TclError:
            pass

        canvas = tk.Canvas(
            win,
            width=shot.width,
            height=shot.height,
            highlightthickness=0,
            cursor="crosshair",
            bg="#000000",
        )
        canvas.pack(fill="both", expand=True)

        self._photo = ImageTk.PhotoImage(dimmed)
        canvas.create_image(0, 0, anchor="nw", image=self._photo, tags="bg")

        self._hint_id = canvas.create_text(
            shot.width // 2,
            40,
            text="Выдели текст ЛКМ  ·  Esc — отмена",
            fill="#e8ecf4",
            font=("Segoe UI", 14, "bold"),
        )

        canvas.bind("<ButtonPress-1>", self._on_press)
        canvas.bind("<B1-Motion>", self._on_drag)
        canvas.bind("<ButtonRelease-1>", self._on_release)
        win.bind("<Escape>", lambda _e: self.cancel())
        win.bind("<ButtonPress-3>", lambda _e: self.cancel())

        self._win = win
        self._canvas = canvas
        self._active = True
        self._start = None
        self._rect_id = None
        self._fill_id = None
        self._size_id = None

    def cancel(self) -> None:
        was_active = self._active
        self._teardown()
        if was_active and self.on_cancel:
            self.on_cancel()

    def close(self) -> None:
        """Destroy overlay without firing on_cancel (used on app exit)."""
        self._teardown()

    def _teardown(self) -> None:
        self._active = False
        self._start = None
        self._base_rgb = None
        if self._win is not None:
            try:
                self._win.grab_release()
            except tk.TclError:
                pass
            try:
                self._win.destroy()
            except tk.TclError:
                pass
        self._win = None
        self._canvas = None
        self._photo = None
        self._rect_id = None
        self._fill_id = None
        self._hint_id = None
        self._size_id = None

    def _on_press(self, event: tk.Event) -> None:
        self._start = (event.x, event.y)
        assert self._canvas is not None
        if self._fill_id is not None:
            self._canvas.delete(self._fill_id)
        if self._rect_id is not None:
            self._canvas.delete(self._rect_id)
        if self._size_id is not None:
            self._canvas.delete(self._size_id)
        # Semi-transparent highlight via stipple rectangle
        self._fill_id = self._canvas.create_rectangle(
            event.x,
            event.y,
            event.x,
            event.y,
            outline="",
            fill="#5b9dff",
            stipple="gray50",
        )
        self._rect_id = self._canvas.create_rectangle(
            event.x,
            event.y,
            event.x,
            event.y,
            outline="#7ab0ff",
            width=2,
        )
        if self._hint_id is not None:
            self._canvas.delete(self._hint_id)
            self._hint_id = None

    def _on_drag(self, event: tk.Event) -> None:
        if self._start is None or self._canvas is None:
            return
        x0, y0 = self._start
        x1, y1 = event.x, event.y
        if self._fill_id is not None:
            self._canvas.coords(self._fill_id, x0, y0, x1, y1)
        if self._rect_id is not None:
            self._canvas.coords(self._rect_id, x0, y0, x1, y1)

        w = abs(x1 - x0)
        h = abs(y1 - y0)
        label = f"{w} × {h}"
        lx = min(x0, x1)
        ly = max(y0, y1) + 14
        if self._size_id is None:
            self._size_id = self._canvas.create_text(
                lx,
                ly,
                anchor="nw",
                text=label,
                fill="#b8d0ff",
                font=("Segoe UI", 11, "bold"),
            )
        else:
            self._canvas.coords(self._size_id, lx, ly)
            self._canvas.itemconfigure(self._size_id, text=label)

    def _on_release(self, event: tk.Event) -> None:
        if self._start is None or self._base_rgb is None:
            self.cancel()
            return
        x0, y0 = self._start
        x1, y1 = event.x, event.y
        left = min(x0, x1)
        top = min(y0, y1)
        right = max(x0, x1)
        bottom = max(y0, y1)
        width = right - left
        height = bottom - top

        if width < self.MIN_SIZE or height < self.MIN_SIZE:
            self.cancel()
            return

        iw, ih = self._base_rgb.size
        left = max(0, min(left, iw - 1))
        top = max(0, min(top, ih - 1))
        right = max(left + 1, min(right, iw))
        bottom = max(top + 1, min(bottom, ih))
        width = right - left
        height = bottom - top

        crop = self._base_rgb.crop((left, top, right, bottom)).copy()
        screen_left = self._screen_left + left
        screen_top = self._screen_top + top
        popup_x = screen_left + width // 2
        popup_y = screen_top + height

        result = RegionSelection(
            image=crop,
            left=screen_left,
            top=screen_top,
            width=width,
            height=height,
            popup_x=popup_x,
            popup_y=popup_y,
        )

        callback = self.on_selected
        self._teardown()
        callback(result)
