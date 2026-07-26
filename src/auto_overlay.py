"""Live auto-translate overlays: OCR screen → place translations over text lines.

Stability:
  • Labels are NOT wiped at the start of each tick (that caused blink).
  • Sticky tracks: a line must be missing for several frames before removal.
  • Unchanged screen (image hash) → skip OCR entirely, keep current labels.
  • PrintWindow capture of the game HWND does not include our overlay, so we
    often skip hiding the overlay at all.

Speed:
  • Parallel line translation (thread pool + local cache).
  • Frame-skip when pixels barely change.
  • Cached translations by source phrase.
"""

from __future__ import annotations

import hashlib
import logging
import re
import threading
import time
import tkinter as tk
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from tkinter import font as tkfont

from PIL import Image

from src.capture import capture_for_auto, preprocess_for_ocr
from src.ocr_engine import OcrEngine, OcrLineBox
from src.placement import (
    CORNER_MARGIN,
    HOST_PAD,
    HOST_PAD_MAX,
    LABEL_GAP,
    corner_host_origin,
    is_corner_placement,
    normalize_placement,
    relative_pill_offset,
)

log = logging.getLogger("ght")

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

# How many consecutive ticks a line may be missing before we drop it
_MISS_LIMIT = 2
# Max centre-distance (px) to match a sticky track to a new OCR line
_MATCH_DIST = 70
# Image hash: max bit difference to treat frame as "same"
_HASH_HAMMING_MAX = 6


@dataclass
class OverlayLabel:
    text: str
    source: str
    screen_x: int
    screen_y: int
    width: int
    height: int


@dataclass
class _StickyTrack:
    source: str
    translation: str
    screen_x: int
    screen_y: int
    width: int
    height: int
    misses: int = 0
    id: str = field(default="")

    def to_label(self) -> OverlayLabel:
        return OverlayLabel(
            text=self.translation,
            source=self.source,
            screen_x=self.screen_x,
            screen_y=self.screen_y,
            width=self.width,
            height=self.height,
        )


def _looks_like_target_lang(text: str, target_lang: str) -> bool:
    t = (target_lang or "").lower()
    if not text.strip():
        return True
    cyr = sum(1 for c in text if "\u0400" <= c <= "\u04FF")
    latin = sum(1 for c in text if ("A" <= c <= "Z") or ("a" <= c <= "z"))
    cjk = sum(1 for c in text if "\u3040" <= c <= "\u30FF" or "\u4E00" <= c <= "\u9FFF")
    letters = cyr + latin + cjk
    if letters < 2:
        return False
    if t.startswith("ru") or t in {"uk", "be", "bg"}:
        return cyr / letters > 0.55
    if t.startswith("zh") or t in {"ja", "ko"}:
        return cjk / letters > 0.4
    return latin / letters > 0.7 and cyr / letters < 0.2


def _norm_text(text: str) -> str:
    t = re.sub(r"\s+", " ", (text or "").strip()).casefold()
    # Collapse OCR jitter on punctuation
    t = re.sub(r"[^\w\s]+", " ", t, flags=re.UNICODE)
    return re.sub(r"\s+", " ", t).strip()


def _wrap_text(font: tkfont.Font, text: str, max_width: int) -> list[str]:
    """Simple word wrap for overlay pills."""
    text = (text or "").strip()
    if not text:
        return [""]
    max_width = max(40, int(max_width))
    words = text.split()
    if not words:
        return [text]
    lines: list[str] = []
    cur = words[0]
    for w in words[1:]:
        trial = f"{cur} {w}"
        try:
            width = font.measure(trial)
        except tk.TclError:
            width = len(trial) * 8
        if width <= max_width:
            cur = trial
        else:
            lines.append(cur)
            cur = w
    lines.append(cur)
    return lines[:6]  # hard cap so a pill never covers half the screen


def _text_similar(a: str, b: str, threshold: float = 0.72) -> bool:
    na, nb = _norm_text(a), _norm_text(b)
    if not na or not nb:
        return False
    if na == nb or na in nb or nb in na:
        return True
    return SequenceMatcher(None, na, nb).ratio() >= threshold


def _dist2(x1: int, y1: int, x2: int, y2: int) -> float:
    dx, dy = x1 - x2, y1 - y2
    return dx * dx + dy * dy


