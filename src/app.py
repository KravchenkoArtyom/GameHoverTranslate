from __future__ import annotations

import ctypes
import sys
import threading
import tkinter as tk
from collections.abc import Callable
from tkinter import messagebox

from PIL import Image

from src.auto_overlay import AutoTranslateService
from src.capture import capture_around_cursor, preprocess_for_ocr
from src.config import AppConfig
from src.hotkeys import (
    GlobalHotkeyService,
    format_hotkey_display,
    get_cursor_pos,
    hotkey_from_tk_event,
    is_forbidden_global_hotkey,
    normalize_hotkey,
)
from src.languages import AUTO_CODE, display_name, normalize_code, ui_choices
from src.logutil import setup_logging
from src.ocr_engine import OcrEngine, pick_focus_word
from src.offline_dict import OfflineDictionary
from src.overlay import OverlayPopup, PopupLabel
from src.placement import PLACEMENT_LABELS, normalize_placement
from src.region_select import RegionSelection, RegionSelector
from src.theme import T, font
from src.tray_icon import TrayController
from src.translator import Translator
from src.ui_widgets import (
    AccentButton,
    Card,
    DangerButton,
    FieldLabel,
    GhostButton,
    PillButton,
    SuccessButton,
    ThemedCheck,
    apply_ttk_styles,
    chip,
    make_combo,
)
from src.vocabulary import VocabularyBook

log = setup_logging()


def enable_dpi_awareness() -> None:
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def _beep() -> None:
    try:
        ctypes.windll.user32.MessageBeep(0x00000040)  # MB_ICONASTERISK
    except Exception:
        pass


def _apply_tk_icon(root: tk.Misc) -> None:
    """Set window/taskbar icon from assets (ICO preferred on Windows)."""
    try:
        from src.paths import icon_ico_path, icon_png_path

        ico = icon_ico_path()
        if ico is not None:
            try:
                root.iconbitmap(default=str(ico))  # type: ignore[attr-defined]
            except Exception:
                try:
                    root.iconbitmap(str(ico))  # type: ignore[attr-defined]
                except Exception:
                    pass
        png = icon_png_path()
        if png is not None:
            try:
                img = tk.PhotoImage(file=str(png))
                root.iconphoto(True, img)  # type: ignore[attr-defined]
                # Keep reference so Tk doesn't GC the image
                setattr(root, "_ght_icon_photo", img)
            except Exception:
                pass
    except Exception:
        pass


