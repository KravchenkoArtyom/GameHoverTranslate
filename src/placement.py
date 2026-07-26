"""Shared placement modes for translation pills (snip + auto overlay)."""

from __future__ import annotations

# Relative to each source text box
PLACEMENT_ABOVE = "above"
PLACEMENT_BELOW = "below"
PLACEMENT_OVER = "over"
# Fixed screen corners (stacked block)
PLACEMENT_TOP_LEFT = "top_left"
PLACEMENT_TOP_RIGHT = "top_right"
PLACEMENT_BOTTOM_LEFT = "bottom_left"
PLACEMENT_BOTTOM_RIGHT = "bottom_right"

ALL_PLACEMENTS: tuple[str, ...] = (
    PLACEMENT_ABOVE,
    PLACEMENT_BELOW,
    PLACEMENT_OVER,
    PLACEMENT_TOP_LEFT,
    PLACEMENT_TOP_RIGHT,
    PLACEMENT_BOTTOM_LEFT,
    PLACEMENT_BOTTOM_RIGHT,
)

# UI labels (Russian)
PLACEMENT_LABELS: dict[str, str] = {
    PLACEMENT_ABOVE: "Над исходным текстом",
    PLACEMENT_BELOW: "Под исходным текстом",
    PLACEMENT_OVER: "Поверх исходного текста",
    PLACEMENT_TOP_LEFT: "Левый верхний угол экрана",
    PLACEMENT_TOP_RIGHT: "Правый верхний угол экрана",
    PLACEMENT_BOTTOM_LEFT: "Левый нижний угол экрана",
    PLACEMENT_BOTTOM_RIGHT: "Правый нижний угол экрана",
}

DEFAULT_PLACEMENT = PLACEMENT_ABOVE

_CORNER_PLACEMENTS = frozenset(
    {
        PLACEMENT_TOP_LEFT,
        PLACEMENT_TOP_RIGHT,
        PLACEMENT_BOTTOM_LEFT,
        PLACEMENT_BOTTOM_RIGHT,
    }
)

# Extra gap between source box and pill for relative modes
LABEL_GAP = 5
# Screen margin for corner modes
CORNER_MARGIN = 16
# Minimum extra host padding so relative pills are not clipped
HOST_PAD = 48
# Absolute max pad expansion for very long wrapped translations
HOST_PAD_MAX = 220


def normalize_placement(value: str | None) -> str:
    v = (value or DEFAULT_PLACEMENT).strip().lower().replace("-", "_").replace(" ", "_")
    # Accept a few aliases
    aliases = {
        "top": PLACEMENT_ABOVE,
        "bottom": PLACEMENT_BELOW,
        "on": PLACEMENT_OVER,
        "cover": PLACEMENT_OVER,
        "overlay": PLACEMENT_OVER,
        "tl": PLACEMENT_TOP_LEFT,
        "tr": PLACEMENT_TOP_RIGHT,
        "bl": PLACEMENT_BOTTOM_LEFT,
        "br": PLACEMENT_BOTTOM_RIGHT,
        "corner_tl": PLACEMENT_TOP_LEFT,
        "corner_tr": PLACEMENT_TOP_RIGHT,
        "corner_bl": PLACEMENT_BOTTOM_LEFT,
        "corner_br": PLACEMENT_BOTTOM_RIGHT,
    }
    v = aliases.get(v, v)
    if v not in ALL_PLACEMENTS:
        return DEFAULT_PLACEMENT
    return v


def is_corner_placement(placement: str) -> bool:
    return normalize_placement(placement) in _CORNER_PLACEMENTS


def relative_pill_offset(
    placement: str,
    *,
    source_h: int,
    pill_h: int,
    gap: int = LABEL_GAP,
) -> tuple[int, int]:
    """Return (dx, dy) from source top-left to pill top-left (relative modes)."""
    p = normalize_placement(placement)
    if p == PLACEMENT_BELOW:
        return 0, max(0, source_h) + gap
    if p == PLACEMENT_OVER:
        return 0, 0
    # above (default)
    return 0, -(pill_h + gap)


def corner_host_origin(
    placement: str,
    host_w: int,
    host_h: int,
    screen_l: int,
    screen_t: int,
    screen_w: int,
    screen_h: int,
    margin: int = CORNER_MARGIN,
) -> tuple[int, int]:
    """Screen (left, top) for a host window of given size at a screen corner."""
    p = normalize_placement(placement)
    ml = screen_l + margin
    mt = screen_t + margin
    mr = screen_l + screen_w - margin - host_w
    mb = screen_t + screen_h - margin - host_h
    if p == PLACEMENT_TOP_RIGHT:
        return max(ml, mr), mt
    if p == PLACEMENT_BOTTOM_LEFT:
        return ml, max(mt, mb)
    if p == PLACEMENT_BOTTOM_RIGHT:
        return max(ml, mr), max(mt, mb)
    # top_left
    return ml, mt
