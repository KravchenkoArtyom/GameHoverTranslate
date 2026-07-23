from __future__ import annotations

import ctypes
import logging
from ctypes import wintypes
from dataclasses import dataclass

import mss
from PIL import Image

log = logging.getLogger("ght")


@dataclass
class CaptureResult:
    image: Image.Image
    left: int
    top: int
    width: int
    height: int
    cursor_x: int
    cursor_y: int
    source: str = "mss"  # mss | printwindow | primary | mss-window


def _clamp(value: int, lo: int, hi: int) -> int:
    return max(lo, min(hi, value))


def virtual_screen_bounds() -> tuple[int, int, int, int]:
    """Return (left, top, width, height) of the full virtual desktop."""
    with mss.mss() as sct:
        mon = sct.monitors[0]
        return mon["left"], mon["top"], mon["width"], mon["height"]


def primary_monitor_bounds() -> tuple[int, int, int, int]:
    """Primary monitor (left, top, width, height)."""
    with mss.mss() as sct:
        # monitors[0] = virtual all; monitors[1] = primary
        mon = sct.monitors[1] if len(sct.monitors) > 1 else sct.monitors[0]
        return mon["left"], mon["top"], mon["width"], mon["height"]


def capture_region(left: int, top: int, width: int, height: int) -> CaptureResult:
    """Capture an absolute screen rectangle (virtual-desktop coordinates)."""
    width = max(1, int(width))
    height = max(1, int(height))
    with mss.mss() as sct:
        mon = sct.monitors[0]
        screen_l, screen_t = mon["left"], mon["top"]
        screen_r = screen_l + mon["width"]
        screen_b = screen_t + mon["height"]

        left = _clamp(int(left), screen_l, screen_r - 1)
        top = _clamp(int(top), screen_t, screen_b - 1)
        w = max(1, min(width, screen_r - left))
        h = max(1, min(height, screen_b - top))

        region = {"left": left, "top": top, "width": w, "height": h}
        shot = sct.grab(region)
        img = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")

    return CaptureResult(
        image=img,
        left=left,
        top=top,
        width=w,
        height=h,
        cursor_x=left + w // 2,
        cursor_y=top + h // 2,
        source="mss",
    )


def capture_virtual_screen() -> CaptureResult:
    """Capture the entire virtual desktop (all monitors)."""
    left, top, width, height = virtual_screen_bounds()
    cap = capture_region(left, top, width, height)
    cap.source = "virtual"
    return cap


def capture_primary_monitor() -> CaptureResult:
    left, top, width, height = primary_monitor_bounds()
    cap = capture_region(left, top, width, height)
    cap.source = "primary"
    return cap


def capture_hwnd(hwnd: int) -> CaptureResult | None:
    """Try PrintWindow of a specific HWND (helps some borderless/fullscreen apps)."""
    user32 = ctypes.windll.user32
    gdi32 = ctypes.windll.gdi32

    hwnd = int(hwnd or 0)
    if not hwnd:
        return None

    rect = wintypes.RECT()
    if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
        return None
    left, top = int(rect.left), int(rect.top)
    width = int(rect.right - rect.left)
    height = int(rect.bottom - rect.top)
    if width < 64 or height < 64:
        return None

    hwnd_dc = user32.GetWindowDC(hwnd)
    if not hwnd_dc:
        return None
    mem_dc = gdi32.CreateCompatibleDC(hwnd_dc)
    bmp = gdi32.CreateCompatibleBitmap(hwnd_dc, width, height)
    old = gdi32.SelectObject(mem_dc, bmp)

    # PW_RENDERFULLCONTENT = 2 — better for DWM-composited windows
    PW_RENDERFULLCONTENT = 2
    ok = user32.PrintWindow(hwnd, mem_dc, PW_RENDERFULLCONTENT)
    if not ok:
        ok = user32.PrintWindow(hwnd, mem_dc, 0)

    # Read bits via GetDIBits
    class BITMAPINFOHEADER(ctypes.Structure):
        _fields_ = [
            ("biSize", wintypes.DWORD),
            ("biWidth", wintypes.LONG),
            ("biHeight", wintypes.LONG),
            ("biPlanes", wintypes.WORD),
            ("biBitCount", wintypes.WORD),
            ("biCompression", wintypes.DWORD),
            ("biSizeImage", wintypes.DWORD),
            ("biXPelsPerMeter", wintypes.LONG),
            ("biYPelsPerMeter", wintypes.LONG),
            ("biClrUsed", wintypes.DWORD),
            ("biClrImportant", wintypes.DWORD),
        ]

    class BITMAPINFO(ctypes.Structure):
        _fields_ = [("bmiHeader", BITMAPINFOHEADER), ("bmiColors", wintypes.DWORD * 3)]

    bmi = BITMAPINFO()
    bmi.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
    bmi.bmiHeader.biWidth = width
    bmi.bmiHeader.biHeight = -height  # top-down
    bmi.bmiHeader.biPlanes = 1
    bmi.bmiHeader.biBitCount = 32
    bmi.bmiHeader.biCompression = 0  # BI_RGB

    buf_len = width * height * 4
    buf = (ctypes.c_char * buf_len)()
    lines = gdi32.GetDIBits(mem_dc, bmp, 0, height, buf, ctypes.byref(bmi), 0)

    gdi32.SelectObject(mem_dc, old)
    gdi32.DeleteObject(bmp)
    gdi32.DeleteDC(mem_dc)
    user32.ReleaseDC(hwnd, hwnd_dc)

    if not lines or not ok:
        return None

    img = Image.frombuffer("RGB", (width, height), bytes(buf), "raw", "BGRX", 0, 1).copy()
    # Reject mostly-black captures (common exclusive fullscreen failure)
    sample = img.resize((64, 36))
    extrema = sample.convert("L").getextrema()
    if extrema[1] < 12:
        return None

    return CaptureResult(
        image=img,
        left=left,
        top=top,
        width=width,
        height=height,
        cursor_x=left + width // 2,
        cursor_y=top + height // 2,
        source="printwindow",
    )