class GameHoverApp:
    def __init__(
        self,
        config: AppConfig,
        single_instance: object | None = None,
    ) -> None:
        self.config = config
        self._single_instance = single_instance
        self.offline = OfflineDictionary()
        self.vocab = VocabularyBook()
        self.ocr = OcrEngine(lang=config.source_lang if config.source_lang != AUTO_CODE else "en")
        self.translator = Translator(
            source_lang=config.source_lang,
            target_lang=config.target_lang,
            offline=self.offline,
            prefer_offline=config.prefer_offline_dict,
        )
        self._busy = False
        self._closed = False
        self._window_visible = True
        self._tray_mode = False  # root is hidden host for popups
        self._saved_geometry = "480x620+200+120"
        self._was_visible_before_region = False
        self._region_keep_window = False  # True only when started from main UI button
        self._hotkeys: GlobalHotkeyService | None = None
        self._tray: TrayController | None = None
        self._vocab_win: tk.Toplevel | None = None
        self._hotkey_capture_win: tk.Toplevel | None = None
        # Bumped when user dismisses popup so in-flight workers don't re-show it
        self._popup_gen = 0

        self._source_choices = ui_choices(include_auto=True)
        self._target_choices = ui_choices(include_auto=False)
        self._source_labels = [label for _, label in self._source_choices]
        self._target_labels = [label for _, label in self._target_choices]
        self._source_by_label = {label: code for code, label in self._source_choices}
        self._target_by_label = {label: code for code, label in self._target_choices}
        self._label_by_source = {code: label for code, label in self._source_choices}
        self._label_by_target = {code: label for code, label in self._target_choices}

        self.root = tk.Tk()
        self.root.title("Game Hover Translate")
        self.root.resizable(False, False)
        self.root.configure(bg=T.bg)
        self.root.protocol("WM_DELETE_WINDOW", self._on_window_close)
        _apply_tk_icon(self.root)
        # Always open centered on the PRIMARY monitor (avoid off-screen)
        self.root.update_idletasks()
        ww, wh = T.window_w, T.window_h
        try:
            sw = self.root.winfo_screenwidth()
            sh = self.root.winfo_screenheight()
        except tk.TclError:
            sw, sh = 1280, 720
        sx = max(0, (sw - ww) // 2)
        sy = max(0, (sh - wh) // 2)
        self._saved_geometry = f"{ww}x{wh}+{sx}+{sy}"
        self.root.geometry(self._saved_geometry)

        self._style_ttk()

        self.popup = OverlayPopup(
            self.root,
            font_size=config.popup_font_size,
            max_width=config.popup_max_width,
            auto_hide_seconds=config.auto_hide_seconds,
            on_close=self._on_popup_closed,
            placement=getattr(config, "popup_placement", "above"),
        )
        self.region_selector = RegionSelector(
            self.root,
            on_selected=self._on_region_selected,
            on_cancel=self._on_region_cancel,
        )
        self.auto_service = AutoTranslateService(
            self.root,
            self.ocr,
            translate_line=self._auto_translate_line,
            # config fields are updated on UI change — safe for worker threads
            get_source_lang=lambda: self.config.source_lang,
            get_target_lang=lambda: self.config.target_lang,
            interval=config.auto_interval_seconds,
            max_lines=config.auto_max_lines,
            min_chars=config.auto_min_chars,
            ocr_max_width=config.auto_ocr_max_width,
            font_size=config.popup_font_size,
            games_only=bool(getattr(config, "auto_games_only", True)),
            get_games_only=lambda: bool(getattr(self.config, "auto_games_only", True)),
            on_status=lambda msg: self._ui(
                lambda: self._set_status_safe(msg, T.info)
            ),
            ui_call=self._ui,
            placement=getattr(config, "popup_placement", "above"),
            get_placement=lambda: getattr(self.config, "popup_placement", "above"),
        )

        self._build_ui()
        self._start_hotkeys()
        # Delay tray so host window is ready first
        self.root.after(400, self._start_tray)
        threading.Thread(target=self._warmup, daemon=True).start()

        # By default live in tray: only translation popup is shown on hotkey.
        # Settings window opens from tray menu "Показать окно".
        if config.start_in_tray:
            log.info("start_in_tray=True — host-only mode (no settings window)")
            self.root.after(30, self.hide_to_tray)
        else:
            self.root.after(50, self._force_show_window)
            self.root.after(400, self._force_show_window)

        # Second shortcut click → show this instance (see SingleInstance)
        if self._single_instance is not None:
            self.root.after(500, self._poll_secondary_launch)

        log.info("App initialized (start_in_tray=%s)", config.start_in_tray)

    def _poll_secondary_launch(self) -> None:
        """If user starts a second copy, bring this one to front instead."""
        if self._closed:
            return
        try:
            si = self._single_instance
            if si is not None and getattr(si, "poll_wake", None) and si.poll_wake():
                log.info("Secondary launch detected — showing primary window")
                self.show_from_tray()
                self._notify(
                    "Game Hover Translate",
                    "Уже запущено — открыто окно настроек",
                )
                self._status("Уже было запущено · окно открыто", T.info)
        except Exception:  # noqa: BLE001
            log.exception("poll secondary launch")
        try:
            if not self._closed:
                self.root.after(700, self._poll_secondary_launch)
        except (RuntimeError, tk.TclError):
            pass

    def _force_show_window(self) -> None:
        try:
            # Re-center in case of multi-monitor weirdness
            ww, wh = T.window_w, T.window_h
            sw = self.root.winfo_screenwidth()
            sh = self.root.winfo_screenheight()
            sx = max(0, (sw - ww) // 2)
            sy = max(0, (sh - wh) // 2)
            self.root.geometry(f"{ww}x{wh}+{sx}+{sy}")
            self.root.deiconify()
            self.root.state("normal")
            self.root.lift()
            self.root.attributes("-topmost", True)
            self.root.update()
            # Win32 bring to foreground
            try:
                hwnd = self.root.winfo_id()
                user32 = ctypes.windll.user32
                parent = user32.GetParent(hwnd)
                while parent:
                    hwnd = parent
                    parent = user32.GetParent(hwnd)
                user32.ShowWindow(hwnd, 9)  # SW_RESTORE
                user32.SetForegroundWindow(hwnd)
                user32.BringWindowToTop(hwnd)
            except Exception as exc:  # noqa: BLE001
                log.debug("win32 foreground: %s", exc)
            self.root.after(800, lambda: self._clear_topmost())
            self.root.focus_force()
            log.info(
                "Main window forced visible geo=%s screen=%sx%s",
                self.root.geometry(),
                sw,
                sh,
            )
        except tk.TclError as exc:
            log.warning("force show failed: %s", exc)

    def _clear_topmost(self) -> None:
        try:
            if not self._closed and not self._tray_mode:
                self.root.attributes("-topmost", False)
        except tk.TclError:
            pass

    def _style_ttk(self) -> None:
        apply_ttk_styles(self.root)

    def _ui(self, fn: Callable[[], None]) -> None:
        if self._closed:
            return

        def wrapper() -> None:
            if self._closed:
                return
            try:
                if not self.root.winfo_exists():
                    return
                fn()
            except tk.TclError:
                pass

        try:
            self.root.after(0, wrapper)
        except (RuntimeError, tk.TclError):
            pass

    def _set_status_safe(self, msg: str, color: str = "") -> None:
        color = color or T.text_muted
        try:
            if hasattr(self, "status") and self.status.winfo_exists():
                self.status.config(text=msg, fg=color)
        except tk.TclError:
            pass

    def _status(self, msg: str, color: str = "") -> None:
        """Update footer status (without the legacy 'Статус:' prefix clutter)."""
        try:
            if hasattr(self, "status") and self.status.winfo_exists():
                self.status.config(text=msg, fg=color or T.text_muted)
        except tk.TclError:
            pass

    def _notify(self, title: str, message: str) -> None:
        log.info("%s: %s", title, message)
        if self._tray:
            try:
                self._tray.notify(title, message[:200])
            except Exception:  # noqa: BLE001
                pass

    def _build_ui(self) -> None:
        """Modern card-based settings shell with scrollable body."""
        px = T.pad_x

        # ── Header (fixed) ──────────────────────────────────────
        header = tk.Frame(self.root, bg=T.bg)
        header.pack(fill="x", padx=px, pady=(14, 2))

        title_col = tk.Frame(header, bg=T.bg)
        title_col.pack(side="left", fill="x", expand=True)

        tk.Label(
            title_col,
            text="Game Hover Translate",
            bg=T.bg,
            fg=T.text,
            font=font(15, bold=True),
            anchor="w",
        ).pack(anchor="w")
        tk.Label(
            title_col,
            text="OCR-перевод с экрана · работает в фоне из трея",
            bg=T.bg,
            fg=T.text_secondary,
            font=font(9),
            anchor="w",
        ).pack(anchor="w", pady=(1, 0))

        GhostButton(
            header,
            text="В трей",
            command=self.hide_to_tray,
            padx=12,
            pady=5,
        ).pack(side="right", padx=(8, 0))

        # ── Footer first (side=bottom) so shell can expand above it ──
        footer = tk.Frame(
            self.root, bg=T.bg, highlightbackground=T.border_soft, highlightthickness=1
        )
        footer.pack(fill="x", side="bottom")
        foot_inner = tk.Frame(footer, bg=T.bg)
        foot_inner.pack(fill="x", padx=px, pady=10)

        self.status = tk.Label(
            foot_inner,
            text="Загрузка…",
            bg=T.bg,
            fg=T.text_muted,
            font=font(9),
            anchor="w",
            wraplength=T.window_w - 120,
            justify="left",
        )
        self.status.pack(side="left", fill="x", expand=True)

        DangerButton(
            foot_inner,
            text="Выход",
            command=self.quit_app,
            padx=14,
            pady=6,
        ).pack(side="right")

        # ── Scrollable body ─────────────────────────────────────
        shell = tk.Frame(self.root, bg=T.bg)
        shell.pack(fill="both", expand=True)

        canvas = tk.Canvas(shell, bg=T.bg, highlightthickness=0, bd=0)
        vsb = tk.Scrollbar(
            shell,
            orient="vertical",
            command=canvas.yview,
            troughcolor=T.bg,
            bg=T.surface_3,
            activebackground=T.accent_dim,
            width=10,
            bd=0,
            highlightthickness=0,
        )
        canvas.configure(yscrollcommand=vsb.set)
        vsb.pack(side="right", fill="y", padx=(0, 2), pady=2)
        canvas.pack(side="left", fill="both", expand=True)

        content = tk.Frame(canvas, bg=T.bg)
        content_id = canvas.create_window((0, 0), window=content, anchor="nw")

        def _sync_scroll(_event: object | None = None) -> None:
            canvas.configure(scrollregion=canvas.bbox("all"))

        def _sync_width(event: tk.Event) -> None:
            canvas.itemconfigure(content_id, width=max(1, event.width))

        content.bind("<Configure>", _sync_scroll)
        canvas.bind("<Configure>", _sync_width)

        def _on_mousewheel(event: tk.Event) -> None:
            # Windows: event.delta is ±120
            try:
                canvas.yview_scroll(int(-event.delta / 120), "units")
            except tk.TclError:
                pass

        def _bind_wheel(_e: object | None = None) -> None:
            canvas.bind_all("<MouseWheel>", _on_mousewheel)

        def _unbind_wheel(_e: object | None = None) -> None:
            try:
                canvas.unbind_all("<MouseWheel>")
            except tk.TclError:
                pass

        canvas.bind("<Enter>", _bind_wheel)
        canvas.bind("<Leave>", _unbind_wheel)
        self.root.bind("<Destroy>", lambda _e: _unbind_wheel(), add="+")

        # ── Languages card ──────────────────────────────────────
        lang_card = Card(content, title="Языки", subtitle="игра → перевод")
        lang_card.pack(fill="x", padx=px, pady=(8, 5))
        body = lang_card.body

        src_default = self._label_by_source.get(
            normalize_code(self.config.source_lang),
            self._label_by_source.get("en", self._source_labels[0]),
        )
        if normalize_code(self.config.source_lang) == AUTO_CODE:
            src_default = self._label_by_source[AUTO_CODE]
        tgt_code = normalize_code(self.config.target_lang)
        if tgt_code == AUTO_CODE:
            tgt_code = "ru"
        tgt_default = self._label_by_target.get(
            tgt_code, self._label_by_target.get("ru", self._target_labels[0])
        )

        self.source_var = tk.StringVar(value=src_default)
        self.target_var = tk.StringVar(value=tgt_default)

        row = tk.Frame(body, bg=T.surface)
        row.pack(fill="x")
        row.columnconfigure(0, weight=1)
        row.columnconfigure(2, weight=1)

        left = tk.Frame(row, bg=T.surface)
        left.grid(row=0, column=0, sticky="ew", padx=(0, 4))
        FieldLabel(left, "Язык в игре", bg=T.surface).pack(anchor="w")
        self.source_combo = make_combo(
            left, self.source_var, self._source_labels, self._on_langs_changed, width=20
        )
        self.source_combo.pack(fill="x", pady=(4, 0))

        mid = tk.Frame(row, bg=T.surface)
        mid.grid(row=0, column=1, padx=6)
        PillButton(
            mid,
            text="⇄",
            command=self._swap_languages,
            bg=T.accent_dim,
            fg=T.text,
            hover_bg=T.accent,
            hover_fg=T.text_inverse,
            bold=True,
            size=12,
            padx=10,
            pady=6,
        ).pack(pady=(14, 0))

        right = tk.Frame(row, bg=T.surface)
        right.grid(row=0, column=2, sticky="ew", padx=(4, 0))
        FieldLabel(right, "Язык перевода", bg=T.surface).pack(anchor="w")
        self.target_combo = make_combo(
            right, self.target_var, self._target_labels, self._on_langs_changed, width=20
        )
        self.target_combo.pack(fill="x", pady=(4, 0))

        self.pair_label = tk.Label(
            body,
            text="",
            bg=T.surface,
            fg=T.mint,
            font=font(9),
            anchor="w",
        )
        self.pair_label.pack(fill="x", pady=(10, 0))
        self._refresh_pair_label()

        self.ocr_warn = tk.Label(
            body,
            text="",
            bg=T.surface,
            fg=T.warn,
            font=font(8),
            anchor="w",
            wraplength=T.window_w - 64,
            justify="left",
        )
        self.ocr_warn.pack(fill="x", pady=(6, 0))

        # ── Quick actions ───────────────────────────────────────
        act_card = Card(content, title="Действия")
        act_card.pack(fill="x", padx=px, pady=5)
        actions = tk.Frame(act_card.body, bg=T.surface)
        actions.pack(fill="x")

        primary = [
            ("Выделить", lambda: self.trigger_region_select(keep_window=True), "accent"),
            ("Под курсором", self.trigger_translate, "accent"),
            ("Авто ON/OFF", self.toggle_auto_translate, "success"),
        ]
        secondary = [
            ("История", self.show_vocabulary, "ghost"),
            ("Проверка", self.trigger_self_test, "ghost"),
        ]

        row1 = tk.Frame(actions, bg=T.surface)
        row1.pack(fill="x")
        for i, (text, cmd, kind) in enumerate(primary):
            cls = SuccessButton if kind == "success" else AccentButton
            btn = cls(row1, text=text, command=cmd, padx=12, pady=8)
            btn.pack(side="left", padx=(0 if i == 0 else 5, 0), fill="x", expand=True)

        row2 = tk.Frame(actions, bg=T.surface)
        row2.pack(fill="x", pady=(6, 0))
        for i, (text, cmd, _kind) in enumerate(secondary):
            GhostButton(row2, text=text, command=cmd, padx=12, pady=6).pack(
                side="left", padx=(0 if i == 0 else 5, 0), fill="x", expand=True
            )

        # ── Options card ────────────────────────────────────────
        opts_card = Card(content, title="Параметры")
        opts_card.pack(fill="x", padx=px, pady=5)
        opts = opts_card.body

        mode_labels = {
            "both": "Слово + фраза",
            "word": "Только слово",
            "phrase": "Только фраза",
        }
        self._mode_by_label = {v: k for k, v in mode_labels.items()}
        self._label_by_mode = mode_labels
        self.mode_var = tk.StringVar(
            value=mode_labels.get(self.config.translate_mode, mode_labels["both"])
        )

        self._place_by_label = {v: k for k, v in PLACEMENT_LABELS.items()}
        self._label_by_place = dict(PLACEMENT_LABELS)
        place_code = normalize_placement(
            getattr(self.config, "popup_placement", None) or "above"
        )
        self.place_var = tk.StringVar(
            value=self._label_by_place.get(place_code, self._label_by_place["above"])
        )

        grid = tk.Frame(opts, bg=T.surface)
        grid.pack(fill="x")
        grid.columnconfigure(0, weight=1)
        grid.columnconfigure(1, weight=1)

        FieldLabel(grid, "Режим перевода", bg=T.surface).grid(
            row=0, column=0, sticky="w", padx=(0, 8)
        )
        FieldLabel(grid, "Место подписи", bg=T.surface).grid(
            row=0, column=1, sticky="w", padx=(8, 0)
        )
        make_combo(
            grid, self.mode_var, list(mode_labels.values()), self._on_mode_changed, width=18
        ).grid(row=1, column=0, sticky="ew", padx=(0, 8), pady=(4, 10))
        make_combo(
            grid,
            self.place_var,
            list(PLACEMENT_LABELS.values()),
            self._on_placement_changed,
            width=18,
        ).grid(row=1, column=1, sticky="ew", padx=(8, 0), pady=(4, 10))

        self.close_tray_var = tk.BooleanVar(value=self.config.close_to_tray)
        self.offline_var = tk.BooleanVar(value=self.config.prefer_offline_dict)
        self.vocab_var = tk.BooleanVar(value=self.config.save_vocabulary)
        self.auto_var = tk.BooleanVar(value=False)

        checks = tk.Frame(opts, bg=T.surface)
        checks.pack(fill="x")
        ThemedCheck(
            checks,
            "Сворачивать в трей (крестик)",
            self.close_tray_var,
            self._on_options_changed,
        ).pack(anchor="w")
        ThemedCheck(
            checks,
            "Офлайн-словарь сначала",
            self.offline_var,
            self._on_options_changed,
        ).pack(anchor="w", pady=(2, 0))
        ThemedCheck(
            checks,
            "Сохранять историю слов",
            self.vocab_var,
            self._on_options_changed,
        ).pack(anchor="w", pady=(2, 0))
        ThemedCheck(
            checks,
            "Авто-перевод (live) · только в играх",
            self.auto_var,
            self._on_auto_checkbox,
            accent=True,
        ).pack(anchor="w", pady=(6, 0))

        # ── Hotkeys ─────────────────────────────────────────────
        self._build_hotkey_ui(parent=content)

        # ── Tips ────────────────────────────────────────────────
        tips_card = Card(content, title="Как пользоваться")
        tips_card.pack(fill="x", padx=px, pady=(5, 10))
        tips = (
            "• Выдели область или наведи курсор — OCR + перевод\n"
            "• Повтор основной комбинации закрывает подпись\n"
            "• Авто-перевод только в играх · Borderless/Windowed"
        )
        self.tips_label = tk.Label(
            tips_card.body,
            text=tips,
            bg=T.surface,
            fg=T.text_secondary,
            font=font(9),
            justify="left",
            anchor="w",
        )
        self.tips_label.pack(fill="x")

        self.root.after(100, self._update_ocr_warning)

    def _build_hotkey_ui(self, parent: tk.Misc | None = None) -> None:
        """Editable global hotkey rows."""
        host = parent if parent is not None else self.root
        card = Card(
            host,
            title="Горячие клавиши",
            subtitle="Сменить → нажми комбинацию",
        )
        card.pack(fill="x", padx=T.pad_x, pady=5)
        frame = card.body

        self._hotkey_fields: list[tuple[str, str]] = [
            ("hotkey", "Выделить область"),
            ("region_hotkey", "Под курсором"),
            ("auto_hotkey", "Авто-перевод"),
        ]
        self._hotkey_value_labels: dict[str, tk.Label] = {}

        for i, (attr, title) in enumerate(self._hotkey_fields):
            row = tk.Frame(frame, bg=T.surface)
            row.pack(fill="x", pady=(0 if i == 0 else 6, 0))

            tk.Label(
                row,
                text=title,
                bg=T.surface,
                fg=T.text,
                font=font(9),
                width=16,
                anchor="w",
            ).pack(side="left")

            val = chip(
                row,
                format_hotkey_display(getattr(self.config, attr)),
                bg=T.surface_2,
                fg=T.accent,
            )
            val.configure(width=18, anchor="center")
            val.pack(side="left", padx=8, fill="x", expand=True)
            self._hotkey_value_labels[attr] = val

            GhostButton(
                row,
                text="Сменить",
                command=lambda a=attr: self._start_hotkey_capture(a),
                padx=10,
                pady=4,
                size=8,
            ).pack(side="right")

        tk.Label(
            frame,
            text="Esc — отмена · не используй Ctrl+Shift+S (скриншот Windows)",
            bg=T.surface,
            fg=T.text_muted,
            font=font(8),
            anchor="w",
        ).pack(fill="x", pady=(10, 0))

    def _refresh_hotkey_labels(self) -> None:
        labels = getattr(self, "_hotkey_value_labels", None)
        if not labels:
            return
        for attr, lbl in labels.items():
            try:
                lbl.config(text=format_hotkey_display(getattr(self.config, attr)))
            except tk.TclError:
                pass

    @staticmethod
    def _normalize_hotkey(hotkey: str) -> str:
        """Normalize user/config hotkey string. Prefer config form ctrl+shift+t.

        Also accepts legacy pynput form (<ctrl>+<shift>+t) used in older tests/docs.
        """
        return normalize_hotkey(hotkey)

    def _start_hotkey_capture(self, attr: str) -> None:
        """Open capture dialog for one hotkey field; pauses global hotkeys while open."""
        if self._hotkey_capture_win is not None:
            try:
                self._hotkey_capture_win.lift()
                self._hotkey_capture_win.focus_force()
            except tk.TclError:
                self._hotkey_capture_win = None
            if self._hotkey_capture_win is not None:
                return

        titles = {a: t for a, t in self._hotkey_fields}
        title = titles.get(attr, attr)
        current = format_hotkey_display(getattr(self.config, attr, ""))

        # Pause global hotkeys so the combo isn't fired while rebinding
        paused = self._hotkeys
        if paused is not None:
            try:
                paused.stop()
            except Exception:  # noqa: BLE001
                log.exception("Failed to pause hotkeys for capture")
            self._hotkeys = None

        win = tk.Toplevel(self.root)
        self._hotkey_capture_win = win
        win.title("Смена комбинации")
        win.configure(bg=T.bg)
        win.resizable(False, False)
        win.transient(self.root)
        win.attributes("-topmost", True)
        win.geometry("380x180")
        try:
            win.grab_set()
        except tk.TclError:
            pass

        tk.Label(
            win,
            text=f"Новая комбинация · {title}",
            bg=T.bg,
            fg=T.text,
            font=font(12, bold=True),
        ).pack(anchor="w", padx=18, pady=(18, 4))
        tk.Label(
            win,
            text=f"Сейчас: {current}\nНажми новую комбинацию · Esc — отмена",
            bg=T.bg,
            fg=T.text_secondary,
            font=font(9),
            justify="left",
        ).pack(anchor="w", padx=18, pady=4)
        preview = tk.Label(
            win,
            text="…",
            bg=T.surface,
            fg=T.mint,
            font=font(13, bold=True),
            padx=14,
            pady=12,
            highlightbackground=T.border,
            highlightthickness=1,
        )
        preview.pack(fill="x", padx=18, pady=(10, 16))

        def finish(restore: bool = True) -> None:
            if self._hotkey_capture_win is not win:
                return
            self._hotkey_capture_win = None
            try:
                win.grab_release()
            except tk.TclError:
                pass
            try:
                win.destroy()
            except tk.TclError:
                pass
            if restore:
                self._restart_hotkeys()

        def on_key(event: tk.Event) -> str | None:
            keysym = (event.keysym or "").lower()
            if keysym in {"escape", "esc"}:
                finish(restore=True)
                return "break"
            hk = hotkey_from_tk_event(event)
            if not hk:
                return "break"
            preview.config(text=format_hotkey_display(hk))
            reason = is_forbidden_global_hotkey(hk)
            if reason:
                messagebox.showwarning("Комбинация недоступна", reason, parent=win)
                return "break"
            # Duplicates among the three actions
            others = {
                a: normalize_hotkey(getattr(self.config, a))
                for a, _ in self._hotkey_fields
                if a != attr
            }
            try:
                norm = normalize_hotkey(hk)
            except ValueError as exc:
                messagebox.showerror("Ошибка", str(exc), parent=win)
                return "break"
            for other_attr, other_hk in others.items():
                if other_hk == norm:
                    other_title = titles.get(other_attr, other_attr)
                    messagebox.showwarning(
                        "Занято",
                        f"Комбинация {format_hotkey_display(norm)} уже назначена на «{other_title}».",
                        parent=win,
                    )
                    return "break"
            setattr(self.config, attr, norm)
            self._save_config_safe()
            self._refresh_hotkey_labels()
            log.info("Hotkey %s changed to %s", attr, norm)
            self.status.config(
                text=f"{title} → {format_hotkey_display(norm)}",
                fg=T.ok,
            )
            finish(restore=True)
            return "break"

        def on_close() -> None:
            finish(restore=True)

        win.protocol("WM_DELETE_WINDOW", on_close)
        win.bind("<KeyPress>", on_key)
        win.focus_force()
        win.after(50, win.focus_force)

    def _restart_hotkeys(self) -> None:
        if self._hotkeys is not None:
            try:
                self._hotkeys.stop()
            except Exception:  # noqa: BLE001
                log.exception("Hotkey stop failed")
            self._hotkeys = None
        self._start_hotkeys()

    def _current_source(self) -> str:
        return self._source_by_label.get(self.source_var.get(), self.config.source_lang)

    def _current_target(self) -> str:
        return self._target_by_label.get(self.target_var.get(), self.config.target_lang)

    def _current_mode(self) -> str:
        return self._mode_by_label.get(self.mode_var.get(), "both")

    def _refresh_pair_label(self) -> None:
        src = self._current_source()
        tgt = self._current_target()
        core, user = self.offline.size()
        self.pair_label.config(
            text=(
                f"Пара: {display_name(src)} → {display_name(tgt)}"
                f"  ·  словарь {core}+{user}  ·  история {self.vocab.count()}"
            )
        )

    def _on_mode_changed(self, _e: object | None = None) -> None:
        self.config.translate_mode = self._current_mode()
        self._save_config_safe()

    def _current_placement(self) -> str:
        labels = getattr(self, "_place_by_label", None) or {}
        if not labels:
            return normalize_placement(
                getattr(self.config, "popup_placement", None) or "above"
            )
        code = labels.get(self.place_var.get())
        return normalize_placement(code or "above")

    def _on_placement_changed(self, _e: object | None = None) -> None:
        place = self._current_placement()
        self.config.popup_placement = place
        try:
            self.popup.set_placement(place)
        except Exception:  # noqa: BLE001
            pass
        try:
            self.auto_service.overlay.set_placement(place)
        except Exception:  # noqa: BLE001
            pass
        self._save_config_safe()
        self.status.config(
            text=f"место перевода · {PLACEMENT_LABELS.get(place, place)}",
            fg=T.ok,
        )

    def _on_options_changed(self) -> None:
        self.config.close_to_tray = bool(self.close_tray_var.get())
        self.config.prefer_offline_dict = bool(self.offline_var.get())
        self.config.save_vocabulary = bool(self.vocab_var.get())
        self.translator.prefer_offline = self.config.prefer_offline_dict
        self._save_config_safe()

    def _save_config_safe(self) -> None:
        try:
            self.config.source_lang = self._current_source()
            self.config.target_lang = self._current_target()
            self.config.translate_mode = self._current_mode()
            if hasattr(self, "place_var"):
                self.config.popup_placement = self._current_placement()
            self.config.save()
        except OSError:
            pass

    def _on_langs_changed(self, _event: object | None = None) -> None:
        if self._closed:
            return
        src = self._current_source()
        tgt = self._current_target()
        self.config.source_lang = src
        self.config.target_lang = tgt
        self._save_config_safe()
        self.translator.set_languages(src, tgt)
        ocr_lang = "en" if src == AUTO_CODE else src
        self.ocr.set_language(ocr_lang)
        self._refresh_pair_label()
        self._update_ocr_warning()
        self.status.config(
            text=f"пара · {display_name(src)} → {display_name(tgt)}",
            fg=T.ok,
        )

    def _swap_languages(self) -> None:
        src = self._current_source()
        tgt = self._current_target()
        new_src = tgt
        new_tgt = src if src != AUTO_CODE else "en"
        self.source_var.set(self._label_by_source.get(new_src, self._label_by_source["en"]))
        self.target_var.set(self._label_by_target.get(new_tgt, self._label_by_target["en"]))
        self._on_langs_changed()

    def _update_ocr_warning(self) -> None:
        src = self._current_source()
        if src == AUTO_CODE:
            packs = self.ocr.available_ocr_languages()
            if not packs:
                self.ocr_warn.config(
                    text="⚠ Авто: нет установленных OCR-пакетов Windows."
                )
            else:
                tags = ", ".join(t[0] for t in packs[:6])
                self.ocr_warn.config(
                    text=(
                        f"Авто: OCR переберёт пакеты [{tags}] "
                        f"и определит язык текста. Чем больше языков в Windows — тем точнее."
                    ),
                    fg=T.info,
                )
            return
        if self.ocr.has_language_pack(src):
            self.ocr_warn.config(text="")
            return
        self.ocr_warn.config(
            text=(
                f"⚠ OCR-пакет для «{display_name(src)}» не установлен в Windows. "
                f"Параметры → Время и язык → добавить язык."
            ),
            fg=T.warn,
        )

    def _warmup(self) -> None:
        ok = self.ocr.ready
        installed = self.ocr.available_ocr_languages()
        tags = ", ".join(t[0] for t in installed[:8]) if installed else "—"
        core, user = self.offline.size()
        log.info("OCR ready=%s packs=%s offline=%s+%s", ok, tags, core, user)

        def ui() -> None:
            if ok:
                self.status.config(
                    text=f"готов · OCR: {tags} · offline {core}+{user}",
                    fg=T.ok,
                )
            else:
                self.status.config(
                    text=f"OCR ошибка — {self.ocr.load_error}",
                    fg=T.error,
                )
            self._update_ocr_warning()
            self._refresh_pair_label()

        self._ui(ui)

    def _start_hotkeys(self) -> None:
        """Win32 RegisterHotKey + GetAsyncKeyState poll (pynput often fails in games)."""
        try:
            svc = GlobalHotkeyService(debounce_ms=400)
            used: set[str] = set()

            def add_unique(hk: str, cb: Callable[[], None]) -> None:
                raw = (hk or "").strip()
                if not raw:
                    return
                try:
                    key = normalize_hotkey(raw)
                except ValueError:
                    log.warning("Skipping invalid hotkey %r", raw)
                    return
                if key in used:
                    return
                if is_forbidden_global_hotkey(key):
                    log.warning("Skipping forbidden hotkey %r", key)
                    return
                used.add(key)
                svc.add(key, cb)

            add_unique(self.config.hotkey, self._hotkey_translate)
            add_unique(self.config.region_hotkey, self._hotkey_region)
            add_unique(self.config.auto_hotkey, self._hotkey_auto)
            # NEVER register bare Escape globally — RegisterHotKey steals it from
            # games (pause/menu). Close popup via main hotkey or click; Esc works
            # only inside our own overlay/region windows (local bind).
            close_hk = (self.config.close_hotkey or "").strip()
            if close_hk:
                add_unique(close_hk, self._hotkey_close)
            svc.start()
            self._hotkeys = svc
            self._refresh_hotkey_labels()
            self.status.config(
                text=(
                    f"hotkeys OK · "
                    f"{format_hotkey_display(self.config.hotkey)} / "
                    f"{format_hotkey_display(self.config.region_hotkey)} / "
                    f"{format_hotkey_display(self.config.auto_hotkey)}"
                ),
                fg=T.ok,
            )
        except Exception as exc:  # noqa: BLE001
            log.exception("Hotkeys failed: %s", exc)
            self._hotkeys = None
            self.status.config(
                text=f"hotkeys не работают ({exc}). Используй кнопки в окне.",
                fg=T.error,
            )

    def _start_tray(self) -> None:
        try:
            self._tray = TrayController(
                on_show=lambda: self._ui(self.show_from_tray),
                on_translate=lambda: self._ui(self.trigger_translate),
                on_region=lambda: self._ui(self.trigger_region_select),
                on_auto=lambda: self._ui(self.toggle_auto_translate),
                on_vocab=lambda: self._ui(self.show_vocabulary),
                on_quit=lambda: self._ui(self.quit_app),
                tooltip="Game Hover Translate",
            )
            self._tray.start()
            log.info("Tray started")
            self._notify(
                "Game Hover Translate",
                f"В фоне. {self.config.auto_hotkey} — авто, "
                f"{self.config.hotkey} — выделить.",
            )
        except Exception as exc:  # noqa: BLE001
            log.exception("Tray failed: %s", exc)
            self.status.config(
                text=f"трей недоступен ({exc}), окно остаётся открытым",
                fg=T.warn,
            )

    def _auto_translate_line(self, text: str) -> str:
        """Phrase-only translate for live overlays (memory + disk cache; no dict API)."""
        tr = self.translator.translate(
            text,
            focus_word="",
            use_dictionary=False,
            source_lang=self.config.source_lang,
            target_lang=self.config.target_lang,
            mode="phrase",
        )
        return (tr.translation or "").strip()

    def _on_auto_checkbox(self) -> None:
        want = bool(self.auto_var.get())
        if want and not self.auto_service.enabled:
            self.toggle_auto_translate()
        elif not want and self.auto_service.enabled:
            self.toggle_auto_translate()

    def toggle_auto_translate(self) -> None:
        if self._closed:
            return
        # Hide single-shot popup while live mode runs
        try:
            self.popup.hide()
        except tk.TclError:
            pass
        if self.region_selector.active:
            self.region_selector.cancel()

        enabled = self.auto_service.toggle()
        try:
            self.auto_var.set(enabled)
        except tk.TclError:
            pass
        if enabled:
            # Stay in tray host so settings don't steal focus
            if not self._tray_mode:
                self.hide_to_tray()
            games_only = bool(getattr(self.config, "auto_games_only", True))
            if games_only:
                self.status.config(
                    text="авто ON · только в играх (не рабочий стол)",
                    fg=T.ok,
                )
                self._notify(
                    "Авто-перевод",
                    "ON — только в играх. На рабочем столе и в браузере пауза. Повтор = OFF.",
                )
            else:
                self.status.config(
                    text="авто-перевод ON · любое foreground-окно",
                    fg=T.ok,
                )
                self._notify("Авто-перевод", "ON — подписи над текстом. Повтор hotkey = OFF.")
        else:
            self.status.config(text="авто-перевод OFF", fg=T.busy)

    def _on_popup_closed(self) -> None:
        """User dismissed the popup — ignore any in-flight OCR/translate UI update."""
        self._popup_gen += 1

    def _hotkey_translate(self) -> None:
        """Ctrl+Shift+T: close popup if open, else select region and translate."""

        def handle() -> None:
            if self.popup.is_visible:
                log.info("Hotkey → close popup")
                self.popup.hide()
                return
            if self.region_selector.active:
                log.info("Hotkey → cancel region")
                self.region_selector.cancel()
                return
            log.info("Hotkey → region select + translate")
            self.trigger_region_select()

        self._ui(handle)

    def _hotkey_region(self) -> None:
        """Ctrl+Shift+Q: quick translate under cursor (no drag)."""
        log.info("Hotkey under-cursor")

        def handle() -> None:
            if self.popup.is_visible:
                self.popup.hide()
                return
            if self.region_selector.active:
                self.region_selector.cancel()
                return
            self.trigger_translate()

        self._ui(handle)

    def _hotkey_auto(self) -> None:
        log.info("Hotkey auto-translate toggle")
        self._ui(self.toggle_auto_translate)

    def _hotkey_close(self) -> None:
        def handle() -> None:
            if self.region_selector.active:
                self.region_selector.cancel()
                return
            if self.auto_service.enabled:
                self.toggle_auto_translate()
                return
            self.popup.hide()

        self._ui(handle)

    # --- Host window for popups while "in tray" ---
    # IMPORTANT: do NOT root.withdraw() — Toplevel popups won't show on Windows.

    def _enter_tray_host(self) -> None:
        """Hide main UI but keep a mapped host so overlays work."""
        try:
            self._saved_geometry = self.root.geometry()
        except tk.TclError:
            pass
        self._tray_mode = True
        self._window_visible = False
        try:
            # Tiny off-screen host, fully transparent — still "mapped"
            self.root.overrideredirect(True)
            self.root.geometry("1x1+-32000+-32000")
            self.root.attributes("-alpha", 0.0)
            self.root.deiconify()
            self.root.update_idletasks()
        except tk.TclError as exc:
            log.warning("enter tray host: %s", exc)

    def _leave_tray_host(self) -> None:
        self._tray_mode = False
        self._window_visible = True
        try:
            self.root.attributes("-alpha", 1.0)
            self.root.overrideredirect(False)
            self.root.geometry(self._saved_geometry or "480x560+200+120")
            self.root.deiconify()
            self.root.lift()
            # Soft focus only when user opens settings on purpose
            try:
                self.root.focus_force()
            except tk.TclError:
                pass
        except tk.TclError as exc:
            log.warning("leave tray host: %s", exc)

    def hide_to_tray(self) -> None:
        if self._closed:
            return
        self._enter_tray_host()
        self.status.config(text="в трее · hotkeys активны", fg=T.ok)
        self._notify("В трее", "В фоне. Ctrl+Shift+T — выделить, ещё раз — закрыть.")
        log.info("Hidden to tray host mode")

    def show_from_tray(self) -> None:
        if self._closed:
            return
        self._leave_tray_host()
        self._refresh_pair_label()
        log.info("Shown from tray")

    def _on_window_close(self) -> None:
        if self.config.close_to_tray:
            self.hide_to_tray()
        else:
            self.quit_app()

    def _prepare_for_region(self) -> None:
        self._was_visible_before_region = self._window_visible and not self._tray_mode
        # Fully hide for clean screenshot (no settings chrome in the grab)
        try:
            self.root.withdraw()
        except tk.TclError:
            pass

    def _restore_after_region(self) -> None:
        """After snip: only show settings UI if user started snip from that window."""
        if self._region_keep_window and self._was_visible_before_region:
            self._leave_tray_host()
            return
        # Hotkey path (and tray): stay invisible — popup only
        try:
            self.root.deiconify()
        except tk.TclError:
            pass
        self._enter_tray_host()

    def trigger_region_select(self, keep_window: bool = False) -> None:
        """Snip a screen region and translate.

        keep_window=True — restore settings window after (UI button).
        keep_window=False — stay in tray; only translation popup (hotkey).
        """
        if self._closed or self._busy or self.region_selector.active:
            return
        self._region_keep_window = keep_window
        log.info("Region select start (keep_window=%s)", keep_window)
        # Always drop previous selection translation before a new snip
        self._popup_gen += 1
        try:
            self.popup.hide()
        except tk.TclError:
            pass

        self._prepare_for_region()

        def begin() -> None:
            if self._closed:
                self._restore_after_region()
                return
            try:
                self.region_selector.start()
            except Exception as exc:  # noqa: BLE001
                log.exception("region start failed")
                self._restore_after_region()
                try:
                    self.status.config(
                        text=f"ошибка выделения — {exc}", fg=T.error
                    )
                except tk.TclError:
                    pass

        try:
            self.root.after(80, begin)
        except (RuntimeError, tk.TclError):
            self._restore_after_region()

    def _on_region_cancel(self) -> None:
        self._restore_after_region()
        try:
            self.status.config(text="выделение отменено", fg=T.busy)
        except tk.TclError:
            pass
        log.info("Region cancelled")

    def _on_region_selected(self, selection: RegionSelection) -> None:
        # Restore invisible host first so the popup Toplevel has a mapped parent,
        # but do NOT flash the full settings window (unless keep_window).
        self._restore_after_region()
        if self._busy or self._closed:
            return
        self._busy = True
        self._popup_gen += 1
        gen = self._popup_gen
        src = self._current_source()
        tgt = self._current_target()
        region = (
            selection.left,
            selection.top,
            selection.width,
            selection.height,
        )

        def start_ui() -> None:
            if self._closed or gen != self._popup_gen:
                self._busy = False
                return
            # Ensure tray-host is mapped before popup
            if self._tray_mode:
                try:
                    self.root.deiconify()
                    self.root.geometry("1x1+-32000+-32000")
                    self.root.attributes("-alpha", 0.0)
                except tk.TclError:
                    pass
            self.popup.show_loading_over_region(*region)
            threading.Thread(
                target=self._worker,
                args=(0, 0, src, tgt, selection.image, gen, region),
                daemon=True,
            ).start()

        try:
            self.root.after(30, start_ui)
        except (RuntimeError, tk.TclError):
            self._busy = False

    def trigger_self_test(self) -> None:
        """Translate a fixed English phrase — no OCR, proves pipeline works."""
        if self._busy or self._closed:
            return
        log.info("Self-test")
        _beep()
        self._busy = True
        src, tgt = "en", self._current_target()
        cx, cy = get_cursor_pos()
        x, y = cx + 40, cy + 40
        self.popup.show_loading(x, y)
        self.status.config(text="проверка…", fg=T.busy)

        def work() -> None:
            try:
                tr = self.translator.translate(
                    "Open the door carefully",
                    focus_word="door",
                    use_dictionary=True,
                    source_lang=src,
                    target_lang=tgt,
                    mode="both",
                )

                def ui() -> None:
                    self.popup.show_result(
                        x,
                        y,
                        translation=tr.translation or tr.word_translation,
                        error=tr.error,
                    )
                    msg = tr.translation or tr.word_translation or tr.error or "ok"
                    self.status.config(text=f"проверка OK · {msg[:60]}", fg=T.ok)

                self._ui(ui)
            except Exception as exc:  # noqa: BLE001
                log.exception("self-test failed")

                def ui_err() -> None:
                    self.popup.show_message(x, y, f"Ошибка проверки: {exc}")
                    self.status.config(text=f"ошибка — {exc}", fg=T.error)
                    self._notify("Ошибка проверки", str(exc))

                self._ui(ui_err)
            finally:
                self._busy = False

        threading.Thread(target=work, daemon=True).start()

    def trigger_translate(self) -> None:
        if self._busy or self._closed or self.region_selector.active:
            log.info("translate skipped busy=%s closed=%s", self._busy, self._closed)
            return
        self._busy = True
        self._popup_gen += 1
        gen = self._popup_gen
        x, y = get_cursor_pos()
        src = self._current_source()
        tgt = self._current_target()
        log.info("Translate at %s,%s %s→%s", x, y, src, tgt)

        try:
            self.popup.hide()
        except tk.TclError:
            pass

        self.status.config(text="обрабатываю…", fg=T.busy)

        def start_worker() -> None:
            if self._closed or gen != self._popup_gen:
                self._busy = False
                return
            # Ensure host is mapped for popup
            if self._tray_mode:
                try:
                    self.root.deiconify()
                    self.root.geometry("1x1+-32000+-32000")
                    self.root.attributes("-alpha", 0.0)
                except tk.TclError:
                    pass
            # Cursor-mode: approximate a region around the cursor for anchoring
            cw = self.config.capture_width
            ch = self.config.capture_height
            region = (x - cw // 2, y - ch // 2, cw, ch)
            self.popup.show_loading_over_region(*region)
            threading.Thread(
                target=self._worker,
                args=(x, y, src, tgt, None, gen, region),
                daemon=True,
            ).start()

        try:
            self.root.after(60, start_worker)
        except (RuntimeError, tk.TclError):
            self._busy = False

    def _worker(
        self,
        x: int,
        y: int,
        src: str,
        tgt: str,
        image: Image.Image | None = None,
        gen: int = 0,
        region: tuple[int, int, int, int] | None = None,
    ) -> None:
        try:
            if self._closed or gen != self._popup_gen:
                return
            if not self.ocr.ready:
                raise RuntimeError(self.ocr.load_error or "OCR не готов")

            # Auto: OCR tries installed packs + language guess
            ocr_lang = "auto" if src == AUTO_CODE else src
            if image is not None:
                raw = image
                if region is None:
                    region = (x, y, raw.width, raw.height)
            else:
                cap = capture_around_cursor(
                    x,
                    y,
                    width=self.config.capture_width,
                    height=self.config.capture_height,
                )
                raw = cap.image
                region = (cap.left, cap.top, cap.width, cap.height)

            # Upscale for OCR quality; map line boxes back to screen
            up = float(self.config.ocr_upscale or 1.0) or 1.0
            img = preprocess_for_ocr(raw, upscale=up)
            scale_back = up  # box coords in upscaled image → divide by this

            # Single OCR pass: full text + line boxes (was 2× winocr before)
            ocr_lang_use = ocr_lang
            detailed = self.ocr.recognize_detailed(img, lang=ocr_lang_use)
            ocr = detailed.result
            line_boxes = detailed.lines
            detected = ocr.used_lang if src == AUTO_CODE else src
            log.info(
                "OCR: %r (lang=%s, lines=%d, single-pass)",
                ocr.text,
                ocr.used_lang,
                len(line_boxes),
            )
            focus = (
                pick_focus_word(ocr.words, ocr.text, lang=detected) or ocr.primary_word
            )
            mode = self.config.translate_mode
            multi = len(line_boxes) >= 2

            # Parallel phrase MT for multi-line; full/word MT as needed
            from concurrent.futures import ThreadPoolExecutor, as_completed

            line_texts = [
                (lb, (lb.text or "").strip())
                for lb in line_boxes[:20]
                if len((lb.text or "").strip()) >= 2
            ]

            def _tr_phrase(text: str) -> str:
                try:
                    r = self.translator.translate(
                        text,
                        focus_word="",
                        use_dictionary=False,
                        source_lang=src,
                        target_lang=tgt,
                        mode="phrase",
                    )
                    return (r.translation or "").strip()
                except Exception:  # noqa: BLE001
                    return ""

            def _tr_full():
                return self.translator.translate(
                    full_future_text,
                    focus_word=focus if mode != "phrase" else "",
                    use_dictionary=self.config.use_dictionary and mode != "phrase",
                    source_lang=src,
                    target_lang=tgt,
                    mode=mode,
                )

            line_results: dict[str, str] = {}
            # Multi-line: only per-line phrase MT (was also doing full+dict = 2× work).
            # Single-line / word mode: one full translate.
            need_full = (not multi) or mode == "word" or not line_texts
            full_future_text = ocr.text or ""

            workers = min(6, max(1, len(line_texts) + (1 if need_full else 0)))
            with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="mt") as pool:
                futs = {}
                if multi and mode != "word":
                    for _lb, src_line in line_texts:
                        futs[pool.submit(_tr_phrase, src_line)] = ("line", src_line)
                if need_full and full_future_text.strip():
                    futs[pool.submit(_tr_full)] = ("full", full_future_text)

                tr = None
                for fut in as_completed(futs):
                    kind, key = futs[fut]
                    try:
                        val = fut.result()
                    except Exception:  # noqa: BLE001
                        val = None
                    if kind == "line" and isinstance(val, str):
                        line_results[key] = val
                    elif kind == "full":
                        tr = val

            if tr is None:
                if multi and mode != "word" and line_results:
                    from src.translator import TranslationResult

                    joined = " · ".join(
                        line_results[t]
                        for _lb, t in line_texts
                        if line_results.get(t)
                    )
                    tr = TranslationResult(
                        source_text=ocr.text or "",
                        translation=joined,
                        focus_word=focus,
                        word_translation="",
                        source_lang=src,
                        target_lang=tgt,
                        detected_lang=detected if src == AUTO_CODE else "",
                        mt_provider="parallel-lines",
                    )
                else:
                    tr = self.translator.translate(
                        ocr.text,
                        focus_word=focus,
                        use_dictionary=self.config.use_dictionary,
                        source_lang=src,
                        target_lang=tgt,
                        mode=mode,
                    )
            if tr.detected_lang:
                detected = tr.detected_lang
            log.info(
                "TR: %r / word %r / detected=%s / provider=%s",
                tr.translation,
                tr.word_translation,
                detected,
                tr.mt_provider,
            )

            if gen != self._popup_gen or self._closed:
                return

            vocab_src = detected if src == AUTO_CODE else src
            if self.config.save_vocabulary and tr.focus_word and (
                tr.word_translation or tr.translation
            ):
                self.vocab.add(
                    word=tr.focus_word,
                    translation=tr.word_translation or tr.translation,
                    source_lang=vocab_src,
                    target_lang=tgt,
                    context=tr.source_text,
                )

            rl, rt, rw, rh = region if region else (x, y, 200, 40)
            source_text = ocr.text or ""
            watch_lang = "auto" if src == AUTO_CODE else src
            if mode == "word":
                shown = tr.word_translation or tr.translation
            else:
                shown = tr.translation or tr.word_translation

            # Build auto-style pills: one per OCR line when multi-line selection
            pills: list[PopupLabel] = []
            if multi and mode != "word":
                for lb, src_line in line_texts:
                    line_shown = line_results.get(src_line) or ""
                    if not line_shown:
                        continue
                    pills.append(
                        PopupLabel(
                            text=line_shown,
                            screen_x=int(rl + lb.left / scale_back),
                            screen_y=int(rt + lb.top / scale_back),
                            width=max(8, int(lb.width / scale_back)),
                            height=max(8, int(lb.height / scale_back)),
                        )
                    )
            if not pills and shown:
                pills = [
                    PopupLabel(
                        text=shown,
                        screen_x=rl,
                        screen_y=rt,
                        width=max(8, rw),
                        height=max(8, rh),
                    )
                ]

            def ui() -> None:
                if gen != self._popup_gen or self._closed:
                    return
                # No translation for this place → show nothing (do not keep old popup)
                if not pills and not shown:
                    self.popup.hide()
                    self.status.config(
                        text=f"{tr.error or 'нет перевода'}",
                        fg=T.error,
                    )
                    return
                self.popup.auto_hide_seconds = self.config.auto_hide_seconds or 10.0
                self.popup.set_placement(
                    getattr(self.config, "popup_placement", "above")
                )
                # Pills at user-chosen placement (above / corner / …).
                self.popup.show_over_region(
                    rl,
                    rt,
                    rw,
                    rh,
                    shown or "",
                    source_text=source_text,
                    error=None,
                    ttl_seconds=self.config.auto_hide_seconds or 10.0,
                    watch_source=bool(source_text and pills),
                    ocr_lang=watch_lang,
                    ocr_engine=self.ocr,
                    labels=pills or None,
                )
                self._refresh_pair_label()
                summary = shown or (pills[0].text if pills else "") or "пусто"
                self.status.config(
                    text=f"{summary[:80]}",
                    fg=T.ok,
                )

            self._ui(ui)
        except Exception as exc:  # noqa: BLE001
            log.exception("worker failed")
            err = str(exc)

            def ui_err() -> None:
                if gen != self._popup_gen or self._closed:
                    return
                if region:
                    self.popup.show_over_region(
                        region[0],
                        region[1],
                        region[2],
                        region[3],
                        "",
                        error=f"Ошибка: {err}",
                        watch_source=False,
                        ttl_seconds=5.0,
                    )
                else:
                    self.popup.show_message(x, y, f"Ошибка: {err}")
                self.status.config(text=f"ошибка — {err}", fg=T.error)

            self._ui(ui_err)
        finally:
            self._busy = False

    def show_vocabulary(self) -> None:
        if self._closed:
            return
        self.show_from_tray()
        if self._vocab_win is not None:
            try:
                if self._vocab_win.winfo_exists():
                    self._vocab_win.lift()
                    self._refresh_vocab_list()
                    return
            except tk.TclError:
                pass

        win = tk.Toplevel(self.root)
        win.title("История слов")
        win.geometry("540x460")
        win.configure(bg=T.bg)
        self._vocab_win = win

        head = tk.Frame(win, bg=T.bg)
        head.pack(fill="x", padx=16, pady=(16, 8))
        tk.Label(
            head,
            text="История слов",
            bg=T.bg,
            fg=T.text,
            font=font(14, bold=True),
        ).pack(side="left")
        tk.Label(
            head,
            text="встречались при переводе",
            bg=T.bg,
            fg=T.text_muted,
            font=font(9),
        ).pack(side="left", padx=(10, 0), pady=(4, 0))

        frame = tk.Frame(
            win,
            bg=T.surface,
            highlightbackground=T.border,
            highlightthickness=1,
        )
        frame.pack(fill="both", expand=True, padx=16, pady=6)

        scroll = tk.Scrollbar(frame, troughcolor=T.surface, bg=T.surface_3)
        scroll.pack(side="right", fill="y", padx=(0, 4), pady=4)
        self._vocab_list = tk.Listbox(
            frame,
            bg=T.surface,
            fg=T.text,
            selectbackground=T.accent_dim,
            selectforeground=T.text,
            font=font(10, mono=True),
            yscrollcommand=scroll.set,
            activestyle="none",
            bd=0,
            highlightthickness=0,
            relief="flat",
        )
        self._vocab_list.pack(side="left", fill="both", expand=True, padx=8, pady=8)
        scroll.config(command=self._vocab_list.yview)

        bar = tk.Frame(win, bg=T.bg)
        bar.pack(fill="x", padx=16, pady=(8, 16))
        AccentButton(bar, text="Обновить", command=self._refresh_vocab_list).pack(
            side="left"
        )
        DangerButton(bar, text="Очистить", command=self._clear_vocab).pack(
            side="left", padx=8
        )
        GhostButton(bar, text="Закрыть", command=win.destroy).pack(side="right")

        win.protocol("WM_DELETE_WINDOW", win.destroy)
        self._refresh_vocab_list()

    def _refresh_vocab_list(self) -> None:
        if not hasattr(self, "_vocab_list"):
            return
        try:
            self._vocab_list.delete(0, tk.END)
        except tk.TclError:
            return
        for e in self.vocab.list_entries(300):
            line = (
                f"{e.word} → {e.translation}  "
                f"[{e.source_lang}→{e.target_lang}]  ×{e.count}  {e.last_seen}"
            )
            self._vocab_list.insert(tk.END, line)
        self._refresh_pair_label()

    def _clear_vocab(self) -> None:
        if messagebox.askyesno("История", "Очистить всю историю слов?"):
            self.vocab.clear()
            self._refresh_vocab_list()

    def quit_app(self) -> None:
        if self._closed:
            return
        log.info("Quit")
        self._closed = True
        try:
            self.translator.flush_cache()
        except Exception:
            pass
        try:
            self.region_selector.close()
        except Exception:
            pass
        try:
            if self.auto_service.enabled:
                self.auto_service.stop()
        except Exception:
            pass
        try:
            if self._hotkeys:
                self._hotkeys.stop()
                self._hotkeys = None
        except Exception:
            pass
        try:
            if self._tray:
                self._tray.stop()
        except Exception:
            pass
        try:
            self._save_config_safe()
        except Exception:
            pass
        try:
            self.popup.hide()
        except Exception:
            pass
        try:
            self.ocr.shutdown()
        except Exception:
            pass
        try:
            si = self._single_instance
            if si is not None and getattr(si, "release", None):
                si.release()
        except Exception:
            pass
        try:
            self.root.destroy()
        except tk.TclError:
            pass

    def run(self) -> None:
        log.info("Mainloop start")
        self.root.mainloop()
        log.info("Mainloop end")


def main() -> int:
    enable_dpi_awareness()
    log.info("=== Game Hover Translate starting ===")

    from src.single_instance import SingleInstance

    guard = SingleInstance()
    if not guard.try_become_primary():
        # Already running: wake the tray instance and exit quietly
        ok = guard.notify_primary()
        log.info("Exit secondary process (wake_ok=%s)", ok)
        guard.release()
        return 0

    config = AppConfig.load()
    try:
        app = GameHoverApp(config, single_instance=guard)
    except Exception as exc:  # noqa: BLE001
        log.exception("Failed to start")
        try:
            guard.release()
        except Exception:
            pass
        try:
            root = tk.Tk()
            root.withdraw()
            messagebox.showerror("Game Hover Translate", f"Не удалось запустить:\n{exc}")
        except Exception:
            pass
        return 1
    try:
        app.run()
    finally:
        try:
            guard.release()
        except Exception:
            pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