def _image_ahash(image: Image.Image, size: int = 12) -> int:
    """Simple average hash → int for frame-change detection (one resize only)."""
    g = image if image.mode == "L" else image.convert("L")
    if g.size != (size, size):
        g = g.resize((size, size), Image.Resampling.BILINEAR)
    raw = g.tobytes()
    n = len(raw) or 1
    avg = sum(raw) / n
    bits = 0
    for i, p in enumerate(raw):
        if p >= avg:
            bits |= 1 << i
    return bits


def _hamming(a: int, b: int) -> int:
    return (a ^ b).bit_count()


class OverlayCanvas:
    """Fullscreen click-through canvas that draws translation labels."""

    def __init__(
        self, root: tk.Tk, font_size: int = 12, placement: str = "above"
    ) -> None:
        self.root = root
        self.font_size = font_size
        self.placement = normalize_placement(placement)
        self._win: tk.Toplevel | None = None
        self._canvas: tk.Canvas | None = None
        self._labels: list[OverlayLabel] = []
        self._hidden_for_capture = False
        self._origin_left = 0
        self._origin_top = 0
        self._origin_w = 0
        self._origin_h = 0
        self._last_sig = ""

    def set_placement(self, placement: str) -> None:
        self.placement = normalize_placement(placement)
        self._last_sig = ""  # force redraw on next set_labels

    @property
    def is_open(self) -> bool:
        if self._win is None:
            return False
        try:
            return bool(self._win.winfo_exists())
        except tk.TclError:
            return False

    def ensure(self, left: int, top: int, width: int, height: int) -> None:
        self._origin_left = left
        self._origin_top = top
        self._origin_w = width
        self._origin_h = height
        if self._win is not None:
            try:
                if self._win.winfo_exists():
                    self._win.geometry(f"{width}x{height}+{left}+{top}")
                    if self._canvas is not None:
                        self._canvas.config(width=width, height=height)
                    return
            except tk.TclError:
                self._win = None

        win = tk.Toplevel(self.root)
        win.overrideredirect(True)
        win.attributes("-topmost", True)
        try:
            win.wm_attributes("-transparentcolor", "#ff00ff")
        except tk.TclError:
            try:
                win.attributes("-alpha", 0.92)
            except tk.TclError:
                pass
        win.configure(bg="#ff00ff")
        win.geometry(f"{width}x{height}+{left}+{top}")

        canvas = tk.Canvas(
            win,
            width=width,
            height=height,
            bg="#ff00ff",
            highlightthickness=0,
            bd=0,
        )
        canvas.pack(fill="both", expand=True)

        self._win = win
        self._canvas = canvas
        self._apply_clickthrough(win)
        self._force_topmost(win)

    def clear(self) -> None:
        self._labels = []
        self._last_sig = ""
        if self._canvas is not None:
            try:
                self._canvas.delete("all")
            except tk.TclError:
                pass

    def _sig(self, labels: list[OverlayLabel], left: int, top: int) -> str:
        parts = [f"{left},{top}|{self.placement}"]
        for lab in labels:
            parts.append(
                f"{lab.source[:40]}|{lab.text[:40]}|{lab.screen_x//4},{lab.screen_y//4}"
            )
        return hashlib.md5("|".join(parts).encode("utf-8", "ignore")).hexdigest()

    def _host_for(
        self, labels: list[OverlayLabel], left: int, top: int, width: int, height: int
    ) -> tuple[int, int, int, int]:
        """Compute host window geometry for current placement."""
        placement = self.placement
        if is_corner_placement(placement):
            font = tkfont.Font(
                family="Segoe UI", size=max(9, self.font_size), weight="bold"
            )
            pad_x, pad_y = 5, 2
            gap_y = 4
            block_w = 40
            block_h = 8
            for lab in labels:
                try:
                    tw = font.measure(lab.text)
                    th = font.metrics("linespace")
                except tk.TclError:
                    tw, th = max(40, lab.width), max(16, lab.height)
                pill_w = min(max(lab.width, tw + pad_x * 2) + 2, tw + pad_x * 2 + 8)
                pill_h = th + pad_y * 2
                block_w = max(block_w, pill_w + 8)
                block_h += pill_h + gap_y
            if labels:
                block_h -= gap_y
            block_h = max(24, block_h)
            try:
                from src.capture import primary_monitor_bounds

                sl, st, sw, sh = primary_monitor_bounds()
            except Exception:  # noqa: BLE001
                sl, st, sw, sh = 0, 0, 1920, 1080
            hl, ht = corner_host_origin(
                placement, block_w, block_h, sl, st, sw, sh, CORNER_MARGIN
            )
            return hl, ht, block_w, block_h

        # Relative: expand host around capture rect for above/below/over
        # Dynamic pad from measured pill heights so long translations aren't clipped.
        font = tkfont.Font(
            family="Segoe UI", size=max(9, self.font_size), weight="bold"
        )
        pad_x, pad_y = 5, 2
        max_pill_h = HOST_PAD
        max_extra_w = 0
        for lab in labels:
            max_text_w = max(80, min(420, max(lab.width * 2, lab.width + 40)))
            lines = _wrap_text(font, lab.text, max_text_w)
            try:
                th = font.metrics("linespace")
            except tk.TclError:
                th = max(14, self.font_size + 4)
            pill_h = max(1, len(lines)) * th + pad_y * 2
            max_pill_h = max(max_pill_h, pill_h + LABEL_GAP + 8)
            try:
                line_w = max((font.measure(ln) for ln in lines), default=40)
            except tk.TclError:
                line_w = max_text_w
            max_extra_w = max(max_extra_w, line_w + pad_x * 2 + 12 - lab.width)

        pad = min(HOST_PAD_MAX, max(HOST_PAD, max_pill_h))
        host_left = left
        host_top = top
        host_w = width + max(0, max_extra_w)
        host_h = height
        p = normalize_placement(placement)
        if p == "above":
            host_top = top - pad
            host_h = height + pad
        elif p == "below":
            host_h = height + pad
        elif p == "over":
            host_h = max(height, pad)
        return host_left, host_top, host_w, host_h

    def set_labels(
        self, labels: list[OverlayLabel], left: int, top: int, width: int, height: int
    ) -> None:
        host_left, host_top, host_w, host_h = self._host_for(
            labels, left, top, width, height
        )

        sig = self._sig(labels, host_left, host_top)
        # Skip redraw if nothing meaningful changed (reduces flicker)
        if (
            sig == self._last_sig
            and not self._hidden_for_capture
            and self._win is not None
        ):
            try:
                if self._win.winfo_viewable() and labels:
                    return
            except tk.TclError:
                pass

        self.ensure(host_left, host_top, host_w, host_h)
        self._labels = list(labels)
        self._last_sig = sig
        if self._hidden_for_capture:
            return
        if not labels:
            self.clear()
            if self._win is not None:
                try:
                    self._win.withdraw()
                except tk.TclError:
                    pass
            return
        try:
            if self._win is not None:
                self._win.deiconify()
        except tk.TclError:
            pass
        self._redraw(host_left, host_top)
        if self._win is not None:
            self._apply_clickthrough(self._win)
            self._force_topmost(self._win)

    def hide_for_capture(self) -> None:
        """Temporarily hide window WITHOUT clearing labels (no blink of empty)."""
        self._hidden_for_capture = True
        if self._win is not None:
            try:
                self._win.withdraw()
            except tk.TclError:
                pass

    def show_after_capture(self) -> None:
        """Show again with the same labels that were kept in memory."""
        self._hidden_for_capture = False
        if not self._labels:
            return
        if self._win is None:
            return
        try:
            self._win.deiconify()
            self._win.lift()
            self._redraw(self._origin_left, self._origin_top)
            self._apply_clickthrough(self._win)
            self._force_topmost(self._win)
        except tk.TclError:
            pass

    def destroy(self) -> None:
        self._labels = []
        self._last_sig = ""
        if self._win is not None:
            try:
                self._win.destroy()
            except tk.TclError:
                pass
        self._win = None
        self._canvas = None
        self._hidden_for_capture = False

    def _redraw(self, origin_left: int, origin_top: int) -> None:
        if self._canvas is None:
            return
        try:
            self._canvas.delete("all")
        except tk.TclError:
            return
        font = tkfont.Font(family="Segoe UI", size=max(9, self.font_size), weight="bold")
        pad_x, pad_y = 5, 2
        placement = self.placement

        if is_corner_placement(placement):
            # Stack at host origin (already placed at screen corner)
            y_off = 4
            gap_y = 4
            for lab in self._labels:
                try:
                    tw = font.measure(lab.text)
                    th = font.metrics("linespace")
                except tk.TclError:
                    tw, th = max(40, lab.width), max(16, lab.height)
                pill_w = min(max(lab.width, tw + pad_x * 2) + 2, tw + pad_x * 2 + 8)
                pill_h = th + pad_y * 2
                tx, ty = 4, y_off
                self._canvas.create_rectangle(
                    tx,
                    ty,
                    tx + pill_w,
                    ty + pill_h,
                    fill="#10141e",
                    outline="#3a4560",
                    width=1,
                )
                self._canvas.create_text(
                    tx + pad_x,
                    ty + pad_y,
                    text=lab.text,
                    anchor="nw",
                    fill="#a8f0cc",
                    font=font,
                )
                y_off += pill_h + gap_y
            return

        for lab in self._labels:
            x = lab.screen_x - origin_left
            y = lab.screen_y - origin_top
            max_text_w = max(80, min(420, max(lab.width * 2, lab.width + 40)))
            lines = _wrap_text(font, lab.text, max_text_w)
            try:
                th = font.metrics("linespace")
                tw = max((font.measure(ln) for ln in lines), default=40)
            except tk.TclError:
                tw, th = max(40, lab.width), max(16, lab.height)
            pill_h = max(1, len(lines)) * th + pad_y * 2
            dx, dy = relative_pill_offset(
                placement,
                source_h=max(8, lab.height),
                pill_h=pill_h,
                gap=LABEL_GAP,
            )
            # Allow slight negative offsets inside expanded host (above pads top)
            ty = y + dy
            tx = max(0, x + dx)
            if ty < 0:
                ty = 0
            pill_w = tw + pad_x * 2 + 2
            x1, y1 = tx, ty
            x2, y2 = tx + pill_w, ty + pill_h
            self._canvas.create_rectangle(
                x1, y1, x2, y2, fill="#10141e", outline="#3a4560", width=1
            )
            self._canvas.create_text(
                tx + pad_x,
                ty + pad_y,
                text="\n".join(lines),
                anchor="nw",
                fill="#a8f0cc",
                font=font,
            )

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
            style |= WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE
            set_long(hwnd, GWL_EXSTYLE, style)
        except Exception as exc:  # noqa: BLE001
            log.debug("clickthrough failed: %s", exc)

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
        except Exception:  # noqa: BLE001
            pass


