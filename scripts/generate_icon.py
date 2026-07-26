"""Generate multi-resolution Windows ICO for Game Hover Translate.

Writes:
  assets/icon.ico          — true multi-size ICO (16..256)
  assets/icon_256.png      — master PNG
  assets/icon_preview.png  — 64px preview

Usage:
  .venv\\Scripts\\python.exe scripts\\generate_icon.py
  .venv\\Scripts\\python.exe scripts\\generate_icon.py path\\to\\master.png
"""

from __future__ import annotations

import io
import struct
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

ROOT = Path(__file__).resolve().parent.parent
ASSETS = ROOT / "assets"
SIZES = (16, 20, 24, 32, 40, 48, 64, 128, 256)


def _lerp(a: float, b: float, t: float) -> float:
    return a + (b - a) * t


def _rounded_mask(size: int, radius: float) -> Image.Image:
    mask = Image.new("L", (size, size), 0)
    d = ImageDraw.Draw(mask)
    d.rounded_rectangle([0, 0, size - 1, size - 1], radius=radius, fill=255)
    return mask


def _vertical_gradient(
    size: int,
    top: tuple[int, int, int],
    bottom: tuple[int, int, int],
) -> Image.Image:
    img = Image.new("RGB", (size, size))
    px = img.load()
    assert px is not None
    for y in range(size):
        t = y / max(1, size - 1)
        color = (
            int(_lerp(top[0], bottom[0], t)),
            int(_lerp(top[1], bottom[1], t)),
            int(_lerp(top[2], bottom[2], t)),
        )
        for x in range(size):
            px[x, y] = color
    return img


def _font(size: int) -> ImageFont.ImageFont:
    for path in (
        r"C:\Windows\Fonts\segoeuib.ttf",
        r"C:\Windows\Fonts\arialbd.ttf",
        r"C:\Windows\Fonts\calibrib.ttf",
    ):
        try:
            return ImageFont.truetype(path, size=size)
        except OSError:
            continue
    return ImageFont.load_default()


