from __future__ import annotations

import ctypes
import logging
import threading
from ctypes import wintypes
from dataclasses import dataclass

import mss
from PIL import Image, ImageOps

log = logging.getLogger("ght")

# Reuse mss handles per thread — open/close every grab is expensive
_tls = threading.local()

# LUT for contrast stretch (avoid per-pixel Python lambda)
_CONTRAST_TABLE = [
    0 if p < 30 else (255 if p > 210 else int((p - 30) * 255 / 180)) for p in range(256)
]


def _mss() -> mss.mss:
    sct = getattr(_tls, "sct", None)
    if sct is None:
        sct = mss.mss()
        _tls.sct = sct
    return sct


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
    mon = _mss().monitors[0]
    return mon["left"], mon["top"], mon["width"], mon["height"]


def primary_monitor_bounds() -> tuple[int, int, int, int]:
    """Primary monitor (left, top, width, height)."""
    sct = _mss()
    # monitors[0] = virtual all; monitors[1] = primary
    mon = sct.monitors[1] if len(sct.monitors) > 1 else sct.monitors[0]
    return mon["left"], mon["top"], mon["width"], mon["height"]


def capture_region(left: int, top: int, width: int, height: int) -> CaptureResult:
    """Capture an absolute screen rectangle (virtual-desktop coordinates)."""
    width = max(1, int(width))
    height = max(1, int(height))
    sct = _mss()
    mon = sct.monitors[0]
    screen_l, screen_t = mon["left"], mon["top"]
    screen_r = screen_l + mon["width"]
    screen_b = screen_t + mon["height"]

    left = _clamp(int(left), screen_l, screen_r - 1)
    top = _clamp(int(top), screen_t, screen_b - 1)
    w = max(1, min(width, screen_r - left))
    h = max(1, min(height, screen_b - top))

    region = {"left": left, "top": top, "width": w, "height": h}
    try:
        shot = sct.grab(region)
        img = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
    except Exception as exc:
        log.warning("mss.grab failed for region %s: %s; using fallback image", region, exc)
        img = Image.new("RGB", (w, h), (20, 20, 20))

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

    # One copy from GDI buffer into a durable PIL image
    raw = bytes(buf)
    img = Image.frombytes("RGB", (width, height), raw, "raw", "BGRX")
    # Reject mostly-black captures (common exclusive fullscreen failure)
    sample = img.resize((48, 27), Image.Resampling.BILINEAR).convert("L")
    if sample.getextrema()[1] < 12:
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


def capture_for_auto(
    *,
    games_only: bool = True,
    info: object | None = None,
) -> CaptureResult | None:
    """Capture for live auto-overlay: only game-like FG window (no full-desktop fallback).

    Returns None when the foreground is desktop / shell / non-game apps so the
    auto service can idle without OCR-ing Explorer, browsers, etc.

    Pass ``info`` (ForegroundInfo) from a prior should_auto_translate() to avoid
    a second FG/process lookup in the auto tick hot path.
    """
    from src.game_filter import ForegroundInfo, should_auto_translate

    if info is None:
        allowed, info, reason = should_auto_translate(games_only=games_only)
        if not allowed or info is None:
            log.debug("auto capture skipped: %s", reason)
            return None
    elif not isinstance(info, ForegroundInfo):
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


def _crop_capture_to_region(
    cap: CaptureResult, left: int, top: int, width: int, height: int
) -> CaptureResult | None:
    """Crop a window/screen capture to an absolute screen rectangle."""
    width = max(1, int(width))
    height = max(1, int(height))
    # Intersection of requested region with captured bitmap in screen coords
    src_l, src_t = cap.left, cap.top
    src_r, src_b = src_l + cap.width, src_t + cap.height
    cl = max(left, src_l)
    ct = max(top, src_t)
    cr = min(left + width, src_r)
    cb = min(top + height, src_b)
    if cr - cl < 4 or cb - ct < 4:
        return None
    x0 = cl - src_l
    y0 = ct - src_t
    x1 = cr - src_l
    y1 = cb - src_t
    try:
        cropped = cap.image.crop((x0, y0, x1, y1))
    except Exception:  # noqa: BLE001
        return None
    return CaptureResult(
        image=cropped,
        left=cl,
        top=ct,
        width=cr - cl,
        height=cb - ct,
        cursor_x=cl + (cr - cl) // 2,
        cursor_y=ct + (cb - ct) // 2,
        source=f"{cap.source}-crop",
    )


def capture_region_no_overlay(
    left: int,
    top: int,
    width: int,
    height: int,
    *,
    exclude_hwnds: set[int] | None = None,
) -> CaptureResult | None:
    """Capture a screen rect without our own overlays when possible.

    Prefers PrintWindow of the foreground / window under the point (does not
    include topmost chromakey overlays). Returns None if only mss would work —
    caller may hide overlays and fall back to capture_region.
    """
    user32 = ctypes.windll.user32
    exclude = exclude_hwnds or set()
    cx = int(left + max(1, width) // 2)
    cy = int(top + max(1, height) // 2)

    candidates: list[int] = []
    fg = int(user32.GetForegroundWindow() or 0)
    if fg and fg not in exclude:
        candidates.append(fg)

    # Window under centre — may be our overlay; skip excluded HWNDs / walk parent
    try:
        pt = wintypes.POINT(cx, cy)
        hit = int(user32.WindowFromPoint(pt) or 0)
    except Exception:  # noqa: BLE001
        hit = 0
    if hit:
        # Climb to root
        try:
            GA_ROOT = 2
            root = int(user32.GetAncestor(hit, GA_ROOT) or hit)
        except Exception:  # noqa: BLE001
            root = hit
            parent = int(user32.GetParent(hit) or 0)
            while parent:
                root = parent
                parent = int(user32.GetParent(root) or 0)
        if root and root not in exclude and root not in candidates:
            candidates.append(root)

    for hwnd in candidates:
        if hwnd in exclude:
            continue
        pw = capture_hwnd(hwnd)
        if pw is None:
            continue
        cropped = _crop_capture_to_region(pw, left, top, width, height)
        if cropped is not None:
            return cropped
    return None


def preprocess_for_ocr(image: Image.Image, upscale: float = 2.0) -> Image.Image:
    """Grayscale + auto-invert dark UI + contrast + upscale — helps game fonts.

    Uses histogram LUT / invert instead of per-pixel Python lambdas.
    Large frames (auto mode) use BILINEAR upscale to cut CPU.
    """
    img = image.convert("L")
    # Decide invert from a small sample on large frames (full hist is costly)
    if img.width * img.height > 350_000:
        probe = img.resize((64, 36), Image.Resampling.BILINEAR)
        hist = probe.histogram()
    else:
        hist = img.histogram()
    total = sum(hist) or 1
    avg = sum(i * hist[i] for i in range(256)) / total
    # Most game HUDs are light text on dark — Windows OCR prefers dark-on-light
    if avg < 128:
        img = ImageOps.invert(img)
    img = img.point(_CONTRAST_TABLE)
    if upscale and abs(float(upscale) - 1.0) > 1e-3:
        new_size = (
            max(1, int(img.width * upscale)),
            max(1, int(img.height * upscale)),
        )
        # Quality for snips; speed for big auto frames
        resample = (
            Image.Resampling.LANCZOS
            if img.width * img.height < 400_000
            else Image.Resampling.BILINEAR
        )
        img = img.resize(new_size, resample)
    return img.convert("RGB")
