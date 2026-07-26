"""Reliable global hotkeys for Windows games.

Uses two mechanisms in parallel (with debounce so only one fires):
1. RegisterHotKey — OS-level, works over most windowed/borderless apps
2. GetAsyncKeyState polling — reads physical key state even when games
   swallow keyboard hooks / raw input

Exclusive Fullscreen can still block everything; Borderless/Windowed is required.
If the game runs as Administrator, this app must also run elevated.
"""

from __future__ import annotations

import ctypes
import logging
import threading
import time
from collections.abc import Callable
from ctypes import wintypes
from dataclasses import dataclass

log = logging.getLogger("ght")

user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32

MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008
MOD_NOREPEAT = 0x4000

WM_HOTKEY = 0x0312
WM_QUIT = 0x0012

VK_ESCAPE = 0x1B
VK_CONTROL = 0x11
VK_SHIFT = 0x10
VK_MENU = 0x12  # Alt
VK_LWIN = 0x5B
VK_RWIN = 0x5C

# Virtual-key map for common keys
_VK_NAMES: dict[str, int] = {
    "esc": VK_ESCAPE,
    "escape": VK_ESCAPE,
    "space": 0x20,
    "tab": 0x09,
    "enter": 0x0D,
    "return": 0x0D,
    "backspace": 0x08,
    "delete": 0x2E,
    "insert": 0x2D,
    "home": 0x24,
    "end": 0x23,
    "pageup": 0x21,
    "pagedown": 0x22,
    "up": 0x26,
    "down": 0x28,
    "left": 0x25,
    "right": 0x27,
    **{f"f{i}": 0x70 + i - 1 for i in range(1, 25)},
}


class POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


def get_cursor_pos() -> tuple[int, int]:
    pt = POINT()
    user32.GetCursorPos(ctypes.byref(pt))
    return int(pt.x), int(pt.y)


def normalize_hotkey(hotkey: str) -> str:
    """Normalize 'CTRL + Shift + T' / pynput-style → 'ctrl+shift+t'."""
    raw = (hotkey or "").strip().lower()
    if not raw:
        raise ValueError("Empty hotkey")
    # Accept legacy pynput form: <ctrl>+<shift>+t
    raw = raw.replace("<", "").replace(">", "")
    parts = [p.strip() for p in raw.replace(" ", "").split("+") if p.strip()]
    if not parts:
        raise ValueError("Empty hotkey")

    mods: list[str] = []
    main: str | None = None
    for p in parts:
        if p in {"ctrl", "control"}:
            if "ctrl" not in mods:
                mods.append("ctrl")
        elif p == "alt":
            if "alt" not in mods:
                mods.append("alt")
        elif p == "shift":
            if "shift" not in mods:
                mods.append("shift")
        elif p in {"win", "cmd", "super", "meta"}:
            if "win" not in mods:
                mods.append("win")
        else:
            if main is not None:
                raise ValueError(f"Multiple main keys in hotkey: {hotkey!r}")
            main = p
    if not main:
        raise ValueError(f"No main key in hotkey: {hotkey!r}")
    # Validate via parse (raises on unknown keys)
    parse_hotkey("+".join([*mods, main]))
    return "+".join([*mods, main])


def format_hotkey_display(hotkey: str) -> str:
    """'ctrl+shift+t' → 'Ctrl + Shift + T'."""
    try:
        norm = normalize_hotkey(hotkey)
    except ValueError:
        return (hotkey or "").strip() or "—"
    return " + ".join(p.upper() if len(p) == 1 else p.capitalize() for p in norm.split("+"))


def parse_hotkey(hotkey: str) -> tuple[int, int]:
    """Parse 'ctrl+shift+t' → (MOD_ flags, virtual-key code)."""
    parts = [p.strip().lower() for p in hotkey.replace(" ", "").split("+") if p.strip()]
    if not parts:
        raise ValueError("Empty hotkey")
    # Strip optional pynput brackets
    parts = [p.replace("<", "").replace(">", "") for p in parts]
    mods = 0
    vk = 0
    for p in parts:
        if p in {"ctrl", "control"}:
            mods |= MOD_CONTROL
        elif p == "alt":
            mods |= MOD_ALT
        elif p == "shift":
            mods |= MOD_SHIFT
        elif p in {"win", "cmd", "super", "meta"}:
            mods |= MOD_WIN
        elif p in _VK_NAMES:
            vk = _VK_NAMES[p]
        elif len(p) == 1 and p.isalpha():
            vk = ord(p.upper())
        elif len(p) == 1 and p.isdigit():
            vk = ord(p)
        else:
            raise ValueError(f"Unknown key part: {p!r} in {hotkey!r}")
    if not vk:
        raise ValueError(f"No main key in hotkey: {hotkey!r}")
    return mods, vk


