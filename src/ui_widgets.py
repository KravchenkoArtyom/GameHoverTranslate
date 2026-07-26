"""Reusable tkinter widgets with hover states and consistent theming."""

from __future__ import annotations

import tkinter as tk
from collections.abc import Callable
from tkinter import ttk

from src.theme import T, font


def apply_ttk_styles(root: tk.Misc) -> None:
    """Configure clam theme comboboxes to match the dark surface."""
    style = ttk.Style(root)
    try:
        style.theme_use("clam")
    except tk.TclError:
        pass

    style.configure(
        "GHT.TCombobox",
        fieldbackground=T.surface_2,
        background=T.surface_2,
        foreground=T.text,
        arrowcolor=T.accent,
        bordercolor=T.border,
        lightcolor=T.surface_2,
        darkcolor=T.surface_2,
        insertcolor=T.text,
        selectbackground=T.accent_dim,
        selectforeground=T.text,
        padding=6,
    )
    style.map(
        "GHT.TCombobox",
        fieldbackground=[("readonly", T.surface_2), ("disabled", T.surface)],
        foreground=[("readonly", T.text), ("disabled", T.text_muted)],
        selectbackground=[("readonly", T.accent_dim)],
        selectforeground=[("readonly", T.text)],
        background=[("active", T.surface_3)],
        arrowcolor=[("active", T.accent_hover)],
    )
    # Dropdown list (Windows)
    try:
        root.option_add("*TCombobox*Listbox.background", T.surface_2)
        root.option_add("*TCombobox*Listbox.foreground", T.text)
        root.option_add("*TCombobox*Listbox.selectBackground", T.accent_dim)
        root.option_add("*TCombobox*Listbox.selectForeground", T.text)
        root.option_add("*TCombobox*Listbox.font", font(10))
    except tk.TclError:
        pass


class Card(tk.Frame):
    """Elevated content block with optional title."""

    def __init__(
        self,
        parent: tk.Misc,
        title: str = "",
        subtitle: str = "",
        **kwargs,
    ) -> None:
        kwargs.setdefault("bg", T.surface)
        kwargs.setdefault("highlightbackground", T.border)
        kwargs.setdefault("highlightthickness", 1)
        kwargs.setdefault("bd", 0)
        super().__init__(parent, **kwargs)

        inner = tk.Frame(self, bg=T.surface)
        inner.pack(fill="both", expand=True, padx=T.card_pad, pady=T.card_pad)
        self.body = inner

        if title:
            head = tk.Frame(inner, bg=T.surface)
            head.pack(fill="x", pady=(0, 8))
            tk.Label(
                head,
                text=title,
                bg=T.surface,
                fg=T.text,
                font=font(11, bold=True),
                anchor="w",
            ).pack(side="left")
            if subtitle:
                tk.Label(
                    head,
                    text=subtitle,
                    bg=T.surface,
                    fg=T.text_muted,
                    font=font(9),
                    anchor="e",
                ).pack(side="right")


class PillButton(tk.Label):
    """Flat button with hover — implemented as Label for reliable flat look."""

    def __init__(
        self,
        parent: tk.Misc,
        text: str,
        command: Callable[[], None] | None = None,
        *,
        bg: str = T.surface_2,
        fg: str = T.text,
        hover_bg: str | None = None,
        hover_fg: str | None = None,
        padx: int = 12,
        pady: int = 8,
        bold: bool = False,
        size: int = 9,
        **kwargs,
    ) -> None:
        self._bg = bg
        self._fg = fg
        self._hover_bg = hover_bg or T.surface_3
        self._hover_fg = hover_fg or fg
        self._command = command
        self._enabled = True
        super().__init__(
            parent,
            text=text,
            bg=bg,
            fg=fg,
            font=font(size, bold=bold),
            padx=padx,
            pady=pady,
            cursor="hand2",
            **kwargs,
        )
        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)
        self.bind("<Button-1>", self._on_click)

    def _on_enter(self, _e: object | None = None) -> None:
        if not self._enabled:
            return
        try:
            self.configure(bg=self._hover_bg, fg=self._hover_fg)
        except tk.TclError:
            pass

    def _on_leave(self, _e: object | None = None) -> None:
        if not self._enabled:
            return
        try:
            self.configure(bg=self._bg, fg=self._fg)
        except tk.TclError:
            pass

    def _on_click(self, _e: object | None = None) -> None:
        if self._enabled and self._command:
            self._command()

    def set_text(self, text: str) -> None:
        self.configure(text=text)

    def set_enabled(self, enabled: bool) -> None:
        self._enabled = enabled
        try:
            self.configure(
                cursor="hand2" if enabled else "arrow",
                fg=self._fg if enabled else T.text_muted,
                bg=self._bg if enabled else T.surface,
            )
        except tk.TclError:
            pass