def capture_foreground_window() -> CaptureResult | None:
    """Try PrintWindow of the foreground HWND."""
    user32 = ctypes.windll.user32
    hwnd = int(user32.GetForegroundWindow() or 0)
    if not hwnd:
        return None
    return capture_hwnd(hwnd)


def capture_for_auto(*, games_only: bool = True) -> CaptureResult | None:
    """Capture for live auto-overlay: only game-like FG window (no full-desktop fallback).

    Returns None when the foreground is desktop / shell / non-game apps so the
    auto service can idle without OCR-ing Explorer, browsers, etc.
    """
    from src.game_filter import should_auto_translate

    allowed, info, reason = should_auto_translate(games_only=games_only)
    if not allowed or info is None:
        log.debug("auto capture skipped: %s", reason)
        return None

    # Prefer PrintWindow (does not include our overlay)
    pw = capture_hwnd(info.hwnd)
    if pw is not None:
        pw.source = f"printwindow:{info.process_name or info.hwnd}"
        return pw

    # Fallback: mss of THAT window rect only — never the whole primary desktop
    if info.width >= 64 and info.height >= 64:
        try:
            cap = capture_region(info.left, info.top, info.width, info.height)
            cap.source = f"mss-window:{info.process_name or info.hwnd}"
            log.debug(
                "auto capture mss-window %s %dx%d",
                info.process_name,
                info.width,
                info.height,
            )
            return cap
        except Exception as exc:  # noqa: BLE001
            log.debug("auto mss-window failed: %s", exc)
            return None
    return None


def capture_around_cursor(
    cursor_x: int,
    cursor_y: int,
    width: int = 480,
    height: int = 100,
) -> CaptureResult:
    """Capture a rectangle centered on the cursor (clamped to virtual screen)."""
    width = max(1, int(width))
    height = max(1, int(height))
    left = cursor_x - width // 2
    top = cursor_y - height // 2
    return capture_region(left, top, width, height)


def preprocess_for_ocr(image: Image.Image, upscale: float = 2.0) -> Image.Image:
    """Grayscale + auto-invert dark UI + contrast + upscale — helps game fonts."""
    img = image.convert("L")
    # Most game HUDs are light text on dark background — Windows OCR prefers dark-on-light
    hist = img.histogram()
    total = sum(hist) or 1
    avg = sum(i * hist[i] for i in range(256)) / total
    if avg < 128:
        img = img.point(lambda p: 255 - p)
    # Contrast stretch
    pixels = img.point(lambda p: 0 if p < 30 else (255 if p > 210 else int((p - 30) * 255 / 180)))
    if upscale and upscale != 1.0:
        new_size = (max(1, int(pixels.width * upscale)), max(1, int(pixels.height * upscale)))
        pixels = pixels.resize(new_size, Image.Resampling.LANCZOS)
    return pixels.convert("RGB")