# Tk keysym → config token (main key only)
_TK_KEYSYM_MAP: dict[str, str] = {
    "escape": "escape",
    "esc": "escape",
    "space": "space",
    "tab": "tab",
    "return": "enter",
    "backspace": "backspace",
    "delete": "delete",
    "insert": "insert",
    "home": "home",
    "end": "end",
    "prior": "pageup",
    "next": "pagedown",
    "up": "up",
    "down": "down",
    "left": "left",
    "right": "right",
    **{f"f{i}": f"f{i}" for i in range(1, 25)},
}

_MODIFIER_KEYSYMS = frozenset({
    "shift_l", "shift_r", "control_l", "control_r",
    "alt_l", "alt_r", "meta_l", "meta_r",
    "win_l", "win_r", "super_l", "super_r",
})


def hotkey_from_tk_event(event: object) -> str | None:
    """Build 'ctrl+shift+t' from a tkinter KeyPress event, or None if incomplete."""
    keysym = str(getattr(event, "keysym", "") or "").lower()
    if not keysym or keysym in _MODIFIER_KEYSYMS:
        return None

    state = int(getattr(event, "state", 0) or 0)
    # Tk state bits (Windows): Shift=0x1, Control=0x4, Alt/Mod1=0x20000 (also 0x8)
    mods: list[str] = []
    if state & 0x4:
        mods.append("ctrl")
    if state & 0x1:
        mods.append("shift")
    if state & 0x20000 or state & 0x8:
        mods.append("alt")

    if keysym in _TK_KEYSYM_MAP:
        main = _TK_KEYSYM_MAP[keysym]
    elif len(keysym) == 1 and (keysym.isalpha() or keysym.isdigit()):
        main = keysym
    elif keysym.startswith("kp_") and len(keysym) == 4 and keysym[3].isdigit():
        main = keysym[3]
    else:
        # keysym like 'plus', 'minus', 'period' — try char
        char = str(getattr(event, "char", "") or "")
        if char and char.isprintable() and not char.isspace() and len(char) == 1:
            main = char.lower()
        else:
            return None

    try:
        return normalize_hotkey("+".join([*mods, main]))
    except ValueError:
        return None


def is_forbidden_global_hotkey(hotkey: str) -> str | None:
    """Return human-readable reason if hotkey must not be registered globally."""
    try:
        norm = normalize_hotkey(hotkey)
    except ValueError as exc:
        return str(exc)
    if norm in {"esc", "escape"}:
        return "Глобальный Escape крадёт Esc у игр — оставь пустым"
    if norm in {"ctrl+shift+s", "control+shift+s"}:
        return "Ctrl+Shift+S — системный скриншот Windows, выбери другую"
    return None


def _key_down(vk: int) -> bool:
    # High bit set → key is currently down
    return bool(user32.GetAsyncKeyState(vk) & 0x8000)


def _mods_match(mods: int) -> bool:
    want_ctrl = bool(mods & MOD_CONTROL)
    want_shift = bool(mods & MOD_SHIFT)
    want_alt = bool(mods & MOD_ALT)
    want_win = bool(mods & MOD_WIN)

    have_ctrl = _key_down(VK_CONTROL)
    have_shift = _key_down(VK_SHIFT)
    have_alt = _key_down(VK_MENU)
    have_win = _key_down(VK_LWIN) or _key_down(VK_RWIN)

    return (
        have_ctrl == want_ctrl
        and have_shift == want_shift
        and have_alt == want_alt
        and have_win == want_win
    )


@dataclass
class _Binding:
    name: str
    mods: int
    vk: int
    callback: Callable[[], None]
    hotkey_id: int
    registered: bool = False