class AccentButton(PillButton):
    def __init__(
        self,
        parent: tk.Misc,
        text: str,
        command: Callable[[], None] | None = None,
        **kwargs,
    ) -> None:
        kwargs.setdefault("bg", T.accent_dim)
        kwargs.setdefault("fg", T.text)
        kwargs.setdefault("hover_bg", T.accent)
        kwargs.setdefault("hover_fg", T.text_inverse)
        kwargs.setdefault("bold", True)
        super().__init__(parent, text, command, **kwargs)


class GhostButton(PillButton):
    def __init__(
        self,
        parent: tk.Misc,
        text: str,
        command: Callable[[], None] | None = None,
        **kwargs,
    ) -> None:
        kwargs.setdefault("bg", T.surface_2)
        kwargs.setdefault("fg", T.text_secondary)
        kwargs.setdefault("hover_bg", T.surface_3)
        kwargs.setdefault("hover_fg", T.text)
        super().__init__(parent, text, command, **kwargs)


class DangerButton(PillButton):
    def __init__(
        self,
        parent: tk.Misc,
        text: str,
        command: Callable[[], None] | None = None,
        **kwargs,
    ) -> None:
        kwargs.setdefault("bg", T.danger_dim)
        kwargs.setdefault("fg", T.danger)
        kwargs.setdefault("hover_bg", T.danger)
        kwargs.setdefault("hover_fg", T.text_inverse)
        kwargs.setdefault("bold", True)
        super().__init__(parent, text, command, **kwargs)


class SuccessButton(PillButton):
    def __init__(
        self,
        parent: tk.Misc,
        text: str,
        command: Callable[[], None] | None = None,
        **kwargs,
    ) -> None:
        kwargs.setdefault("bg", T.mint_dim)
        kwargs.setdefault("fg", T.mint)
        kwargs.setdefault("hover_bg", T.mint)
        kwargs.setdefault("hover_fg", T.text_inverse)
        kwargs.setdefault("bold", True)
        super().__init__(parent, text, command, **kwargs)


class SectionLabel(tk.Label):
    def __init__(self, parent: tk.Misc, text: str, **kwargs) -> None:
        kwargs.setdefault("bg", kwargs.pop("bg", T.surface) if "bg" in kwargs else T.surface)
        # parent bg may be surface
        bg = kwargs.get("bg", T.surface)
        super().__init__(
            parent,
            text=text.upper(),
            bg=bg,
            fg=T.text_muted,
            font=font(8, bold=True),
            anchor="w",
            **{k: v for k, v in kwargs.items() if k != "bg"},
        )
        self.configure(bg=bg)


class FieldLabel(tk.Label):
    def __init__(self, parent: tk.Misc, text: str, *, bg: str = T.surface, **kwargs) -> None:
        super().__init__(
            parent,
            text=text,
            bg=bg,
            fg=T.text_secondary,
            font=font(9),
            anchor="w",
            **kwargs,
        )


class ThemedCheck(tk.Checkbutton):
    def __init__(
        self,
        parent: tk.Misc,
        text: str,
        variable: tk.BooleanVar,
        command: Callable[[], None] | None = None,
        *,
        bg: str = T.surface,
        fg: str = T.text,
        accent: bool = False,
        **kwargs,
    ) -> None:
        super().__init__(
            parent,
            text=text,
            variable=variable,
            command=command,
            bg=bg,
            fg=T.mint if accent else fg,
            selectcolor=T.surface_2,
            activebackground=bg,
            activeforeground=T.mint if accent else T.text,
            font=font(9, bold=accent),
            anchor="w",
            cursor="hand2",
            highlightthickness=0,
            bd=0,
            **kwargs,
        )


def make_combo(
    parent: tk.Misc,
    variable: tk.StringVar,
    values: list[str],
    on_change: Callable[[object], None] | None = None,
    *,
    width: int = 22,
) -> ttk.Combobox:
    cb = ttk.Combobox(
        parent,
        textvariable=variable,
        values=values,
        state="readonly",
        width=width,
        style="GHT.TCombobox",
        font=font(10),
    )
    if on_change:
        cb.bind("<<ComboboxSelected>>", on_change)
    return cb


def chip(parent: tk.Misc, text: str, *, bg: str = T.surface_2, fg: str = T.accent) -> tk.Label:
    return tk.Label(
        parent,
        text=text,
        bg=bg,
        fg=fg,
        font=font(9, bold=True),
        padx=10,
        pady=4,
    )
