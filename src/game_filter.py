"""Decide whether the foreground window is a game-like target for auto-translate.

Auto-OCR must not run on the desktop, Explorer, browsers, IDEs, etc.
Manual snip / under-cursor modes stay unrestricted.
"""

from __future__ import annotations

import ctypes
import logging
import os
import sys
import time
from ctypes import wintypes
from dataclasses import dataclass

log = logging.getLogger("ght")

# Short-lived FG decision cache (auto tick + capture share this)
_FG_CACHE_TTL = 0.18
_fg_cache_at = 0.0
_fg_cache_hwnd: int = 0
_fg_cache_games_only: bool | None = None
_fg_cache_val: tuple[bool, object | None, str] | None = None

# Window classes that are never a game
_SHELL_CLASSES = frozenset(
    {
        "progman",
        "workerw",
        "shell_traywnd",
        "shell_secondarytraywnd",
        "dv2controlhost",
        "multitaskingviewframe",
        "notifyiconoverflowwindow",
        "windows.ui.core.corewindow",  # Start/Search UWP chrome
        "foregroundstaging",
        "tooltips_class32",
        "#32769",  # desktop window
    }
)

# Always block — OS shell / own process
_SHELL_PROCESSES = frozenset(
    {
        "explorer.exe",
        "searchhost.exe",
        "startmenuexperiencehost.exe",
        "shellexperiencehost.exe",
        "textinputhost.exe",
        "runtimebroker.exe",
        "sihost.exe",
        "dwm.exe",
        "csrss.exe",
        "winlogon.exe",
        "logonui.exe",
        "lockapp.exe",
        "systemsettings.exe",
        "applicationframehost.exe",
        "taskmgr.exe",
        "securityhealthsystray.exe",
        "widgetservice.exe",
        "widgets.exe",
        "phoneexperiencehost.exe",
        "crossdeviceexperiencehost.exe",
        "searchapp.exe",
        "gamebar.exe",
        "gamebarftserver.exe",
        "gamingservices.exe",
        "gamingservicesnet.exe",
        "nvidia share.exe",
        "nvcontainer.exe",
        "radeonsoftware.exe",
        "amddvr.exe",
    }
)

_OWN_PROCESSES = frozenset(
    {
        "gamehovertranslate.exe",
        "python.exe",
        "pythonw.exe",
        "py.exe",
    }
)

# Common non-game desktop apps (blocked when games_only)
_DESKTOP_APP_PROCESSES = frozenset(
    {
        # Browsers
        "chrome.exe",
        "msedge.exe",
        "msedgewebview2.exe",
        "firefox.exe",
        "opera.exe",
        "operagx.exe",
        "brave.exe",
        "vivaldi.exe",
        "waterfox.exe",
        "iexplore.exe",
        # Editors / IDEs
        "code.exe",
        "code - insiders.exe",
        "cursor.exe",
        "devenv.exe",
        "notepad.exe",
        "notepad++.exe",
        "sublime_text.exe",
        "rider64.exe",
        "pycharm64.exe",
        "webstorm64.exe",
        "idea64.exe",
        "goland64.exe",
        "clion64.exe",
        "studio64.exe",
        "atom.exe",
        # Office / mail
        "winword.exe",
        "excel.exe",
        "powerpnt.exe",
        "outlook.exe",
        "onenote.exe",
        "teams.exe",
        "ms-teams.exe",
        # Chat / media (not games)
        "slack.exe",
        "telegram.exe",
        "telegramdesktop.exe",
        "discord.exe",
        "spotify.exe",
        "zoom.exe",
        "skype.exe",
        "whatsapp.exe",
        "signal.exe",
        # Shells
        "windowsterminal.exe",
        "cmd.exe",
        "powershell.exe",
        "pwsh.exe",
        "conhost.exe",
        "windowspowershell\\v1.0\\powershell.exe",
        # Launchers themselves (not the game process)
        "steam.exe",
        "steamwebhelper.exe",
        "steamservice.exe",
        "epicgameslauncher.exe",
        "epicwebhelper.exe",
        "origin.exe",
        "eadesktop.exe",
        "eacore.exe",
        "gog galaxy.exe",
        "galaxyclient.exe",
        "battle.net.exe",
        "agent.exe",
        "upc.exe",  # Ubisoft Connect
        "ubisoftconnect.exe",
        "riotclientservices.exe",
        "riotclientux.exe",
        "legacygamedownloader.exe",
        # File managers / utils
        "totalcmd64.exe",
        "totalcmd.exe",
        "everything.exe",
        "7zg.exe",
        "winrar.exe",
        "calc.exe",
        "calculatorapp.exe",
        "mspaint.exe",
        "snippingtool.exe",
        "screenclippinghost.exe",
        "photos.exe",
        "video.ui.exe",
        "music.ui.exe",
        "paintstudio.view.exe",
        "yourphone.exe",
        "microsoft.photos.exe",
    }
)

