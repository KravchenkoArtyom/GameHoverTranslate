"""Design tokens for Game Hover Translate UI.

Modern dark "ink + mint" palette — high contrast, soft surfaces, one accent.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Theme:
    # Surfaces
    bg: str = "#0c0e14"  # app chrome
    surface: str = "#141822"  # cards
    surface_2: str = "#1a2030"  # inputs / nested
    surface_3: str = "#222a3c"  # hover / elevated
    border: str = "#2a3348"
    border_soft: str = "#1e2638"

    # Text
    text: str = "#e8ecf4"
    text_secondary: str = "#9aa3b5"
    text_muted: str = "#6b7385"
    text_inverse: str = "#0c0e14"

    # Accents
    accent: str = "#5b9dff"  # primary blue
    accent_hover: str = "#7ab0ff"
    accent_dim: str = "#2a4a7a"
    mint: str = "#5ee4a8"  # success / pair / translation
    mint_dim: str = "#1e4a38"
    warn: str = "#ffc857"
    warn_dim: str = "#4a3a18"
    danger: str = "#ff7b72"
    danger_dim: str = "#4a2228"
    purple: str = "#b794f6"
    purple_dim: str = "#3a2a55"

    # Semantic status
    ok: str = "#5ee4a8"
    busy: str = "#ffc857"
    error: str = "#ff7b72"
    info: str = "#5b9dff"

    # Overlay pills (on-screen translation)
    pill_fill: str = "#10141e"
    pill_outline: str = "#3a4560"
    pill_text: str = "#a8f0cc"

    # Typography
    font_ui: str = "Segoe UI"
    font_mono: str = "Consolas"

    # Sizing
    radius_hint: int = 10  # visual only (tk has no CSS radius)
    pad_x: int = 16
    pad_y: int = 8
    card_pad: int = 12
    window_w: int = 520
    window_h: int = 780


T = Theme()


def font(size: int = 10, *, bold: bool = False, mono: bool = False) -> tuple:
    family = T.font_mono if mono else T.font_ui
    if bold:
        return (family, size, "bold")
    return (family, size)
