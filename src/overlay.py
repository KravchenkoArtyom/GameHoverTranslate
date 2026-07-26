from __future__ import annotations

import logging
import threading
import time
import tkinter as tk
from collections.abc import Callable
from dataclasses import dataclass
from difflib import SequenceMatcher
from tkinter import font as tkfont

from PIL import Image

from src.placement import (
    CORNER_MARGIN,
    HOST_PAD,
    LABEL_GAP,
    corner_host_origin,
    is_corner_placement,
    normalize_placement,
    relative_pill_offset,
)

log = logging.getLogger("ght")

# Same look as auto-translate overlay labels (aligned with src.theme)
_BG = "#ff00ff"  # chromakey → transparent
_PILL_FILL = "#10141e"
_PILL_OUTLINE = "#3a4560"
_TEXT = "#a8f0cc"
_TEXT_DIM = "#9aa3b5"
_TEXT_ERR = "#ff7b72"

GWL_EXSTYLE = -20
WS_EX_LAYERED = 0x00080000
WS_EX_TRANSPARENT = 0x00000020
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_NOACTIVATE = 0x08000000
HWND_TOPMOST = -1
SWP_NOMOVE = 0x0002
SWP_NOSIZE = 0x0001
SWP_NOACTIVATE = 0x0010
SWP_SHOWWINDOW = 0x0040


@dataclass
class PopupLabel:
    """One translation pill in screen coordinates (source anchor)."""

    text: str
    screen_x: int
    screen_y: int
    width: int
    height: int
    color: str = _TEXT