# Strong positive class hints (engines)
_GAME_CLASS_HINTS = frozenset(
    {
        "unitywndclass",
        "unrealwindow",
        "valve001",
        "sdl_app",
        "glfw30",
        "tgameenginewindow",
        "cryengine",
        "r6game",
        "guerrilla",
        "hw3dclass",
    }
)

# Path fragments that almost always mean a shipped game binary
_GAME_PATH_MARKERS = (
    "\\steamapps\\common\\",
    "\\steamapps\\workshop\\",
    "\\epic games\\",
    "\\epicgames\\",
    "\\gog galaxy\\games\\",
    "\\gog games\\",
    "\\xboxgames\\",
    "\\microsoft games\\",
    "\\ubisoft game launcher\\games\\",
    "\\ubisoft\\",
    "\\ea games\\",
    "\\electronic arts\\",
    "\\origin games\\",
    "\\battle.net\\",
    "\\riot games\\",
    "\\rockstar games\\",
    "\\bethesda.net launcher\\games\\",
    "\\itch\\apps\\",
    "\\games\\",
)


@dataclass(frozen=True)
class ForegroundInfo:
    hwnd: int
    pid: int
    process_name: str  # lower-case basename, e.g. "game.exe"
    process_path: str  # lower-case full path
    class_name: str  # lower-case
    title: str
    left: int
    top: int
    width: int
    height: int


def _user32():
    return ctypes.windll.user32


def _kernel32():
    return ctypes.windll.kernel32


def get_foreground_info() -> ForegroundInfo | None:
    """Read HWND, process, class, title and rect of the foreground window."""
    user32 = _user32()
    hwnd = int(user32.GetForegroundWindow() or 0)
    if not hwnd:
        return None

    rect = wintypes.RECT()
    if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
        return None
    left, top = int(rect.left), int(rect.top)
    width = int(rect.right - rect.left)
    height = int(rect.bottom - rect.top)
    if width <= 0 or height <= 0:
        return None

    # Class name
    buf = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(hwnd, buf, 256)
    class_name = (buf.value or "").strip().lower()

    # Title
    tbuf = ctypes.create_unicode_buffer(512)
    user32.GetWindowTextW(hwnd, tbuf, 512)
    title = (tbuf.value or "").strip()

    # PID → path
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    process_path, process_name = _process_path_and_name(int(pid.value))

    return ForegroundInfo(
        hwnd=hwnd,
        pid=int(pid.value),
        process_name=process_name,
        process_path=process_path,
        class_name=class_name,
        title=title,
        left=left,
        top=top,
        width=width,
        height=height,
    )


def _process_path_and_name(pid: int) -> tuple[str, str]:
    if pid <= 0:
        return "", ""
    kernel32 = _kernel32()
    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return "", ""
    try:
        size = wintypes.DWORD(1024)
        buf = ctypes.create_unicode_buffer(size.value)
        # QueryFullProcessImageNameW
        QueryFullProcessImageNameW = getattr(kernel32, "QueryFullProcessImageNameW", None)
        if QueryFullProcessImageNameW is None:
            return "", ""
        ok = QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size))
        if not ok:
            return "", ""
        path = (buf.value or "").strip().lower().replace("/", "\\")
        name = os.path.basename(path)
        return path, name
    finally:
        kernel32.CloseHandle(handle)


def _own_pid() -> int:
    try:
        return int(os.getpid())
    except Exception:  # noqa: BLE001
        return 0


def _window_coverage(info: ForegroundInfo) -> float:
    """Largest fraction of any physical monitor covered by the window (0..1)."""
    try:
        from src.capture import _mss

        best = 0.0
        sct = _mss()
        # monitors[0] is virtual all; 1..n are physical
        mons = sct.monitors[1:] if len(sct.monitors) > 1 else sct.monitors
        for mon in mons:
            mw = max(1, int(mon["width"]))
            mh = max(1, int(mon["height"]))
            mon_area = mw * mh
            ml, mt = int(mon["left"]), int(mon["top"])
            mr, mb = ml + mw, mt + mh
            il = max(info.left, ml)
            it = max(info.top, mt)
            ir = min(info.left + info.width, mr)
            ib = min(info.top + info.height, mb)
            if ir <= il or ib <= it:
                continue
            inter = (ir - il) * (ib - it)
            best = max(best, inter / mon_area)
        return best
    except Exception as exc:  # noqa: BLE001
        log.debug("coverage calc failed: %s", exc)
        user32 = _user32()
        sw = int(user32.GetSystemMetrics(0) or 1920)  # SM_CXSCREEN
        sh = int(user32.GetSystemMetrics(1) or 1080)
        return (info.width * info.height) / max(1, sw * sh)