class GlobalHotkeyService:
    """Background service: RegisterHotKey + GetAsyncKeyState edge polling."""

    def __init__(self, debounce_ms: int = 350) -> None:
        self._bindings: list[_Binding] = []
        self._debounce_s = max(0.05, debounce_ms / 1000.0)
        self._last_fire: dict[int, float] = {}
        self._thread: threading.Thread | None = None
        self._thread_id: int | None = None
        self._stop = threading.Event()
        self._ready = threading.Event()
        self._error: str | None = None
        self._next_id = 1
        self._lock = threading.Lock()

    def add(self, hotkey: str, callback: Callable[[], None]) -> None:
        mods, vk = parse_hotkey(hotkey)
        # Bare Escape must never be a global hotkey — it breaks game menus.
        if vk == VK_ESCAPE and mods == 0:
            log.warning(
                "Refusing global bare Escape hotkey %r (would steal Esc from games)",
                hotkey,
            )
            return
        hid = self._next_id
        self._next_id += 1
        self._bindings.append(
            _Binding(name=hotkey, mods=mods, vk=vk, callback=callback, hotkey_id=hid)
        )

    @property
    def error(self) -> str | None:
        return self._error

    @property
    def is_running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> None:
        if self.is_running:
            return
        self._stop.clear()
        self._ready.clear()
        self._error = None
        self._thread = threading.Thread(
            target=self._run, name="global-hotkeys", daemon=True
        )
        self._thread.start()
        if not self._ready.wait(timeout=4.0):
            self._error = self._error or "Hotkey thread did not become ready"
            raise RuntimeError(self._error)
        if self._error:
            raise RuntimeError(self._error)
        reg = sum(1 for b in self._bindings if b.registered)
        log.info(
            "Hotkeys ready: %s (%d/%d RegisterHotKey OK, poll backup on)",
            ", ".join(b.name for b in self._bindings),
            reg,
            len(self._bindings),
        )

    def stop(self) -> None:
        self._stop.set()
        tid = self._thread_id
        if tid:
            try:
                user32.PostThreadMessageW(tid, WM_QUIT, 0, 0)
            except Exception:  # noqa: BLE001
                pass
        t = self._thread
        if t and t.is_alive():
            t.join(timeout=2.0)
        self._thread = None
        self._thread_id = None

    def _fire(self, binding: _Binding, source: str) -> None:
        now = time.monotonic()
        last = self._last_fire.get(binding.hotkey_id, 0.0)
        if now - last < self._debounce_s:
            return
        self._last_fire[binding.hotkey_id] = now
        log.info("Hotkey fired [%s] via %s", binding.name, source)
        try:
            binding.callback()
        except Exception:  # noqa: BLE001
            log.exception("Hotkey callback error for %s", binding.name)

    def _run(self) -> None:
        try:
            self._thread_id = int(kernel32.GetCurrentThreadId())
            # Force a message queue on this thread
            msg = wintypes.MSG()
            user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 0)

            for b in self._bindings:
                # MOD_NOREPEAT: one event per key-down, not autorepeat
                ok = user32.RegisterHotKey(
                    None, b.hotkey_id, b.mods | MOD_NOREPEAT, b.vk
                )
                b.registered = bool(ok)
                if ok:
                    log.info(
                        "RegisterHotKey OK id=%s %s mods=0x%X vk=0x%X",
                        b.hotkey_id,
                        b.name,
                        b.mods,
                        b.vk,
                    )
                else:
                    err = ctypes.get_last_error()
                    log.warning(
                        "RegisterHotKey FAILED id=%s %s (err=%s) — poll still works",
                        b.hotkey_id,
                        b.name,
                        err,
                    )

            if not any(b.registered for b in self._bindings):
                log.warning(
                    "No RegisterHotKey bindings — relying on GetAsyncKeyState poll only"
                )

            self._ready.set()

            # Poll thread state for edge detection
            was_combo: dict[int, bool] = {b.hotkey_id: False for b in self._bindings}

            while not self._stop.is_set():
                # Drain RegisterHotKey messages without blocking forever
                while user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 1):  # PM_REMOVE
                    if msg.message == WM_QUIT:
                        self._stop.set()
                        break
                    if msg.message == WM_HOTKEY:
                        hid = int(msg.wParam)
                        for b in self._bindings:
                            if b.hotkey_id == hid:
                                self._fire(b, "RegisterHotKey")
                                break
                    else:
                        user32.TranslateMessage(ctypes.byref(msg))
                        user32.DispatchMessageW(ctypes.byref(msg))

                if self._stop.is_set():
                    break

                # Physical-key edge poll (works when games eat hooks)
                for b in self._bindings:
                    down = _mods_match(b.mods) and _key_down(b.vk)
                    prev = was_combo[b.hotkey_id]
                    if down and not prev:
                        self._fire(b, "poll")
                    was_combo[b.hotkey_id] = down

                # 40ms is enough for combo edge detect; lowers idle CPU vs 25ms
                # (RegisterHotKey path is still message-driven and instant)
                time.sleep(0.04)

        except Exception as exc:  # noqa: BLE001
            log.exception("Hotkey thread crashed: %s", exc)
            self._error = str(exc)
            self._ready.set()
        finally:
            for b in self._bindings:
                if b.registered:
                    try:
                        user32.UnregisterHotKey(None, b.hotkey_id)
                    except Exception:  # noqa: BLE001
                        pass
                    b.registered = False
            log.info("Hotkey thread stopped")