def draw_icon(size: int = 256) -> Image.Image:
    """Crisp geometric brand: A↔Я pill + hover cursor on dark navy tile."""
    s = size
    base = _vertical_gradient(s, (30, 44, 78), (14, 18, 36))
    mask = _rounded_mask(s, radius=s * 0.22)
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    img.paste(base, (0, 0), mask)
    d = ImageDraw.Draw(img)

    rim = max(1, s // 48)
    d.rounded_rectangle(
        [rim, rim, s - 1 - rim, s - 1 - rim],
        radius=s * 0.22,
        outline=(110, 165, 255, 100),
        width=max(1, s // 42),
    )

    # Translation pill
    m = int(s * 0.13)
    pill = [m, int(s * 0.20), s - m, int(s * 0.56)]
    d.rounded_rectangle(
        pill,
        radius=s * 0.11,
        fill=(40, 96, 80, 255),
        outline=(150, 245, 195, 240),
        width=max(1, s // 42),
    )

    font = _font(max(9, int(s * 0.20)))
    mid = s / 2

    def center_text(text: str, cx: float, cy: float, fill: tuple[int, int, int, int]) -> None:
        bbox = d.textbbox((0, 0), text, font=font)
        tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
        d.text((cx - tw / 2 - bbox[0], cy - th / 2 - bbox[1]), text, font=font, fill=fill)

    center_text("A", s * 0.32, s * 0.38, (235, 245, 255, 255))
    center_text("Я", s * 0.68, s * 0.38, (175, 245, 200, 255))
    if s >= 40:
        d.line(
            [(mid, s * 0.28), (mid, s * 0.48)],
            fill=(180, 250, 210, 140),
            width=max(1, s // 64),
        )

    # Cursor
    cx, cy = int(s * 0.56), int(s * 0.50)
    sc = s / 256.0

    def P(x: float, y: float) -> tuple[float, float]:
        return (cx + x * sc, cy + y * sc)

    shadow = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    sd = ImageDraw.Draw(shadow)
    shadow_pts = [P(5, 8), P(5, 94), P(29, 74), P(45, 110), P(61, 102), P(43, 64), P(74, 64)]
    sd.polygon(shadow_pts, fill=(0, 0, 0, 100))
    shadow = shadow.filter(ImageFilter.GaussianBlur(radius=max(1, s // 56)))
    img = Image.alpha_composite(img, shadow)
    d = ImageDraw.Draw(img)

    cursor = [P(0, 0), P(0, 90), P(24, 70), P(40, 106), P(56, 98), P(38, 60), P(70, 60)]
    d.polygon(cursor, fill=(248, 252, 255, 255), outline=(25, 45, 85, 255))

    out = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    out.paste(img, (0, 0), mask)
    return out


def draw_icon_small(size: int) -> Image.Image:
    """Simplified mark for 16–24 px."""
    s = size
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([0, 0, s - 1, s - 1], radius=max(2, s // 4), fill=(20, 30, 56, 255))
    m = max(1, s // 7)
    d.rounded_rectangle(
        [m, max(1, m - 1), s - 1 - m, s // 2 + 1],
        radius=max(1, s // 5),
        fill=(42, 110, 88, 255),
    )
    # A / Я as two bright blocks
    bw = max(1, s // 6)
    bh = max(2, s // 4)
    y0 = max(1, s // 5)
    d.rectangle([s // 4 - bw // 2, y0, s // 4 + bw // 2, y0 + bh], fill=(235, 245, 255, 255))
    d.rectangle(
        [3 * s // 4 - bw // 2, y0, 3 * s // 4 + bw // 2, y0 + bh],
        fill=(160, 240, 190, 255),
    )
    # cursor wedge
    d.polygon([(s // 2 - 1, s // 2), (s // 2 - 1, s - 2), (s - 2, int(s * 0.62))], fill=(245, 250, 255, 255))
    return img


def _png_bytes(im: Image.Image) -> bytes:
    buf = io.BytesIO()
    im.save(buf, format="PNG")
    return buf.getvalue()


def write_multi_size_ico(path: Path, images: dict[int, Image.Image]) -> None:
    """Write a real multi-entry ICO (PNG-compressed frames — Vista+)."""
    # ICO header + directory + PNG blobs
    sizes = sorted(images.keys())
    count = len(sizes)
    # offset after header(6) + directory(16 * count)
    offset = 6 + 16 * count
    entries: list[tuple[int, int, int, bytes]] = []  # w, h, offset, data
    blobs: list[bytes] = []
    for sz in sizes:
        im = images[sz].convert("RGBA")
        if im.size != (sz, sz):
            im = im.resize((sz, sz), Image.Resampling.LANCZOS)
        data = _png_bytes(im)
        entries.append((sz, sz, offset, data))
        blobs.append(data)
        offset += len(data)

    with path.open("wb") as f:
        f.write(struct.pack("<HHH", 0, 1, count))  # reserved, type=icon, count
        for w, h, off, data in entries:
            # width/height: 0 means 256
            wb = 0 if w >= 256 else w
            hb = 0 if h >= 256 else h
            f.write(struct.pack("<BBBBHHII", wb, hb, 0, 0, 1, 32, len(data), off))
        for data in blobs:
            f.write(data)


def frames_from_master(master: Image.Image) -> dict[int, Image.Image]:
    """Downscale AI / photo master for every ICO size (keep brand mark consistent)."""
    master = master.convert("RGBA").resize((256, 256), Image.Resampling.LANCZOS)
    # Soft rounded mask so tray/taskbar gets clean corners even if source is square photo
    mask = _rounded_mask(256, radius=256 * 0.22)
    rounded = Image.new("RGBA", (256, 256), (0, 0, 0, 0))
    rounded.paste(master, (0, 0), mask)
    master = rounded

    out: dict[int, Image.Image] = {}
    for sz in SIZES:
        if sz == 256:
            out[sz] = master
        else:
            # Slight oversample then downscale for mid sizes
            src = master if sz >= 48 else master.resize((512, 512), Image.Resampling.LANCZOS)
            out[sz] = src.resize((sz, sz), Image.Resampling.LANCZOS)
    return out


def pure_geometric_frames() -> dict[int, Image.Image]:
    master = draw_icon(512).resize((256, 256), Image.Resampling.LANCZOS)
    out: dict[int, Image.Image] = {}
    for sz in SIZES:
        if sz <= 24:
            out[sz] = draw_icon_small(sz)
        elif sz == 256:
            out[sz] = master
        else:
            out[sz] = draw_icon(sz * 2).resize((sz, sz), Image.Resampling.LANCZOS)
    return out


def list_ico_sizes(path: Path) -> list[tuple[int, int]]:
    data = path.read_bytes()
    if len(data) < 6:
        return []
    _res, typ, count = struct.unpack_from("<HHH", data, 0)
    if typ != 1:
        return []
    sizes: list[tuple[int, int]] = []
    for i in range(count):
        entry = 6 + i * 16
        w, h = data[entry], data[entry + 1]
        sizes.append((256 if w == 0 else w, 256 if h == 0 else h))
    return sizes


def main(argv: list[str]) -> int:
    ASSETS.mkdir(parents=True, exist_ok=True)

    if len(argv) > 1 and Path(argv[1]).exists():
        master = Image.open(argv[1]).convert("RGBA")
        # Round AI master to app-icon shape with navy border already in image
        frames = frames_from_master(master)
        print(f"Hybrid master from {argv[1]}")
    else:
        frames = pure_geometric_frames()
        print("Geometric master")

    frames[256].save(ASSETS / "icon_256.png")
    frames[64].save(ASSETS / "icon_preview.png")

    ico_path = ASSETS / "icon.ico"
    write_multi_size_ico(ico_path, frames)
    sizes = list_ico_sizes(ico_path)
    print(f"Wrote {ico_path} ({ico_path.stat().st_size} bytes)")
    print(f"Embedded sizes: {sizes}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