class OverlayPopup:
    """Always-on-top translation display matching auto-overlay style.

    Transparent chromakey window + dark green-text pills over source text.
    Optional presence-watch: hide when source leaves the region, else TTL.

    Presence checks prefer PrintWindow (no withdraw) so the pill does not blink.
    """

    def __init__(
        self,
        root: tk.Tk,
        font_size: int = 12,
        max_width: int = 420,
        auto_hide_seconds: float = 10,
        on_close: Callable[[], None] | None = None,
        placement: str = "above",
    ) -> None:
        self.root = root
        self.font_size = font_size
        self.max_width = max_width
        self.auto_hide_seconds = auto_hide_seconds
        self.on_close = on_close
        self.placement = normalize_placement(placement)
        self._win: tk.Toplevel | None = None
        self._canvas: tk.Canvas | None = None
        self._hide_after_id: str | None = None
        self._watch_stop = threading.Event()
        self._watch_thread: threading.Thread | None = None
        self._gen = 0
        self._labels: list[PopupLabel] = []
        self._origin = (0, 0, 0, 0)  # left, top, w, h
        self._hidden_for_capture = False
        # Measured pill rects in screen coords (for layout / redraw)
        self._pill_rects: list[tuple[int, int, int, int, str, str]] = []

    def set_placement(self, placement: str) -> None:
        self.placement = normalize_placement(placement)

    @property
    def is_visible(self) -> bool:
        if self._win is None:
            return False
        try:
            return bool(self._win.winfo_exists())
        except tk.TclError:
            return False

    def hide(self) -> None:
        self._stop_watch()
        self._cancel_auto_hide()
        self._labels = []
        self._pill_rects = []
        if self._win is not None:
            try:
                self._win.destroy()
            except tk.TclError:
                pass
            self._win = None
            self._canvas = None
            try:
                self.root.update_idletasks()
            except tk.TclError:
                pass
        if self.on_close:
            try:
                self.on_close()
            except Exception:  # noqa: BLE001
                pass

    def show_loading(self, x: int, y: int) -> None:
        self._stop_watch()
        lab = PopupLabel("…", x, y, 40, 18, color=_TEXT_DIM)
        self._show_labels([lab], x - 8, y - 8, 80, 40, auto_hide=False)

    def show_loading_over_region(self, left: int, top: int, width: int, height: int) -> None:
        self._stop_watch()
        lab = PopupLabel(
            "…",
            left + max(0, width // 2 - 12),
            top + max(0, height // 2 - 8),
            40,
            18,
            color=_TEXT_DIM,
        )
        self._show_labels([lab], left, top, max(width, 40), max(height, 24), auto_hide=False)

    def show_result(
        self,
        x: int,
        y: int,
        source: str = "",
        translation: str = "",
        focus_word: str = "",
        word_translation: str = "",
        phonetic: str = "",
        definitions: list[str] | None = None,
        error: str | None = None,
        pair_label: str = "",
        offline_hit: bool = False,
    ) -> None:
        text = (translation or word_translation or "").strip()
        if not text:
            text = (error or "—").strip()
            color = _TEXT_ERR
        else:
            color = _TEXT
        lab = PopupLabel(text, x + 8, y + 8, min(self.max_width, 280), 20, color=color)
        self._show_labels([lab], x, y, min(self.max_width, 320), 80)

    def show_over_region(
        self,
        left: int,
        top: int,
        width: int,
        height: int,
        translation: str,
        *,
        source_text: str = "",
        error: str | None = None,
        ttl_seconds: float | None = None,
        watch_source: bool = True,
        ocr_lang: str = "en",
        ocr_engine: object | None = None,
        labels: list[PopupLabel] | None = None,
    ) -> None:
        """Draw translation pill(s) over the selected rectangle (auto-overlay style)."""
        if labels:
            pills = labels
        else:
            text = (translation or "").strip()
            if not text:
                text = (error or "—").strip()
                color = _TEXT_ERR
            else:
                color = _TEXT
            # Single pill covering / sitting on the selection block
            pills = [
                PopupLabel(
                    text=text,
                    screen_x=left,
                    screen_y=top,
                    width=max(8, width),
                    height=max(8, height),
                    color=color,
                )
            ]

        ttl = self.auto_hide_seconds if ttl_seconds is None else float(ttl_seconds)
        self._show_labels(
            pills,
            left,
            top,
            max(width, 40),
            max(height, 24),
            auto_hide=False,
        )

        if watch_source and source_text.strip() and ocr_engine is not None and not error:
            self._start_presence_watch(
                left=left,
                top=top,
                width=width,
                height=height,
                source_text=source_text,
                ttl_seconds=max(1.0, ttl if ttl > 0 else 10.0),
                ocr_lang=ocr_lang,
                ocr_engine=ocr_engine,
            )
        elif ttl > 0:
            self._schedule_auto_hide(ttl)

    def show_message(self, x: int, y: int, message: str) -> None:
        lab = PopupLabel(message, x + 8, y + 8, min(self.max_width, 300), 20, color=_TEXT)
        self._show_labels([lab], x, y, min(self.max_width, 340), 80)

    # --- drawing (same visual language as Auto OverlayCanvas) ---

    def _measure_pills(
        self, labels: list[PopupLabel]
    ) -> list[tuple[PopupLabel, list[str], int, int, int]]:
        """Return list of (lab, lines, wrap, text_w, text_h)."""
        font = self._font(bold=True)
        out: list[tuple[PopupLabel, list[str], int, int, int]] = []
        for lab in labels:
            wrap = max(40, min(self.max_width, lab.width + 48))
            lines = self._wrap_lines(lab.text, font, wrap)
            tw = max((font.measure(ln) for ln in lines), default=40)
            th = max(font.metrics("linespace"), 14) * max(1, len(lines))
            out.append((lab, lines, wrap, tw, th))
        return out

    def _layout_pills(
        self,
        labels: list[PopupLabel],
        region_left: int,
        region_top: int,
        region_w: int,
        region_h: int,
    ) -> tuple[int, int, int, int, list[tuple[int, int, int, int, str, str]]]:
        """Compute host rect + list of (sx, sy, pw, ph, text, color) screen coords."""
        measured = self._measure_pills(labels)
        pad_x, pad_y = 5, 2
        placement = self.placement
        rects: list[tuple[int, int, int, int, str, str]] = []

        if is_corner_placement(placement):
            # Stack all pills into one block at a screen corner
            block_w = 40
            block_h = 0
            gap_y = 4
            items: list[tuple[int, int, int, int, str, str]] = []
            for lab, lines, wrap, tw, th in measured:
                pill_w = min(max(lab.width, tw + pad_x * 2) + 2, wrap + pad_x * 2 + 4)
                pill_h = th + pad_y * 2
                items.append((pill_w, pill_h, lab.text, lab.color or _TEXT, tw, th))
                block_w = max(block_w, pill_w)
                block_h += pill_h + gap_y
            if items:
                block_h -= gap_y
            block_w = max(40, block_w + 8)
            block_h = max(24, block_h + 8)

            try:
                from src.capture import primary_monitor_bounds

                sl, st, sw, sh = primary_monitor_bounds()
            except Exception:  # noqa: BLE001
                sl, st, sw, sh = 0, 0, 1920, 1080

            host_l, host_t = corner_host_origin(
                placement, block_w, block_h, sl, st, sw, sh, CORNER_MARGIN
            )
            y_off = 4
            for pill_w, pill_h, text, color, _tw, _th in items:
                rects.append((host_l + 4, host_t + y_off, pill_w, pill_h, text, color))
                y_off += pill_h + gap_y
            return host_l, host_t, block_w, block_h, rects

        # Relative to each source box
        host_left = region_left
        host_top = region_top
        max_right = region_left + region_w
        max_bottom = region_top + region_h

        for lab, lines, wrap, tw, th in measured:
            pill_w = min(max(lab.width, tw + pad_x * 2) + 2, wrap + pad_x * 2 + 4)
            pill_h = th + pad_y * 2
            dx, dy = relative_pill_offset(
                placement, source_h=max(8, lab.height), pill_h=pill_h, gap=LABEL_GAP
            )
            sx = lab.screen_x + dx
            sy = lab.screen_y + dy
            # Keep multi-line text body stored for redraw
            text = "\n".join(lines) if len(lines) > 1 else (lines[0] if lines else lab.text)
            rects.append((sx, sy, pill_w, pill_h, text, lab.color or _TEXT))
            host_left = min(host_left, sx - 4)
            host_top = min(host_top, sy - 4)
            max_right = max(max_right, sx + pill_w + 8)
            max_bottom = max(max_bottom, sy + pill_h + 8)

        # Extra pad so slight position jitter / font metrics never clip
        if normalize_placement(placement) == "above":
            host_top = min(host_top, region_top - HOST_PAD)
        elif normalize_placement(placement) == "below":
            max_bottom = max(max_bottom, region_top + region_h + HOST_PAD)

        host_w = max(40, max_right - host_left)
        host_h = max(24, max_bottom - host_top)
        return host_left, host_top, host_w, host_h, rects

    def _show_labels(
        self,
        labels: list[PopupLabel],
        left: int,
        top: int,
        width: int,
        height: int,
        auto_hide: bool = True,
    ) -> None:
        self._stop_watch()
        self._cancel_auto_hide()
        self._labels = list(labels)

        host_l, host_t, host_w, host_h, rects = self._layout_pills(
            labels, left, top, width, height
        )
        self._pill_rects = rects
        self._origin = (host_l, host_t, host_w, host_h)

        self._ensure_window(host_l, host_t, host_w, host_h)
        self._redraw()
        if auto_hide:
            self._schedule_auto_hide()

    def _ensure_window(self, left: int, top: int, width: int, height: int) -> None:
        if self._win is not None:
            try:
                if self._win.winfo_exists():
                    self._win.geometry(f"{width}x{height}+{left}+{top}")
                    if self._canvas is not None:
                        self._canvas.config(width=width, height=height)
                    self._force_topmost(self._win)
                    return
            except tk.TclError:
                self._win = None
                self._canvas = None

        win = tk.Toplevel(self.root)
        win.overrideredirect(True)
        try:
            win.attributes("-topmost", True)
        except tk.TclError:
            pass
        try:
            win.wm_attributes("-transparentcolor", _BG)
        except tk.TclError:
            try:
                win.attributes("-alpha", 0.94)
            except tk.TclError:
                pass
        win.configure(bg=_BG)
        win.geometry(f"{width}x{height}+{left}+{top}")
        win.bind("<Escape>", lambda _e: self.hide())
        win.bind("<Button-1>", lambda _e: self.hide())

        canvas = tk.Canvas(
            win,
            width=width,
            height=height,
            bg=_BG,
            highlightthickness=0,
            bd=0,
        )
        canvas.pack(fill="both", expand=True)
        canvas.bind("<Button-1>", lambda _e: self.hide())

        self._win = win
        self._canvas = canvas
        try:
            win.deiconify()
            win.lift()
        except tk.TclError:
            pass
        self._apply_clickthrough(win)
        self._force_topmost(win)

    def _redraw(self) -> None:
        if self._canvas is None:
            return
        try:
            self._canvas.delete("all")
        except tk.TclError:
            return
        origin_l, origin_t, _, _ = self._origin
        font = self._font(bold=True)
        pad_x, pad_y = 5, 2
        line_h = max(font.metrics("linespace"), 14)

        for sx, sy, pill_w, pill_h, text, color in self._pill_rects:
            tx = sx - origin_l
            ty = sy - origin_t
            x1, y1 = tx, ty
            x2, y2 = tx + pill_w, ty + pill_h
            self._canvas.create_rectangle(
                x1, y1, x2, y2, fill=_PILL_FILL, outline=_PILL_OUTLINE, width=1
            )
            lines = (text or "—").split("\n")
            for i, ln in enumerate(lines):
                self._canvas.create_text(
                    tx + pad_x,
                    ty + pad_y + i * line_h,
                    text=ln,
                    anchor="nw",
                    fill=color or _TEXT,
                    font=font,
                )

    @staticmethod
    def _wrap_lines(text: str, font: tkfont.Font, wrap: int) -> list[str]:
        text = (text or "").strip() or "—"
        words = text.split()
        if not words:
            return ["—"]
        lines: list[str] = []
        cur = words[0]
        for w in words[1:]:
            trial = f"{cur} {w}"
            if font.measure(trial) <= wrap:
                cur = trial
            else:
                lines.append(cur)
                cur = w
        lines.append(cur)
        return lines[:12]

    def _font(self, bold: bool = False, size_delta: int = 0) -> tkfont.Font:
        return tkfont.Font(
            family="Segoe UI",
            size=max(8, self.font_size + size_delta),
            weight="bold" if bold else "normal",
        )

    def _schedule_auto_hide(self, secs: float | None = None) -> None:
        self._cancel_auto_hide()
        use = float(self.auto_hide_seconds if secs is None else secs)
        if use <= 0 or self._win is None:
            return
        try:
            self._hide_after_id = self.root.after(int(use * 1000), self.hide)
        except (RuntimeError, tk.TclError):
            self._hide_after_id = None

    def _cancel_auto_hide(self) -> None:
        if self._hide_after_id is not None:
            try:
                self.root.after_cancel(self._hide_after_id)
            except (ValueError, tk.TclError):
                pass
            self._hide_after_id = None

    def _stop_watch(self) -> None:
        self._watch_stop.set()
        self._gen += 1
        t = self._watch_thread
        self._watch_thread = None
        if t and t.is_alive() and t is not threading.current_thread():
            t.join(timeout=0.05)

    def _overlay_hwnd(self) -> int:
        if self._win is None:
            return 0
        try:
            if not self._win.winfo_exists():
                return 0
            return self._hwnd(self._win)
        except (tk.TclError, Exception):  # noqa: BLE001
            return 0

    def _start_presence_watch(
        self,
        *,
        left: int,
        top: int,
        width: int,
        height: int,
        source_text: str,
        ttl_seconds: float,
        ocr_lang: str,
        ocr_engine: object,
    ) -> None:
        self._stop_watch()
        self._watch_stop = threading.Event()
        gen = self._gen
        stop = self._watch_stop
        deadline = time.monotonic() + ttl_seconds
        expected = " ".join((source_text or "").split())

        def loop() -> None:
            from src.auto_overlay import _hamming, _image_ahash
            from src.capture import (
                capture_region,
                capture_region_no_overlay,
                preprocess_for_ocr,
            )

            # First check after a short settle — no hide
            if stop.wait(0.6):
                return
            last_hash: int | None = None
            unchanged_ticks = 0
            while not stop.is_set():
                if gen != self._gen:
                    return
                if time.monotonic() >= deadline:
                    log.info("Anchored translation TTL expired")
                    self._ui_hide()
                    return
                try:
                    exclude: set[int] = set()
                    oh = self._overlay_hwnd()
                    if oh:
                        exclude.add(oh)

                    # Prefer PrintWindow crop — overlay stays visible (no blink)
                    cap = capture_region_no_overlay(
                        left, top, width, height, exclude_hwnds=exclude
                    )
                    used_hide = False
                    if cap is None:
                        # Rare fallback: hide briefly only when PrintWindow fails
                        if not self._withdraw_sync(timeout=0.5):
                            if stop.wait(0.7):
                                return
                            continue
                        used_hide = True
                        time.sleep(0.02)
                        try:
                            cap = capture_region(left, top, width, height)
                        finally:
                            self._restore_sync(timeout=0.5)

                    if cap is None:
                        if stop.wait(0.7):
                            return
                        continue

                    # Cheap pixel hash: skip OCR while region looks unchanged
                    small = cap.image.resize(
                        (
                            max(16, min(48, cap.image.width // 8)),
                            max(10, min(28, cap.image.height // 8)),
                        ),
                        Image.Resampling.BILINEAR,
                    )
                    frame_hash = _image_ahash(small, size=12)
                    if last_hash is not None and _hamming(last_hash, frame_hash) <= 6:
                        unchanged_ticks += 1
                        # Still present (unchanged pixels) — longer sleep
                        if stop.wait(min(2.0, 0.9 + unchanged_ticks * 0.15)):
                            return
                        continue

                    last_hash = frame_hash
                    unchanged_ticks = 0

                    img = preprocess_for_ocr(cap.image, upscale=1.5)
                    ocr = ocr_engine.recognize(img, lang=ocr_lang)  # type: ignore[attr-defined]
                    got = " ".join((ocr.text or "").split())

                    if used_hide:
                        log.debug("presence watch used hide-fallback capture")

                    if not source_still_present(expected, got):
                        log.info(
                            "Source text gone/changed — hide translation "
                            "(had %r, now %r)",
                            expected[:60],
                            got[:60],
                        )
                        self._ui_hide()
                        return
                except Exception as exc:  # noqa: BLE001
                    log.debug("presence watch OCR: %s", exc)
                    try:
                        self._restore_sync(timeout=0.3)
                    except Exception:  # noqa: BLE001
                        pass
                # Check less often — less work, less chance of any flash
                if stop.wait(0.85):
                    return

        self._watch_thread = threading.Thread(
            target=loop, name="presence-watch", daemon=True
        )
        self._watch_thread.start()

    def _withdraw_sync(self, timeout: float = 0.5) -> bool:
        done = threading.Event()

        def ui() -> None:
            try:
                if self._win is not None:
                    self._win.withdraw()
            except tk.TclError:
                pass
            done.set()

        try:
            self.root.after(0, ui)
        except (RuntimeError, tk.TclError):
            return False
        return done.wait(timeout=timeout)

    def _restore_sync(self, timeout: float = 0.5) -> bool:
        done = threading.Event()

        def ui() -> None:
            try:
                if self._win is not None and self._win.winfo_exists():
                    self._win.deiconify()
                    self._win.lift()
                    self._force_topmost(self._win)
            except tk.TclError:
                pass
            done.set()

        try:
            self.root.after(0, ui)
        except (RuntimeError, tk.TclError):
            return False
        return done.wait(timeout=timeout)

    def _ui_hide(self) -> None:
        try:
            self.root.after(0, self.hide)
        except (RuntimeError, tk.TclError):
            pass

    @staticmethod
    def _hwnd(win: tk.Toplevel) -> int:
        import ctypes

        hwnd = int(win.winfo_id())
        user32 = ctypes.windll.user32
        parent = user32.GetParent(hwnd)
        while parent:
            hwnd = parent
            parent = user32.GetParent(hwnd)
        return int(hwnd)

    def _apply_clickthrough(self, win: tk.Toplevel) -> None:
        try:
            import ctypes

            user32 = ctypes.windll.user32
            win.update_idletasks()
            hwnd = self._hwnd(win)
            get_long = getattr(user32, "GetWindowLongPtrW", None) or user32.GetWindowLongW
            set_long = getattr(user32, "SetWindowLongPtrW", None) or user32.SetWindowLongW
            style = get_long(hwnd, GWL_EXSTYLE)
            # Not fully transparent to hits so click can close; keep toolwindow/noactivate
            style |= WS_EX_LAYERED | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE
            # Do NOT set WS_EX_TRANSPARENT — user may click to dismiss
            set_long(hwnd, GWL_EXSTYLE, style)
        except Exception as exc:  # noqa: BLE001
            log.debug("exstyle failed: %s", exc)

    def _force_topmost(self, win: tk.Toplevel) -> None:
        try:
            import ctypes

            user32 = ctypes.windll.user32
            win.update_idletasks()
            hwnd = self._hwnd(win)
            user32.SetWindowPos(
                hwnd,
                HWND_TOPMOST,
                0,
                0,
                0,
                0,
                SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_SHOWWINDOW,
            )
        except Exception:
            pass


def source_still_present(expected: str, current: str, threshold: float = 0.38) -> bool:
    """True if OCR of the region still looks like the original source phrase."""
    a = " ".join((expected or "").split()).casefold()
    b = " ".join((current or "").split()).casefold()
    if not a:
        return bool(b)
    if not b:
        return False
    if a in b or b in a:
        return True
    ratio = SequenceMatcher(None, a, b).ratio()
    if ratio >= threshold:
        return True
    wa = {w for w in a.split() if len(w) > 2}
    wb = {w for w in b.split() if len(w) > 2}
    if wa and wb:
        inter = len(wa & wb)
        if inter / max(1, len(wa)) >= 0.45:
            return True
    return False