class AutoTranslateService:
    """Stable live overlay with sticky labels + parallel translate."""

    def __init__(
        self,
        root: tk.Tk,
        ocr: OcrEngine,
        translate_line: Callable[[str], str],
        *,
        get_source_lang: Callable[[], str],
        get_target_lang: Callable[[], str],
        interval: float = 1.2,
        max_lines: int = 25,
        min_chars: int = 2,
        ocr_max_width: int = 1280,
        font_size: int = 12,
        games_only: bool = True,
        get_games_only: Callable[[], bool] | None = None,
        on_status: Callable[[str], None] | None = None,
        ui_call: Callable[[Callable[[], None]], None] | None = None,
        placement: str = "above",
        get_placement: Callable[[], str] | None = None,
    ) -> None:
        self.root = root
        self.ocr = ocr
        self.translate_line = translate_line
        self.get_source_lang = get_source_lang
        self.get_target_lang = get_target_lang
        self.interval = max(0.6, float(interval))
        self.max_lines = max(5, int(max_lines))
        self.min_chars = max(1, int(min_chars))
        self.ocr_max_width = max(640, int(ocr_max_width))
        self._games_only_default = bool(games_only)
        self.get_games_only = get_games_only
        self.get_placement = get_placement
        self.on_status = on_status
        self.ui_call = ui_call or (lambda fn: root.after(0, fn))

        self.overlay = OverlayCanvas(
            root, font_size=font_size, placement=normalize_placement(placement)
        )
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._enabled = False
        self._cache: dict[str, str] = {}
        self._lock = threading.Lock()
        self._tracks: list[_StickyTrack] = []
        self._last_frame_hash: int | None = None
        self._last_origin = (0, 0, 0, 0)  # left, top, w, h
        # Created only while auto is ON (saves idle threads/memory)
        self._pool: ThreadPoolExecutor | None = None
        self._empty_streak = 0
        self._skip_status_cooldown = 0.0
        self._last_paint_sig: tuple | None = None
        self._last_status_msg = ""
        self._status_cooldown = 0.0

    @property
    def enabled(self) -> bool:
        return self._enabled

    def start(self) -> None:
        if self._enabled:
            return
        self._enabled = True
        self._stop.clear()
        self._tracks.clear()
        self._last_frame_hash = None
        self._last_paint_sig = None
        self._empty_streak = 0
        self._pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="tr")
        self._thread = threading.Thread(
            target=self._loop, name="auto-translate", daemon=True
        )
        self._thread.start()
        games = self._games_only()
        log.info(
            "Auto-translate started (interval=%.1fs, sticky=%d, games_only=%s)",
            self.interval,
            _MISS_LIMIT,
            games,
        )
        if games:
            self._status("Авто-перевод: ON · только в играх")
        else:
            self._status("Авто-перевод: ON")

    def stop(self) -> None:
        self._enabled = False
        self._stop.set()
        t = self._thread
        if t and t.is_alive():
            t.join(timeout=3.0)
        self._thread = None
        self._tracks.clear()
        self._last_frame_hash = None
        self._last_paint_sig = None
        pool = self._pool
        self._pool = None
        if pool is not None:
            try:
                pool.shutdown(wait=False, cancel_futures=True)
            except TypeError:
                pool.shutdown(wait=False)
            except Exception:  # noqa: BLE001
                pass

        def ui() -> None:
            self.overlay.destroy()

        try:
            self.ui_call(ui)
        except Exception:  # noqa: BLE001
            pass
        log.info("Auto-translate stopped")
        self._status("Авто-перевод: OFF")

    def toggle(self) -> bool:
        if self._enabled:
            self.stop()
        else:
            self.start()
        return self._enabled

    def _status(self, msg: str, *, force: bool = False, min_interval: float = 1.2) -> None:
        """Rate-limit UI status updates (Tk after thrash is costly)."""
        if not self.on_status:
            return
        now = time.monotonic()
        if not force:
            if msg == self._last_status_msg:
                return
            if now < self._status_cooldown:
                return
        self._last_status_msg = msg
        self._status_cooldown = now + max(0.3, min_interval)
        try:
            self.on_status(msg)
        except Exception:  # noqa: BLE001
            pass

    def _games_only(self) -> bool:
        if self.get_games_only is not None:
            try:
                return bool(self.get_games_only())
            except Exception:  # noqa: BLE001
                pass
        return self._games_only_default

    def _placement(self) -> str:
        if self.get_placement is not None:
            try:
                return normalize_placement(self.get_placement())
            except Exception:  # noqa: BLE001
                pass
        return self.overlay.placement

    def _idle_not_game(self, reason: str) -> None:
        """Clear overlays when FG is not a game — do not OCR desktop/apps."""
        had = bool(self._tracks)
        self._tracks.clear()
        self._last_frame_hash = None
        self._empty_streak = 0

        def clear() -> None:
            try:
                self.overlay.clear()
                if self.overlay._win is not None:  # noqa: SLF001
                    self.overlay._win.withdraw()  # noqa: SLF001
            except Exception:  # noqa: BLE001
                pass

        # Always drop any leftover pills when leaving a game
        if had or self.overlay.is_open:
            self.ui_call(clear)
        # Rate-limit status spam when sitting on desktop
        now = time.monotonic()
        if now >= self._skip_status_cooldown:
            self._skip_status_cooldown = now + 2.5
            self._status(f"Авто-перевод: ждёт игру · {reason}")

    def _loop(self) -> None:
        while not self._stop.is_set():
            t0 = time.monotonic()
            try:
                self._tick()
            except Exception as exc:  # noqa: BLE001
                log.exception("auto tick failed: %s", exc)
                self._status(f"Авто-перевод: ошибка — {exc}")
            elapsed = time.monotonic() - t0
            # If tick was heavy, wait less so we don't pile up; if frame-skipped, use full interval
            wait = max(0.2, self.interval - elapsed)
            self._stop.wait(wait)

    def _tick(self) -> None:
        # --- Capture only game-like FG window (never full desktop / Explorer) ---
        games_only = self._games_only()
        # capture_for_auto prefers PrintWindow (no overlay in frame). If it falls
        # back to mss of the game window rect, hide overlay briefly to avoid OCR of our pills.
        from src.game_filter import should_auto_translate

        allowed, info, reason = should_auto_translate(games_only=games_only)
        if not allowed:
            self._idle_not_game(reason)
            return

        # Pass FG info — skip second process/path lookup
        cap = capture_for_auto(games_only=games_only, info=info)
        if cap is None:
            # Game-like FG but capture failed (exclusive fullscreen black, etc.)
            self._idle_not_game(f"захват недоступен · {reason}")
            return

        # If capture was mss of the window, overlay might be inside the rect — hide once
        if str(cap.source).startswith("mss"):
            done = threading.Event()

            def hide() -> None:
                self.overlay.hide_for_capture()
                done.set()

            self.ui_call(hide)
            done.wait(timeout=0.35)
            time.sleep(0.015)
            try:
                # Re-capture clean frame after hide (reuse FG info)
                cap = capture_for_auto(games_only=games_only, info=info)
            finally:
                done2 = threading.Event()

                def show() -> None:
                    self.overlay.show_after_capture()
                    done2.set()

                self.ui_call(show)
                done2.wait(timeout=0.35)
            if cap is None:
                self._idle_not_game(f"захват недоступен · {reason}")
                return

        if self._stop.is_set():
            return

        # --- Frame skip when scene pixels almost unchanged (single tiny resize) ---
        frame_hash = _image_ahash(cap.image, size=12)
        if self._last_frame_hash is not None:
            if _hamming(self._last_frame_hash, frame_hash) <= _HASH_HAMMING_MAX:
                # Unchanged scene — no OCR/MT; only re-paint if labels moved
                n_live = sum(
                    1
                    for t in self._tracks
                    if t.misses == 0 and (t.translation or "").strip()
                )
                self._status(
                    f"Авто-перевод: {n_live} строк · кадр без изменений",
                    min_interval=2.5,
                )
                return
        self._last_frame_hash = frame_hash
        self._last_origin = (cap.left, cap.top, cap.width, cap.height)

        img, scale = self._downscale(cap.image, self.ocr_max_width)
        # Mild preprocess — skip heavy invert noise on full frames when possible
        proc = preprocess_for_ocr(img, upscale=1.0)

        src = self.get_source_lang()
        tgt = self.get_target_lang()
        ocr_lang = "auto" if (src or "").lower() in {"auto", ""} else src
        lines = self.ocr.recognize_lines(proc, lang=ocr_lang)

        candidates: list[tuple[int, int, int, int, str]] = []
        for line in lines:
            text = re.sub(r"\s+", " ", line.text).strip()
            if len(text) < self.min_chars:
                continue
            if _looks_like_target_lang(text, tgt):
                continue
            if re.fullmatch(r"[\d\W_]+", text):
                continue
            sx = int(cap.left + line.left / scale)
            sy = int(cap.top + line.top / scale)
            sw = max(8, int(line.width / scale))
            sh = max(8, int(line.height / scale))
            candidates.append((sx, sy, sw, sh, text))

        candidates.sort(key=lambda c: (len(c[4]), c[2] * c[3]), reverse=True)
        candidates = candidates[: self.max_lines]

        if not candidates:
            self._empty_streak += 1
            # Tolerate one empty OCR frame (noise) before clearing pills
            if self._empty_streak >= 2:
                self._tracks.clear()

                def empty() -> None:
                    self.overlay.set_labels([], cap.left, cap.top, cap.width, cap.height)

                self.ui_call(empty)
                self._status("Авто-перевод: нет текста")
            else:
                self._status("Авто-перевод: краткий пропуск OCR…")
            return

        self._empty_streak = 0

        # --- Match sticky tracks ONLY to similar source text (never relocate old tr) ---
        used_cand: set[int] = set()
        for trk in self._tracks:
            best_i = -1
            best_score = 1e18
            for i, (sx, sy, sw, sh, text) in enumerate(candidates):
                if i in used_cand:
                    continue
                # Must be the same phrase (OCR jitter ok) — not "whatever is nearby"
                if not _text_similar(trk.source, text, threshold=0.68):
                    continue
                cx = sx + sw // 2
                cy = sy + sh // 2
                tcx = trk.screen_x + trk.width // 2
                tcy = trk.screen_y + trk.height // 2
                d = _dist2(cx, cy, tcx, tcy)
                # Same text may move a bit (scroll); allow larger travel if text matches
                if d > (_MATCH_DIST * 3) ** 2:
                    continue
                if d < best_score:
                    best_score = d
                    best_i = i
            if best_i >= 0:
                sx, sy, sw, sh, text = candidates[best_i]
                used_cand.add(best_i)
                trk.misses = 0
                trk.screen_x, trk.screen_y = sx, sy
                trk.width, trk.height = sw, sh
                trk.source = text  # adopt latest OCR spelling
            else:
                trk.misses += 1

        # Drop tracks missing too long OR without a real translation
        self._tracks = [
            t
            for t in self._tracks
            if t.misses < _MISS_LIMIT and (t.translation or "").strip()
        ]

        # --- New lines → translate in parallel ---
        new_items: list[tuple[int, int, int, int, str]] = [
            candidates[i] for i in range(len(candidates)) if i not in used_cand
        ]

        def translate_one(text: str) -> str:
            # L1 in-process + Translator memory/disk cache (data/mt_cache.json)
            key = f"{src}|{tgt}|{_norm_text(text)}"
            with self._lock:
                hit = self._cache.get(key)
            if hit is not None:
                return hit
            try:
                tr = (self.translate_line(text) or "").strip()
            except Exception as exc:  # noqa: BLE001
                log.debug("translate fail %r: %s", text[:40], exc)
                tr = ""
            if tr:
                with self._lock:
                    self._cache[key] = tr
                    if len(self._cache) > 3000:
                        for k in list(self._cache.keys())[:1500]:
                            self._cache.pop(k, None)
            return tr

        to_fetch: list[str] = []
        for sx, sy, sw, sh, text in new_items:
            to_fetch.append(text)
        for trk in self._tracks:
            if not trk.translation:
                to_fetch.append(trk.source)

        uniq = list(dict.fromkeys(to_fetch))
        results: dict[str, str] = {}
        pool = self._pool
        if uniq and pool is not None:
            futs = {pool.submit(translate_one, t): t for t in uniq}
            for fut in as_completed(futs):
                if self._stop.is_set():
                    break
                t = futs[fut]
                try:
                    results[t] = fut.result()
                except Exception:  # noqa: BLE001
                    results[t] = ""
        elif uniq:
            # Pool missing (stopping) — sequential fallback
            for t in uniq:
                results[t] = translate_one(t)

        for sx, sy, sw, sh, text in new_items:
            tr = results.get(text, "")
            if not tr:
                key = f"{src}|{tgt}|{_norm_text(text)}"
                with self._lock:
                    tr = self._cache.get(key, "")
            # No translation → show nothing for this place (never reuse another line's tr)
            if not tr or _norm_text(tr) == _norm_text(text):
                continue
            self._tracks.append(
                _StickyTrack(
                    source=text,
                    translation=tr,
                    screen_x=sx,
                    screen_y=sy,
                    width=sw,
                    height=sh,
                    misses=0,
                    id=_norm_text(text)[:48],
                )
            )

        # Cap track count
        if len(self._tracks) > self.max_lines:
            self._tracks.sort(key=lambda t: (t.misses, -len(t.source)))
            self._tracks = self._tracks[: self.max_lines]

        # Only active tracks with a real translation — no ghosts at new positions
        labels = [
            t.to_label()
            for t in self._tracks
            if t.misses == 0 and (t.translation or "").strip()
        ]
        place = self._placement()
        paint_sig = (
            place,
            cap.left,
            cap.top,
            cap.width,
            cap.height,
            tuple(
                (lb.text, lb.screen_x, lb.screen_y, lb.width, lb.height)
                for lb in labels
            ),
        )
        if paint_sig == self._last_paint_sig:
            self._status(
                f"Авто-перевод: {len(labels)} строк · {cap.source}",
                min_interval=2.0,
            )
            return
        self._last_paint_sig = paint_sig

        def paint() -> None:
            self.overlay.set_placement(place)
            self.overlay.set_labels(labels, cap.left, cap.top, cap.width, cap.height)

        self.ui_call(paint)
        self._status(f"Авто-перевод: {len(labels)} строк · {cap.source}")

    @staticmethod
    def _downscale(image: Image.Image, max_width: int) -> tuple[Image.Image, float]:
        if image.width <= max_width:
            return image, 1.0
        scale = max_width / float(image.width)
        h = max(1, int(image.height * scale))
        resized = image.resize((max_width, h), Image.Resampling.BILINEAR)
        return resized, scale
