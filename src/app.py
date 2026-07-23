from __future__ import annotations

import ctypes
import sys
import threading
import tkinter as tk
from collections.abc import Callable
from tkinter import messagebox, ttk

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
from src.region_select import RegionSelection, RegionSelector
from src.tray_icon import TrayController
from src.translator import Translator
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


class GameHoverApp:
    def __init__(self, config: AppConfig) -> None:
        self.config = config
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
        self.root.configure(bg="#121218")
        self.root.protocol("WM_DELETE_WINDOW", self._on_window_close)
        # Always open centered on the PRIMARY monitor (avoid off-screen)
        self.root.update_idletasks()
        ww, wh = 500, 680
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
                lambda: self._set_status_safe(msg, "#8ab4ff")
            ),
            ui_call=self._ui,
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

        log.info("App initialized (start_in_tray=%s)", config.start_in_tray)

    def _force_show_window(self) -> None:
        try:
            # Re-center in case of multi-monitor weirdness
            ww, wh = 500, 680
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
        style = ttk.Style(self.root)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        style.configure(
            "Lang.TCombobox",
            fieldbackground="#1a1a22",
            background="#1a1a22",
            foreground="#e0e0e8",
            arrowcolor="#8ab4ff",
        )
        style.map(
            "Lang.TCombobox",
            fieldbackground=[("readonly", "#1a1a22")],
            foreground=[("readonly", "#e0e0e8")],
        )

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

    def _set_status_safe(self, msg: str, color: str = "#808090") -> None:
        try:
            if hasattr(self, "status") and self.status.winfo_exists():
                self.status.config(text=f"Статус: {msg}", fg=color)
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
        pad = {"padx": 16, "pady": 3}
        title = tk.Label(
            self.root,
            text="Game Hover Translate",
            bg="#121218",
            fg="#8ab4ff",
            font=("Segoe UI", 16, "bold"),
        )
        title.pack(anchor="w", padx=16, pady=(12, 2))

        tk.Label(
            self.root,
            text="Если окна не видно — смотри значок в трее (возле часов)",
            bg="#121218",
            fg="#a0a0b0",
            font=("Segoe UI", 10),
            justify="left",
        ).pack(anchor="w", **pad)

        lang_frame = tk.Frame(self.root, bg="#1a1a22")
        lang_frame.pack(fill="x", padx=16, pady=(6, 4))

        tk.Label(
            lang_frame, text="Язык в игре", bg="#1a1a22", fg="#808090", font=("Segoe UI", 9)
        ).grid(row=0, column=0, sticky="w", padx=10, pady=(8, 2))
        tk.Label(
            lang_frame, text="Язык перевода", bg="#1a1a22", fg="#808090", font=("Segoe UI", 9)
        ).grid(row=0, column=2, sticky="w", padx=10, pady=(8, 2))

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

        self.source_combo = ttk.Combobox(
            lang_frame,
            textvariable=self.source_var,
            values=self._source_labels,
            state="readonly",
            width=26,
            style="Lang.TCombobox",
        )
        self.source_combo.grid(row=1, column=0, sticky="ew", padx=(10, 4), pady=(0, 8))
        self.source_combo.bind("<<ComboboxSelected>>", self._on_langs_changed)

        tk.Button(
            lang_frame,
            text="⇄",
            command=self._swap_languages,
            bg="#2a3a5c",
            fg="#ffffff",
            relief="flat",
            width=3,
            cursor="hand2",
            font=("Segoe UI", 12, "bold"),
        ).grid(row=1, column=1, padx=4, pady=(0, 8))

        self.target_combo = ttk.Combobox(
            lang_frame,
            textvariable=self.target_var,
            values=self._target_labels,
            state="readonly",
            width=26,
            style="Lang.TCombobox",
        )
        self.target_combo.grid(row=1, column=2, sticky="ew", padx=(4, 10), pady=(0, 8))
        self.target_combo.bind("<<ComboboxSelected>>", self._on_langs_changed)
        lang_frame.columnconfigure(0, weight=1)
        lang_frame.columnconfigure(2, weight=1)

        self.pair_label = tk.Label(
            self.root, text="", bg="#121218", fg="#b8f0c8", font=("Segoe UI", 9), anchor="w"
        )
        self.pair_label.pack(fill="x", padx=16)
        self._refresh_pair_label()

        opts = tk.Frame(self.root, bg="#1a1a22")
        opts.pack(fill="x", padx=16, pady=6)

        tk.Label(
            opts, text="Режим перевода", bg="#1a1a22", fg="#808090", font=("Segoe UI", 9)
        ).grid(row=0, column=0, sticky="w", padx=10, pady=(8, 2))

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
        mode_combo = ttk.Combobox(
            opts,
            textvariable=self.mode_var,
            values=list(mode_labels.values()),
            state="readonly",
            width=22,
            style="Lang.TCombobox",
        )
        mode_combo.grid(row=1, column=0, sticky="w", padx=10, pady=(0, 8))
        mode_combo.bind("<<ComboboxSelected>>", self._on_mode_changed)

        self.close_tray_var = tk.BooleanVar(value=self.config.close_to_tray)
        self.offline_var = tk.BooleanVar(value=self.config.prefer_offline_dict)
        self.vocab_var = tk.BooleanVar(value=self.config.save_vocabulary)

        tk.Checkbutton(
            opts,
            text="Сворачивать в трей (крестик)",
            variable=self.close_tray_var,
            command=self._on_options_changed,
            bg="#1a1a22",
            fg="#e0e0e8",
            selectcolor="#2a2a35",
            activebackground="#1a1a22",
            activeforeground="#ffffff",
            font=("Segoe UI", 9),
        ).grid(row=1, column=1, sticky="w", padx=8, pady=(0, 8))

        tk.Checkbutton(
            opts,
            text="Офлайн-словарь",
            variable=self.offline_var,
            command=self._on_options_changed,
            bg="#1a1a22",
            fg="#e0e0e8",
            selectcolor="#2a2a35",
            activebackground="#1a1a22",
            activeforeground="#ffffff",
            font=("Segoe UI", 9),
        ).grid(row=2, column=0, sticky="w", padx=10, pady=(0, 8))

        tk.Checkbutton(
            opts,
            text="Сохранять историю слов",
            variable=self.vocab_var,
            command=self._on_options_changed,
            bg="#1a1a22",
            fg="#e0e0e8",
            selectcolor="#2a2a35",
            activebackground="#1a1a22",
            activeforeground="#ffffff",
            font=("Segoe UI", 9),
        ).grid(row=2, column=1, sticky="w", padx=8, pady=(0, 8))

        self.auto_var = tk.BooleanVar(value=False)
        tk.Checkbutton(
            opts,
            text="Авто-перевод (live) · только в играх",
            variable=self.auto_var,
            command=self._on_auto_checkbox,
            bg="#1a1a22",
            fg="#b8f0c8",
            selectcolor="#2a2a35",
            activebackground="#1a1a22",
            activeforeground="#ffffff",
            font=("Segoe UI", 9, "bold"),
        ).grid(row=3, column=0, columnspan=2, sticky="w", padx=10, pady=(0, 8))

        self.ocr_warn = tk.Label(
            self.root,
            text="",
            bg="#121218",
            fg="#ffcc80",
            font=("Segoe UI", 9),
            anchor="w",
            wraplength=440,
            justify="left",
        )
        self.ocr_warn.pack(fill="x", padx=16, pady=(2, 0))

        self._build_hotkey_ui()

        tips = (
            "1. Выдели область или наведи курсор — OCR + перевод\n"
            "2. Повтор основной комбинации закрывает подпись\n"
            "3. Авто-перевод работает только в играх (не на рабочем столе)\n"
            "4. Лучше Borderless/Windowed (не Exclusive Fullscreen)"
        )
        self.tips_label = tk.Label(
            self.root,
            text=tips,
            bg="#1a1a22",
            fg="#e0e0e8",
            font=("Segoe UI", 9),
            justify="left",
            padx=12,
            pady=8,
        )
        self.tips_label.pack(fill="x", padx=16, pady=6)

        self.status = tk.Label(
            self.root,
            text="Статус: загрузка…",
            bg="#121218",
            fg="#808090",
            font=("Segoe UI", 9),
            anchor="w",
            wraplength=440,
            justify="left",
        )
        self.status.pack(fill="x", padx=16, pady=(2, 6))

        btn_row = tk.Frame(self.root, bg="#121218")
        btn_row.pack(fill="x", padx=16, pady=(0, 6))

        for text, cmd, color in [
            ("Проверка", self.trigger_self_test, "#5a4a2a"),
            ("Выделить", lambda: self.trigger_region_select(keep_window=True), "#2a4a3c"),
            ("Под курсором", self.trigger_translate, "#2a3a5c"),
            ("Авто ON/OFF", self.toggle_auto_translate, "#2a5a4a"),
            ("История", self.show_vocabulary, "#3a2a4c"),
            ("В трей", self.hide_to_tray, "#2a2a35"),
        ]:
            tk.Button(
                btn_row,
                text=text,
                command=cmd,
                bg=color,
                fg="#ffffff",
                relief="flat",
                padx=6,
                pady=6,
                cursor="hand2",
            ).pack(side="left", padx=(0, 5))

        tk.Button(
            btn_row,
            text="Выход",
            command=self.quit_app,
            bg="#4a2a2a",
            fg="#ffffff",
            relief="flat",
            padx=8,
            pady=6,
            cursor="hand2",
        ).pack(side="right")

        self.root.after(100, self._update_ocr_warning)

    def _build_hotkey_ui(self) -> None:
        """Editable global hotkey rows in the settings window."""
        frame = tk.Frame(self.root, bg="#1a1a22")
        frame.pack(fill="x", padx=16, pady=(6, 2))

        tk.Label(
            frame,
            text="Горячие клавиши (клик «Сменить» → нажми комбинацию)",
            bg="#1a1a22",
            fg="#808090",
            font=("Segoe UI", 9),
        ).grid(row=0, column=0, columnspan=3, sticky="w", padx=10, pady=(8, 4))

        # attr name on AppConfig → (label text, display Label widget)
        self._hotkey_fields: list[tuple[str, str]] = [
            ("hotkey", "Выделить область"),
            ("region_hotkey", "Под курсором"),
            ("auto_hotkey", "Авто-перевод"),
        ]
        self._hotkey_value_labels: dict[str, tk.Label] = {}

        for i, (attr, title) in enumerate(self._hotkey_fields, start=1):
            tk.Label(
                frame,
                text=title,
                bg="#1a1a22",
                fg="#e0e0e8",
                font=("Segoe UI", 9),
            ).grid(row=i, column=0, sticky="w", padx=10, pady=3)

            val = tk.Label(
                frame,
                text=format_hotkey_display(getattr(self.config, attr)),
                bg="#252530",
                fg="#8ab4ff",
                font=("Segoe UI", 9, "bold"),
                padx=8,
                pady=4,
                width=18,
                anchor="center",
            )
            val.grid(row=i, column=1, sticky="ew", padx=4, pady=3)
            self._hotkey_value_labels[attr] = val

            tk.Button(
                frame,
                text="Сменить",
                command=lambda a=attr: self._start_hotkey_capture(a),
                bg="#2a3a5c",
                fg="#ffffff",
                relief="flat",
                padx=8,
                pady=2,
                cursor="hand2",
                font=("Segoe UI", 8),
            ).grid(row=i, column=2, sticky="e", padx=(4, 10), pady=3)

        frame.columnconfigure(1, weight=1)

        tk.Label(
            frame,
            text="Esc — отмена смены · не используй Ctrl+Shift+S (скриншот Windows)",
            bg="#1a1a22",
            fg="#606070",
            font=("Segoe UI", 8),
        ).grid(row=len(self._hotkey_fields) + 1, column=0, columnspan=3, sticky="w", padx=10, pady=(2, 8))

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
        win.configure(bg="#121218")
        win.resizable(False, False)
        win.transient(self.root)
        win.attributes("-topmost", True)
        win.geometry("360x160")
        try:
            win.grab_set()
        except tk.TclError:
            pass

        tk.Label(
            win,
            text=f"Новая комбинация: {title}",
            bg="#121218",
            fg="#8ab4ff",
            font=("Segoe UI", 11, "bold"),
        ).pack(anchor="w", padx=16, pady=(16, 4))
        tk.Label(
            win,
            text=f"Сейчас: {current}\nНажми новую комбинацию (Esc — отмена)",
            bg="#121218",
            fg="#c0c0c8",
            font=("Segoe UI", 9),
            justify="left",
        ).pack(anchor="w", padx=16, pady=4)
        preview = tk.Label(
            win,
            text="…",
            bg="#1a1a22",
            fg="#b8f0c8",
            font=("Segoe UI", 12, "bold"),
            padx=12,
            pady=8,
        )
        preview.pack(fill="x", padx=16, pady=(8, 12))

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
                text=f"Статус: {title} → {format_hotkey_display(norm)}",
                fg="#80d0a0",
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
            text=f"Статус: пара · {display_name(src)} → {display_name(tgt)}",
            fg="#80d0a0",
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
                    fg="#8ab4ff",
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
            fg="#ffcc80",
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
                    text=f"Статус: готов · OCR: {tags} · offline {core}+{user}",
                    fg="#80d0a0",
                )
            else:
                self.status.config(
                    text=f"Статус: OCR ошибка — {self.ocr.load_error}",
                    fg="#ff8a80",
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
                    f"Статус: hotkeys OK · "
                    f"{format_hotkey_display(self.config.hotkey)} / "
                    f"{format_hotkey_display(self.config.region_hotkey)} / "
                    f"{format_hotkey_display(self.config.auto_hotkey)}"
                ),
                fg="#80d0a0",
            )
        except Exception as exc:  # noqa: BLE001
            log.exception("Hotkeys failed: %s", exc)
            self._hotkeys = None
            self.status.config(
                text=f"Статус: hotkeys не работают ({exc}). Используй кнопки в окне.",
                fg="#ff8a80",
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
                text=f"Статус: трей недоступен ({exc}), окно остаётся открытым",
                fg="#ffcc80",
            )

    def _auto_translate_line(self, text: str) -> str:
        """Phrase-only translate for live overlays (uses cache inside Translator)."""
        tr = self.translator.translate(
            text,
            focus_word="",
            use_dictionary=self.config.use_dictionary,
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
                    text="Статус: авто ON · только в играх (не рабочий стол)",
                    fg="#80d0a0",
                )
                self._notify(
                    "Авто-перевод",
                    "ON — только в играх. На рабочем столе и в браузере пауза. Повтор = OFF.",
                )
            else:
                self.status.config(
                    text="Статус: авто-перевод ON · любое foreground-окно",
                    fg="#80d0a0",
                )
                self._notify("Авто-перевод", "ON — подписи над текстом. Повтор hotkey = OFF.")
        else:
            self.status.config(text="Статус: авто-перевод OFF", fg="#c8c880")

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
        self.status.config(text="Статус: в трее · hotkeys активны", fg="#80d0a0")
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
                        text=f"Статус: ошибка выделения — {exc}", fg="#ff8a80"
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
            self.status.config(text="Статус: выделение отменено", fg="#c8c880")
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
        self.status.config(text="Статус: проверка…", fg="#c8c880")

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
                    self.status.config(text=f"Статус: проверка OK · {msg[:60]}", fg="#80d0a0")

                self._ui(ui)
            except Exception as exc:  # noqa: BLE001
                log.exception("self-test failed")

                def ui_err() -> None:
                    self.popup.show_message(x, y, f"Ошибка проверки: {exc}")
                    self.status.config(text=f"Статус: ошибка — {exc}", fg="#ff8a80")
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

        self.status.config(text="Статус: обрабатываю…", fg="#c8c880")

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

            ocr_lang_use = ocr_lang
            line_boxes = self.ocr.recognize_lines(img, lang=ocr_lang_use)
            # Full-text pass for focus word / vocabulary / presence check
            ocr = self.ocr.recognize(img, lang=ocr_lang_use)
            detected = ocr.used_lang if src == AUTO_CODE else src
            log.info(
                "OCR: %r (lang=%s, lines=%d)",
                ocr.text,
                ocr.used_lang,
                len(line_boxes),
            )
            focus = (
                pick_focus_word(ocr.words, ocr.text, lang=detected) or ocr.primary_word
            )
            tr = self.translator.translate(
                ocr.text,
                focus_word=focus,
                use_dictionary=self.config.use_dictionary,
                source_lang=src,
                target_lang=tgt,
                mode=self.config.translate_mode,
            )
            if tr.detected_lang:
                detected = tr.detected_lang
            log.info(
                "TR: %r / word %r / detected=%s",
                tr.translation,
                tr.word_translation,
                detected,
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
            mode = self.config.translate_mode
            if mode == "word":
                shown = tr.word_translation or tr.translation
            else:
                shown = tr.translation or tr.word_translation

            # Build auto-style pills: one per OCR line when multi-line selection
            pills: list[PopupLabel] = []
            if len(line_boxes) >= 2:
                for lb in line_boxes[:20]:
                    src_line = (lb.text or "").strip()
                    if len(src_line) < 2:
                        continue
                    try:
                        line_tr = self.translator.translate(
                            src_line,
                            focus_word="",
                            use_dictionary=self.config.use_dictionary,
                            source_lang=src,
                            target_lang=tgt,
                            mode="phrase",
                        )
                        line_shown = (line_tr.translation or "").strip()
                    except Exception:  # noqa: BLE001
                        line_shown = ""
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
                        text=f"Статус: {tr.error or 'нет перевода'}",
                        fg="#ff8a80",
                    )
                    return
                self.popup.auto_hide_seconds = self.config.auto_hide_seconds or 10.0
                # Pills above the selection (same look as auto-translate).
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
                    text=f"Статус: {summary[:80]}",
                    fg="#80d0a0",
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
                self.status.config(text=f"Статус: ошибка — {err}", fg="#ff8a80")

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
        win.geometry("520x420")
        win.configure(bg="#121218")
        self._vocab_win = win

        tk.Label(
            win,
            text="Выученные / встреченные слова",
            bg="#121218",
            fg="#8ab4ff",
            font=("Segoe UI", 13, "bold"),
        ).pack(anchor="w", padx=12, pady=(12, 4))

        frame = tk.Frame(win, bg="#121218")
        frame.pack(fill="both", expand=True, padx=12, pady=6)

        scroll = tk.Scrollbar(frame)
        scroll.pack(side="right", fill="y")
        self._vocab_list = tk.Listbox(
            frame,
            bg="#1a1a22",
            fg="#e0e0e8",
            selectbackground="#2a3a5c",
            font=("Consolas", 10),
            yscrollcommand=scroll.set,
            activestyle="none",
        )
        self._vocab_list.pack(side="left", fill="both", expand=True)
        scroll.config(command=self._vocab_list.yview)

        bar = tk.Frame(win, bg="#121218")
        bar.pack(fill="x", padx=12, pady=(0, 12))
        tk.Button(
            bar,
            text="Обновить",
            command=self._refresh_vocab_list,
            bg="#2a3a5c",
            fg="#fff",
            relief="flat",
            padx=10,
            pady=4,
            cursor="hand2",
        ).pack(side="left")
        tk.Button(
            bar,
            text="Очистить",
            command=self._clear_vocab,
            bg="#4a2a2a",
            fg="#fff",
            relief="flat",
            padx=10,
            pady=4,
            cursor="hand2",
        ).pack(side="left", padx=8)
        tk.Button(
            bar,
            text="Закрыть",
            command=win.destroy,
            bg="#2a2a35",
            fg="#ccc",
            relief="flat",
            padx=10,
            pady=4,
            cursor="hand2",
        ).pack(side="right")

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
    config = AppConfig.load()
    try:
        app = GameHoverApp(config)
    except Exception as exc:  # noqa: BLE001
        log.exception("Failed to start")
        try:
            root = tk.Tk()
            root.withdraw()
            messagebox.showerror("Game Hover Translate", f"Не удалось запустить:\n{exc}")
        except Exception:
            pass
        return 1
    app.run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