def _path_looks_like_game(path: str) -> bool:
    if not path:
        return False
    p = path.lower().replace("/", "\\")
    return any(m in p for m in _GAME_PATH_MARKERS)


def is_game_like(
    info: ForegroundInfo | None,
    *,
    games_only: bool = True,
    min_coverage: float = 0.28,
    min_width: int = 640,
    min_height: int = 400,
) -> bool:
    """Return True if auto-translate may OCR this foreground window."""
    if info is None:
        return False

    # Never target ourselves
    if info.pid and info.pid == _own_pid():
        return False
    name = (info.process_name or "").lower()
    if name in _OWN_PROCESSES:
        return False
    try:
        own = os.path.basename(sys.executable).lower()
        if own and name == own:
            return False
    except Exception:  # noqa: BLE001
        pass

    cls = (info.class_name or "").lower()
    if cls in _SHELL_CLASSES:
        return False

    if name in _SHELL_PROCESSES:
        return False

    if not games_only:
        # Still skip shell/own; allow everything else
        return info.width >= 64 and info.height >= 64

    # Positive: known engine window class
    if cls in _GAME_CLASS_HINTS:
        return info.width >= 200 and info.height >= 150

    # Positive: installed under a game library path
    if _path_looks_like_game(info.process_path):
        # Even small launcher-child tools under steamapps are rare; require size
        if info.width >= 400 and info.height >= 300:
            return True

    # Block everyday desktop software
    if name in _DESKTOP_APP_PROCESSES:
        return False

    # Unknown process: require a reasonably large game-sized window.
    # Absolute size catches windowed games on ultrawide monitors where
    # coverage fraction of the whole display is low.
    if info.width < min_width or info.height < min_height:
        return False
    cov = _window_coverage(info)
    if cov >= min_coverage:
        return True
    # Secondary: solid absolute size even if fraction of monitor is small
    if info.width >= 1024 and info.height >= 576 and cov >= 0.12:
        return True
    return False


def should_auto_translate(*, games_only: bool = True) -> tuple[bool, ForegroundInfo | None, str]:
    """
    High-level gate for auto tick.

    Returns (allowed, info, reason).
    reason is a short status fragment for UI/logs.
    """
    global _fg_cache_at, _fg_cache_hwnd, _fg_cache_games_only, _fg_cache_val

    # Fast path: same FG hwnd + policy within TTL (avoids process path + coverage)
    user32 = _user32()
    hwnd_now = int(user32.GetForegroundWindow() or 0)
    now = time.monotonic()
    if (
        _fg_cache_val is not None
        and _fg_cache_games_only is not None
        and _fg_cache_games_only == bool(games_only)
        and hwnd_now
        and hwnd_now == _fg_cache_hwnd
        and (now - _fg_cache_at) < _FG_CACHE_TTL
    ):
        allowed, info, reason = _fg_cache_val
        return allowed, info if isinstance(info, ForegroundInfo) else None, reason

    info = get_foreground_info()
    if info is None:
        result: tuple[bool, ForegroundInfo | None, str] = (
            False,
            None,
            "нет foreground-окна",
        )
    elif is_game_like(info, games_only=games_only):
        label = info.process_name or f"hwnd={info.hwnd}"
        result = (True, info, f"игра: {label}")
    elif not games_only:
        result = (True, info, info.process_name or "window")
    else:
        # Friendly reason for status line
        name = info.process_name or info.class_name or "окно"
        if (info.class_name or "") in _SHELL_CLASSES or name == "explorer.exe":
            result = (False, info, "рабочий стол / проводник")
        elif name in _DESKTOP_APP_PROCESSES:
            result = (False, info, f"не игра: {name}")
        elif name in _SHELL_PROCESSES or name in _OWN_PROCESSES:
            result = (False, info, f"системное: {name}")
        else:
            result = (False, info, f"не игра: {name} ({info.width}x{info.height})")

    _fg_cache_at = now
    _fg_cache_hwnd = int(info.hwnd) if info is not None else hwnd_now
    _fg_cache_games_only = bool(games_only)
    _fg_cache_val = result
    return result


# Pure helpers for tests (no Win32)
def process_is_blocked(process_name: str, *, games_only: bool = True) -> bool:
    n = (process_name or "").lower().strip()
    if n in _SHELL_PROCESSES or n in _OWN_PROCESSES:
        return True
    if games_only and n in _DESKTOP_APP_PROCESSES:
        return True
    return False


def path_is_game_install(path: str) -> bool:
    return _path_looks_like_game(path)


def class_is_shell(class_name: str) -> bool:
    return (class_name or "").lower().strip() in _SHELL_CLASSES


def class_is_game_engine(class_name: str) -> bool:
    return (class_name or "").lower().strip() in _GAME_CLASS_HINTS
