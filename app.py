# -*- coding: utf-8 -*-
"""GTA VI (VODKA / Xbox) Save Editor — простой графический редактор денег и отношений."""

from __future__ import annotations

import ctypes
import os
import queue
import subprocess
import sys
import threading
import tkinter as tk
from datetime import datetime
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from typing import Any, Dict, List, Optional

import save_core

# Enable High-DPI sharpness on Windows 10/11
if sys.platform == "win32":
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


# Color palette (modern dark UI)
BG = "#14161c"
CARD = "#1e212b"
CARD_ALT = "#262a36"
BORDER = "#323747"
FG = "#f1f5f9"
MUTED = "#94a3b8"
ACCENT = "#f97316"
ACCENT_HOVER = "#ea580c"
BTN_BG = "#2d3242"
BTN_HOVER = "#3b4256"
SUCCESS = "#22c55e"
WARN = "#facc15"
DANGER = "#ef4444"


def parse_int_input(raw: str, label: str, min_val: int, max_val: int) -> int:
    cleaned = raw.strip().replace(" ", "").replace("\u00a0", "").replace(",", "").replace("$", "")
    if not cleaned:
        raise ValueError(f"Поле «{label}» не может быть пустым.")
    try:
        val = int(cleaned)
    except ValueError:
        raise ValueError(f"Поле «{label}» должно содержать целое число.")
    if val < min_val or val > max_val:
        raise ValueError(f"Значение «{label}» должно быть в диапазоне от {min_val:,} до {max_val:,}.")
    return val


def parse_float_input(raw: str, label: str, min_val: float, max_val: float) -> float:
    cleaned = raw.strip().replace(" ", "").replace("\u00a0", "").replace(",", ".")
    if not cleaned:
        raise ValueError(f"Поле «{label}» не может быть пустым.")
    try:
        val = float(cleaned)
    except ValueError:
        raise ValueError(f"Поле «{label}» должно содержать число (например, 4.0 или -25).")
    if val < min_val or val > max_val:
        raise ValueError(f"Значение «{label}» должно быть в диапазоне от {min_val:g} до {max_val:+g}.")
    return val


def fmt_num(n: int) -> str:
    return f"{n:,}".replace(",", " ")


CUSTOM_PRESET_LABEL = "Своё значение"


class SaveEditorApp(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        self.title("GTA VI Save Editor — Деньги, Отношения, Профиль и Тело")
        self.geometry("1200x880")
        self.minsize(1000, 660)
        self.configure(bg=BG)

        self._q: "queue.Queue[tuple]" = queue.Queue()
        self._busy = False
        self._saves_dir: Optional[Path] = None
        self._slots: List[save_core.SaveSlotSummary] = []
        self._loaded: Optional[save_core.LoadedSave] = None
        self._updating_ui = False

        # Tk variables
        self.folder_var = tk.StringVar()
        self.status_var = tk.StringVar(value="Готово")

        self.slot_header_var = tk.StringVar(value="Выберите сохранение слева")
        self.slot_sub_var = tk.StringVar(value="")

        self.lucia_cash_var = tk.StringVar()
        self.jason_cash_var = tk.StringVar()
        self.bank_var = tk.StringVar()
        self.bank_black_var = tk.BooleanVar(value=False)
        self.savings_var = tk.StringVar()
        self.stash_var = tk.StringVar()

        self.rel_score_var = tk.IntVar(value=0)
        self.rel_score_text = tk.StringVar(value="0")
        self.rel_level_var = tk.StringVar()
        self.rel_auto_level_var = tk.BooleanVar(value=True)
        self.rel_unlock_var = tk.BooleanVar(value=False)
        self.rel_info_var = tk.StringVar(value="")

        self._profile_vars: Dict[str, Dict[str, tk.StringVar]] = {}
        for who in ("lucia", "jason"):
            self._profile_vars[who] = {
                "preset": tk.StringVar(value=CUSTOM_PRESET_LABEL),
                "score": tk.StringVar(value="0.00"),
                "level": tk.StringVar(value=save_core.PROFILE_LEVEL_LABELS[0]),
                "hint": tk.StringVar(value="—"),
            }

        self._body_vars: Dict[str, Dict[str, tk.StringVar]] = {}
        for who in ("lucia", "jason"):
            self._body_vars[who] = {
                "muscle": tk.StringVar(value=save_core.MUSCLE_LABELS[who][0]),
                "weight": tk.StringVar(value=save_core.WEIGHT_LABELS[0]),
                "hint": tk.StringVar(value="—"),
            }

        self._setup_styles()
        self._build_ui()
        self._set_editor_enabled(False)

        # Auto-detect VODKA saves on startup
        self.after(50, self._auto_init)
        self.after(80, self._poll_queue)

    def _setup_styles(self) -> None:
        style = ttk.Style(self)
        style.theme_use("clam")

        style.configure(".", background=BG, foreground=FG, font=("Segoe UI", 10))
        style.configure("TFrame", background=BG)
        style.configure("Card.TFrame", background=CARD)
        style.configure("TLabel", background=BG, foreground=FG)
        style.configure("Card.TLabel", background=CARD, foreground=FG)
        style.configure("Muted.TLabel", background=CARD, foreground=MUTED, font=("Segoe UI", 9))
        style.configure("MutedBg.TLabel", background=BG, foreground=MUTED, font=("Segoe UI", 9))
        style.configure("Title.TLabel", background=CARD, foreground=FG, font=("Segoe UI", 13, "bold"))
        style.configure("Section.TLabel", background=CARD, foreground=ACCENT, font=("Segoe UI", 10, "bold"))

        style.configure(
            "TButton",
            background=BTN_BG,
            foreground=FG,
            borderwidth=0,
            padding=(12, 6),
            font=("Segoe UI", 9),
        )
        style.map(
            "TButton",
            background=[("active", BTN_HOVER), ("disabled", "#1c1f28")],
            foreground=[("disabled", "#64748b")],
        )

        style.configure(
            "Small.TButton",
            background=BTN_BG,
            foreground=FG,
            borderwidth=0,
            padding=(8, 4),
            font=("Segoe UI", 8),
        )
        style.map("Small.TButton", background=[("active", BTN_HOVER), ("disabled", "#1c1f28")])

        style.configure(
            "Accent.TButton",
            background=ACCENT,
            foreground="#ffffff",
            borderwidth=0,
            padding=(18, 9),
            font=("Segoe UI", 10, "bold"),
        )
        style.map(
            "Accent.TButton",
            background=[("active", ACCENT_HOVER), ("disabled", "#5c341d")],
            foreground=[("disabled", "#cbd5e1")],
        )

        style.configure(
            "TEntry",
            fieldbackground=CARD_ALT,
            foreground=FG,
            insertcolor=FG,
            bordercolor=BORDER,
            lightcolor=BORDER,
            darkcolor=BORDER,
            padding=(6, 4),
        )
        style.map("TEntry", fieldbackground=[("disabled", "#1a1d26")], foreground=[("disabled", "#64748b")])

        style.configure(
            "TCombobox",
            fieldbackground=CARD_ALT,
            background=BTN_BG,
            foreground=FG,
            arrowcolor=FG,
            bordercolor=BORDER,
            padding=(6, 4),
        )
        style.map(
            "TCombobox",
            fieldbackground=[("readonly", CARD_ALT), ("disabled", "#1a1d26")],
            foreground=[("readonly", FG), ("disabled", "#64748b")],
        )

        style.configure("Card.TCheckbutton", background=CARD, foreground=FG, font=("Segoe UI", 9))
        style.map("Card.TCheckbutton", background=[("active", CARD)], foreground=[("disabled", "#64748b")])

        style.configure(
            "Treeview",
            background=CARD,
            fieldbackground=CARD,
            foreground=FG,
            borderwidth=0,
            rowheight=28,
            font=("Segoe UI", 9),
        )
        style.configure(
            "Treeview.Heading",
            background=CARD_ALT,
            foreground=MUTED,
            borderwidth=0,
            font=("Segoe UI", 9, "bold"),
            padding=(6, 6),
        )
        style.map("Treeview", background=[("selected", "#334155")], foreground=[("selected", "#ffffff")])
        style.map("Treeview.Heading", background=[("active", BTN_BG)])

        style.configure("Horizontal.TScale", background=CARD, troughcolor=CARD_ALT)
        style.configure(
            "Horizontal.TProgressbar",
            troughcolor=CARD_ALT,
            background=ACCENT,
            borderwidth=0,
            thickness=6,
        )

    def _build_ui(self) -> None:
        # Top bar: folder selection
        top = ttk.Frame(self, padding=(14, 12, 14, 8))
        top.pack(fill="x")
        top.columnconfigure(1, weight=1)

        ttk.Label(top, text="Папка сохранений:", font=("Segoe UI", 9, "bold")).grid(row=0, column=0, sticky="w", padx=(0, 8))
        self.folder_entry = ttk.Entry(top, textvariable=self.folder_var)
        self.folder_entry.grid(row=0, column=1, sticky="ew", padx=(0, 8))
        self.folder_entry.bind("<Return>", lambda _e: self._scan_folder(Path(self.folder_var.get().strip())))

        self.btn_browse = ttk.Button(top, text="Выбрать папку...", command=self._browse_folder)
        self.btn_browse.grid(row=0, column=2, padx=(0, 6))
        self.btn_refresh = ttk.Button(top, text="Обновить", command=self._refresh_folder)
        self.btn_refresh.grid(row=0, column=3, padx=(0, 6))
        self.btn_open_backups = ttk.Button(top, text="Папка бэкапов", command=self._open_backups_folder)
        self.btn_open_backups.grid(row=0, column=4)

        # Main split area
        main = ttk.Frame(self, padding=(14, 4, 14, 8))
        main.pack(fill="both", expand=True)
        main.columnconfigure(0, weight=11)
        main.columnconfigure(1, weight=14)
        main.rowconfigure(0, weight=1)

        # LEFT PANEL: Save slots list
        left = ttk.Frame(main, style="Card.TFrame", padding=12)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 10))
        left.rowconfigure(1, weight=1)
        left.columnconfigure(0, weight=1)

        lhdr = ttk.Frame(left, style="Card.TFrame")
        lhdr.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 8))
        ttk.Label(lhdr, text="СОХРАНЕНИЯ", style="Section.TLabel").pack(side="left")
        self.slots_count_lbl = ttk.Label(lhdr, text="", style="Muted.TLabel")
        self.slots_count_lbl.pack(side="right")

        cols = ("slot", "title", "pct", "date")
        self.tree = ttk.Treeview(left, columns=cols, show="headings", selectmode="browse")
        self.tree.heading("slot", text="Слот", anchor="w")
        self.tree.heading("title", text="Миссия", anchor="w")
        self.tree.heading("pct", text="%", anchor="e")
        self.tree.heading("date", text="Дата", anchor="w")
        self.tree.column("slot", width=118, minwidth=95, stretch=False)
        self.tree.column("title", width=190, minwidth=120, stretch=True)
        self.tree.column("pct", width=58, minwidth=50, anchor="e", stretch=False)
        self.tree.column("date", width=112, minwidth=95, stretch=False)
        self.tree.grid(row=1, column=0, sticky="nsew")
        self.tree.bind("<<TreeviewSelect>>", self._on_select_slot)

        tsb = ttk.Scrollbar(left, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=tsb.set)
        tsb.grid(row=1, column=1, sticky="ns")

        ttk.Label(
            left,
            text="Совет: перед редактированием закройте игру. При каждом сохранении\n"
                 "автоматически создаётся резервная копия слота.",
            style="Muted.TLabel",
            justify="left",
        ).grid(row=2, column=0, columnspan=2, sticky="w", pady=(10, 0))

        # RIGHT PANEL: Scrollable container for editor cards + pinned action bar
        right_outer = ttk.Frame(main)
        right_outer.grid(row=0, column=1, sticky="nsew")
        right_outer.columnconfigure(0, weight=1)
        right_outer.rowconfigure(0, weight=1)

        self._right_canvas = tk.Canvas(right_outer, bg=BG, highlightthickness=0, borderwidth=0)
        self._right_canvas.grid(row=0, column=0, sticky="nsew")
        right_sb = ttk.Scrollbar(right_outer, orient="vertical", command=self._right_canvas.yview)
        self._right_canvas.configure(yscrollcommand=right_sb.set)
        right_sb.grid(row=0, column=1, sticky="ns")

        right = ttk.Frame(self._right_canvas)
        right.columnconfigure(0, weight=1)
        self._right_win_id = self._right_canvas.create_window((0, 0), window=right, anchor="nw")

        def _sync_scrollregion(_e=None) -> None:
            self._right_canvas.configure(scrollregion=self._right_canvas.bbox("all"))

        def _sync_canvas_width(e) -> None:
            self._right_canvas.itemconfigure(self._right_win_id, width=e.width)

        right.bind("<Configure>", _sync_scrollregion)
        self._right_canvas.bind("<Configure>", _sync_canvas_width)

        def _on_mousewheel(e) -> None:
            # Only scroll if content overflows canvas height
            if self._right_canvas.bbox("all") and self._right_canvas.bbox("all")[3] > self._right_canvas.winfo_height():
                self._right_canvas.yview_scroll(int(-1 * (e.delta / 120)), "units")

        self._right_canvas.bind_all("<MouseWheel>", _on_mousewheel)

        # Card 1: Selected slot info
        info_card = ttk.Frame(right, style="Card.TFrame", padding=(14, 12))
        info_card.grid(row=0, column=0, sticky="ew", pady=(0, 10))
        ttk.Label(info_card, textvariable=self.slot_header_var, style="Title.TLabel").pack(anchor="w")
        ttk.Label(info_card, textvariable=self.slot_sub_var, style="Muted.TLabel").pack(anchor="w", pady=(2, 0))

        # Card 2: Money
        money_card = ttk.Frame(right, style="Card.TFrame", padding=(14, 12))
        money_card.grid(row=1, column=0, sticky="ew", pady=(0, 10))
        money_card.columnconfigure(1, weight=1)

        ttk.Label(money_card, text="ДЕНЬГИ", style="Section.TLabel").grid(row=0, column=0, columnspan=4, sticky="w", pady=(0, 10))

        self._money_widgets: Dict[str, Dict[str, Any]] = {}
        rows_def = [
            ("lucia_cash", "Наличные Люсии ($):", self.lucia_cash_var),
            ("jason_cash", "Наличные Джейсона ($):", self.jason_cash_var),
            ("bank", "Счёт в банке BuckMe ($):", self.bank_var),
            ("savings", "Сбережения Family Savings ($):", self.savings_var),
            ("stash", "Заначка в убежище ($):", self.stash_var),
        ]
        r = 1
        for key, label_text, var in rows_def:
            lbl = ttk.Label(money_card, text=label_text, style="Card.TLabel")
            lbl.grid(row=r, column=0, sticky="w", pady=4, padx=(0, 10))
            ent = ttk.Entry(money_card, textvariable=var, width=18)
            ent.grid(row=r, column=1, sticky="ew", pady=4, padx=(0, 8))
            btn_max = ttk.Button(money_card, text="Макс", style="Small.TButton", command=lambda k=key: self._set_money_max(k))
            btn_max.grid(row=r, column=2, pady=4, padx=(0, 8))
            hint = ttk.Label(money_card, text="—", style="Muted.TLabel", width=22, anchor="w")
            hint.grid(row=r, column=3, sticky="w", pady=4)
            self._money_widgets[key] = {"label": lbl, "entry": ent, "btn": btn_max, "hint": hint, "var": var}
            r += 1
            if key == "bank":
                self.chk_black = ttk.Checkbutton(
                    money_card,
                    text="Повысить уровень BuckMe до Black (лимит $2 000 000)",
                    variable=self.bank_black_var,
                    style="Card.TCheckbutton",
                    command=self._on_black_toggle,
                )
                self.chk_black.grid(row=r, column=1, columnspan=3, sticky="w", pady=(0, 6))
                r += 1

        # Card 3: Relationship
        rel_card = ttk.Frame(right, style="Card.TFrame", padding=(14, 12))
        rel_card.grid(row=2, column=0, sticky="ew", pady=(0, 10))
        rel_card.columnconfigure(1, weight=1)

        ttk.Label(rel_card, text="ОТНОШЕНИЯ ДЖЕЙСОНА И ЛЮСИИ", style="Section.TLabel").grid(
            row=0, column=0, columnspan=4, sticky="w", pady=(0, 10)
        )

        ttk.Label(rel_card, text="Очки отношений:", style="Card.TLabel").grid(row=1, column=0, sticky="w", pady=4, padx=(0, 10))
        self.rel_scale = ttk.Scale(
            rel_card,
            from_=0,
            to=100,
            orient="horizontal",
            command=self._on_rel_slider,
        )
        self.rel_scale.grid(row=1, column=1, sticky="ew", pady=4, padx=(0, 8))

        self.rel_entry = ttk.Entry(rel_card, textvariable=self.rel_score_text, width=6, justify="center")
        self.rel_entry.grid(row=1, column=2, pady=4, padx=(0, 6))
        self.rel_entry.bind("<KeyRelease>", self._on_rel_entry_change)

        self.btn_rel_max = ttk.Button(rel_card, text="Макс", style="Small.TButton", command=self._set_rel_max)
        self.btn_rel_max.grid(row=1, column=3, pady=4)

        ttk.Label(rel_card, text="Уровень в игре:", style="Card.TLabel").grid(row=2, column=0, sticky="w", pady=6, padx=(0, 10))
        self.rel_combo = ttk.Combobox(
            rel_card,
            textvariable=self.rel_level_var,
            values=[save_core.REL_LEVEL_LABELS[i] for i in range(4)],
            state="readonly",
        )
        self.rel_combo.grid(row=2, column=1, columnspan=3, sticky="ew", pady=6)

        self.chk_rel_auto = ttk.Checkbutton(
            rel_card,
            text="Автоматически подбирать уровень по очкам (90+ = 4/4, 69–89 = 3/4)",
            variable=self.rel_auto_level_var,
            style="Card.TCheckbutton",
            command=self._on_rel_auto_toggle,
        )
        self.chk_rel_auto.grid(row=3, column=1, columnspan=3, sticky="w", pady=(2, 4))

        self.chk_rel_unlock = ttk.Checkbutton(
            rel_card,
            text="Снять сюжетную блокировку / отключение отношений (экспериментально)",
            variable=self.rel_unlock_var,
            style="Card.TCheckbutton",
        )
        self.chk_rel_unlock.grid(row=4, column=1, columnspan=3, sticky="w", pady=(0, 4))

        self.rel_info_lbl = ttk.Label(rel_card, textvariable=self.rel_info_var, style="Muted.TLabel")
        self.rel_info_lbl.grid(row=5, column=0, columnspan=4, sticky="w", pady=(4, 0))

        # Card 4: Criminal Profile (Lucia & Jason)
        prof_card = ttk.Frame(right, style="Card.TFrame", padding=(14, 12))
        prof_card.grid(row=3, column=0, sticky="ew", pady=(0, 10))
        prof_card.columnconfigure(1, weight=1)
        prof_card.columnconfigure(3, weight=1)

        ttk.Label(prof_card, text="КРИМИНАЛЬНЫЙ ПРОФИЛЬ (ОТ -100 ДО +10)", style="Section.TLabel").grid(
            row=0, column=0, columnspan=4, sticky="w", pady=(0, 8)
        )
        ttk.Label(prof_card, text="Персонаж", style="Muted.TLabel").grid(row=1, column=0, sticky="w", padx=(0, 8))
        ttk.Label(prof_card, text="Пресет", style="Muted.TLabel").grid(row=1, column=1, sticky="w", padx=(0, 8))
        ttk.Label(prof_card, text="Очки", style="Muted.TLabel").grid(row=1, column=2, sticky="w", padx=(0, 8))
        ttk.Label(prof_card, text="Уровень слома (0–3)", style="Muted.TLabel").grid(row=1, column=3, sticky="w")

        preset_labels = [CUSTOM_PRESET_LABEL] + [p[1] for p in save_core.PROFILE_PRESETS]
        level_labels = [save_core.PROFILE_LEVEL_LABELS[i] for i in range(4)]

        self._profile_widgets: Dict[str, Dict[str, Any]] = {}
        row_i = 2
        for who, ru_name in (("lucia", "Люсия:"), ("jason", "Джейсон:")):
            pv = self._profile_vars[who]
            ttk.Label(prof_card, text=ru_name, style="Card.TLabel", font=("Segoe UI", 10, "bold")).grid(
                row=row_i, column=0, sticky="w", pady=(6, 2), padx=(0, 8)
            )
            cb_preset = ttk.Combobox(
                prof_card,
                textvariable=pv["preset"],
                values=preset_labels,
                state="readonly",
                width=26,
            )
            cb_preset.grid(row=row_i, column=1, sticky="ew", pady=(6, 2), padx=(0, 8))
            cb_preset.bind("<<ComboboxSelected>>", lambda _e, w=who: self._on_profile_preset(w))

            ent_score = ttk.Entry(prof_card, textvariable=pv["score"], width=9, justify="center")
            ent_score.grid(row=row_i, column=2, sticky="ew", pady=(6, 2), padx=(0, 8))
            ent_score.bind("<KeyRelease>", lambda _e, w=who: self._on_profile_manual(w))

            cb_level = ttk.Combobox(
                prof_card,
                textvariable=pv["level"],
                values=level_labels,
                state="readonly",
                width=22,
            )
            cb_level.grid(row=row_i, column=3, sticky="ew", pady=(6, 2))
            cb_level.bind("<<ComboboxSelected>>", lambda _e, w=who: self._on_profile_manual(w))

            hint_lbl = ttk.Label(prof_card, textvariable=pv["hint"], style="Muted.TLabel")
            hint_lbl.grid(row=row_i + 1, column=1, columnspan=3, sticky="w", pady=(0, 4))

            self._profile_widgets[who] = {
                "preset": cb_preset,
                "score": ent_score,
                "level": cb_level,
                "hint": hint_lbl,
            }
            row_i += 2

        ttk.Label(
            prof_card,
            text="Выше — лучше (+4..+10 Профессионал, -25 Закалённый, -100 Психопат). Уровень 3 закрепляет «Неисправимый».",
            style="Muted.TLabel",
        ).grid(row=row_i, column=0, columnspan=4, sticky="w", pady=(2, 0))

        # Card 5: Body Physique (Muscle & Fat/Weight for Lucia & Jason)
        body_card = ttk.Frame(right, style="Card.TFrame", padding=(14, 12))
        body_card.grid(row=4, column=0, sticky="ew", pady=(0, 10))
        body_card.columnconfigure(1, weight=1)
        body_card.columnconfigure(2, weight=1)

        ttk.Label(body_card, text="ПАРАМЕТРЫ ТЕЛА (МЫШЦЫ И ЖИР)", style="Section.TLabel").grid(
            row=0, column=0, columnspan=3, sticky="w", pady=(0, 8)
        )
        ttk.Label(body_card, text="Персонаж", style="Muted.TLabel").grid(row=1, column=0, sticky="w", padx=(0, 10))
        ttk.Label(body_card, text="Мышцы (Сила)", style="Muted.TLabel").grid(row=1, column=1, sticky="w", padx=(0, 10))
        ttk.Label(body_card, text="Жир / Вес", style="Muted.TLabel").grid(row=1, column=2, sticky="w")

        weight_labels = [save_core.WEIGHT_LABELS[i] for i in range(4)]
        self._body_widgets: Dict[str, Dict[str, Any]] = {}
        brow = 2
        for who, ru_name in (("lucia", "Люсия:"), ("jason", "Джейсон:")):
            bv = self._body_vars[who]
            m_labels = [save_core.MUSCLE_LABELS[who][i] for i in sorted(save_core.MUSCLE_LABELS[who])]

            ttk.Label(body_card, text=ru_name, style="Card.TLabel", font=("Segoe UI", 10, "bold")).grid(
                row=brow, column=0, sticky="w", pady=(6, 2), padx=(0, 10)
            )
            cb_m = ttk.Combobox(body_card, textvariable=bv["muscle"], values=m_labels, state="readonly")
            cb_m.grid(row=brow, column=1, sticky="ew", pady=(6, 2), padx=(0, 10))
            cb_m.bind("<<ComboboxSelected>>", lambda _e, w=who: self._on_body_change(w))

            cb_w = ttk.Combobox(body_card, textvariable=bv["weight"], values=weight_labels, state="readonly")
            cb_w.grid(row=brow, column=2, sticky="ew", pady=(6, 2))
            cb_w.bind("<<ComboboxSelected>>", lambda _e, w=who: self._on_body_change(w))

            bhint = ttk.Label(body_card, textvariable=bv["hint"], style="Muted.TLabel")
            bhint.grid(row=brow + 1, column=1, columnspan=2, sticky="w", pady=(0, 4))

            self._body_widgets[who] = {"muscle": cb_m, "weight": cb_w, "hint": bhint}
            brow += 2

        ttk.Label(
            body_card,
            text="Синхронизирует все 3 копии в файле (Physique, Stats, PlayerCharacter). На максимуме мышц жир всегда 1/4.",
            style="Muted.TLabel",
        ).grid(row=brow, column=0, columnspan=3, sticky="w", pady=(2, 0))

        # Action buttons bar (pinned below scroll area)
        actions = ttk.Frame(right_outer, padding=(0, 8, 0, 0))
        actions.grid(row=1, column=0, columnspan=2, sticky="ew")

        self.btn_save = ttk.Button(actions, text="Сохранить изменения", style="Accent.TButton", command=self._on_save)
        self.btn_save.pack(side="left")

        self.btn_reset = ttk.Button(actions, text="Сбросить поля", command=self._reset_fields)
        self.btn_reset.pack(side="left", padx=(10, 0))

        self.btn_restore = ttk.Button(actions, text="Восстановить бэкап...", command=self._open_restore_dialog)
        self.btn_restore.pack(side="right")

        # Bottom status bar
        bottom = ttk.Frame(self, padding=(14, 4, 14, 10))
        bottom.pack(fill="x")
        bottom.columnconfigure(0, weight=1)

        self.status_lbl = ttk.Label(bottom, textvariable=self.status_var, style="MutedBg.TLabel")
        self.status_lbl.grid(row=0, column=0, sticky="w")
        self.progress = ttk.Progressbar(bottom, mode="indeterminate", length=180)
        self.progress.grid(row=0, column=1, sticky="e")

    # ------------------------------------------------------------------ Startup & Folder scanning
    def _auto_init(self) -> None:
        detected = save_core.detect_default_saves_root()
        if detected is not None:
            self.folder_var.set(str(detected))
            self._scan_folder(detected, auto_select_first=True)
        else:
            self.status_var.set("Папка сохранений не найдена автоматически — нажмите «Выбрать папку...»")

    def _browse_folder(self) -> None:
        initial = self.folder_var.get().strip() or os.environ.get("APPDATA", "")
        chosen = filedialog.askdirectory(title="Выберите папку data или saves игры", initialdir=initial)
        if chosen:
            p = Path(chosen)
            self._scan_folder(p, auto_select_first=True)

    def _refresh_folder(self) -> None:
        raw = self.folder_var.get().strip()
        if not raw:
            self._auto_init()
            return
        cur_slot = self._loaded.summary.slot_code if self._loaded else None
        self._scan_folder(Path(raw), select_slot_code=cur_slot)

    def _open_backups_folder(self) -> None:
        if self._saves_dir is None:
            messagebox.showinfo("Папка бэкапов", "Сначала выберите папку с сохранениями.")
            return
        bdir = save_core.get_backup_root(self._saves_dir)
        bdir.mkdir(parents=True, exist_ok=True)
        if sys.platform == "win32":
            os.startfile(str(bdir))  # type: ignore[attr-defined]
        else:
            subprocess.Popen(["xdg-open", str(bdir)])

    def _scan_folder(
        self,
        folder: Path,
        auto_select_first: bool = False,
        select_slot_code: Optional[str] = None,
    ) -> None:
        resolved, slots = save_core.list_save_slots(folder)
        self.tree.delete(*self.tree.get_children())
        self._slots = slots
        self._loaded = None
        self._set_editor_enabled(False)

        if resolved is None or not slots:
            self._saves_dir = None
            self.slots_count_lbl.config(text="0 слотов")
            self.slot_header_var.set("Сохранения не найдены")
            self.slot_sub_var.set("Выберите папку data (например, AppData\\Roaming\\app.skuza.vodka\\data)")
            self.status_var.set("В выбранной папке не найдены слоты SARC*")
            return

        self._saves_dir = resolved
        self.folder_var.set(str(resolved))
        self.slots_count_lbl.config(text=f"{len(slots)} слотов")

        target_iid = None
        for idx, s in enumerate(slots):
            iid = str(idx)
            self.tree.insert(
                "",
                "end",
                iid=iid,
                values=(s.display_slot, s.title, f"{s.percent:.1f}%", s.formatted_time),
            )
            if select_slot_code and s.slot_code == select_slot_code:
                target_iid = iid
        if target_iid is None and auto_select_first and slots:
            target_iid = "0"

        self.status_var.set(f"Найдено сохранений: {len(slots)}")
        if target_iid is not None:
            self.tree.selection_set(target_iid)
            self.tree.focus(target_iid)

    # ------------------------------------------------------------------ Loading selected slot
    def _on_select_slot(self, _event=None) -> None:
        if self._busy:
            return
        sel = self.tree.selection()
        if not sel:
            return
        idx = int(sel[0])
        if idx < 0 or idx >= len(self._slots):
            return
        summary = self._slots[idx]
        self._start_busy(f"Расшифровка {summary.slot_code} ({summary.title})...")

        def worker() -> None:
            try:
                loaded = save_core.load_slot(summary)
                self._q.put(("loaded", loaded))
            except Exception as exc:
                self._q.put(("error", f"Ошибка чтения сохранения {summary.slot_code}:\n{exc}"))

        threading.Thread(target=worker, daemon=True).start()

    def _populate_editor(self, loaded: save_core.LoadedSave) -> None:
        self._loaded = loaded
        self._updating_ui = True
        try:
            s = loaded.summary
            self.slot_header_var.set(f"{s.display_slot} — {s.title}")
            self.slot_sub_var.set(
                f"Прогресс: {s.percent:.2f}%   •   Дата: {s.formatted_time}   •   Версия: {s.version_name}"
            )

            # Money fields
            self.bank_black_var.set(False)
            for key, w in self._money_widgets.items():
                it = loaded.items_by_key.get(key)
                if it is None:
                    w["var"].set("")
                    w["entry"].configure(state="disabled")
                    w["btn"].configure(state="disabled")
                    w["hint"].configure(text="нет в этом сохранении")
                else:
                    w["var"].set(str(it["value"]))
                    w["entry"].configure(state="normal")
                    w["btn"].configure(state="normal")
                    if key == "bank":
                        tier = it.get("tier") or "?"
                        w["hint"].configure(text=f"макс: {fmt_num(it['max'])} ({tier})")
                        if tier == "black":
                            self.chk_black.configure(state="disabled")
                        else:
                            self.chk_black.configure(state="normal")
                    else:
                        w["hint"].configure(text=f"макс: {fmt_num(it['max'])}")

            if "bank" not in loaded.items_by_key:
                self.chk_black.configure(state="disabled")

            # Relationship fields
            rel = loaded.relationship
            self.rel_scale.configure(from_=rel.lower_cap, to=rel.cap)
            self.rel_score_var.set(rel.value)
            self.rel_scale.set(rel.value)
            self.rel_score_text.set(str(rel.value))
            lvl = max(0, min(3, rel.level))
            self.rel_level_var.set(save_core.REL_LEVEL_LABELS[lvl])
            self.rel_auto_level_var.set(True)
            self.rel_unlock_var.set(False)

            if rel.locked or rel.disabled:
                flags = []
                if rel.locked:
                    flags.append("заблокированы сюжетом")
                if rel.disabled:
                    flags.append("отключены сюжетом")
                self.rel_info_var.set(
                    f"Внимание: отношения сейчас {', '.join(flags)}. Допустимый диапазон: {rel.lower_cap}–{rel.cap}."
                )
                self.chk_rel_unlock.configure(state="normal")
            else:
                self.rel_info_var.set(
                    f"Допустимый диапазон по сюжету: {rel.lower_cap}–{rel.cap}   •   "
                    f"Текущий статус: открыты (можно менять свободно)"
                )
                self.chk_rel_unlock.configure(state="disabled")

            # Criminal profile fields (Lucia & Jason)
            for who in ("lucia", "jason"):
                pinfo = loaded.profiles.get(who)
                pv = self._profile_vars[who]
                pw = self._profile_widgets[who]
                if pinfo is None:
                    pv["preset"].set(CUSTOM_PRESET_LABEL)
                    pv["score"].set("")
                    pv["level"].set(save_core.PROFILE_LEVEL_LABELS[0])
                    pv["hint"].set("нет в этом сохранении")
                    pw["preset"].configure(state="disabled")
                    pw["score"].configure(state="disabled")
                    pw["level"].configure(state="disabled")
                else:
                    pv["score"].set(f"{pinfo.score:.2f}")
                    plvl = max(0, min(3, pinfo.level))
                    pv["level"].set(save_core.PROFILE_LEVEL_LABELS[plvl])
                    pv["preset"].set(self._match_profile_preset(pinfo.score, plvl))
                    pv["hint"].set(f"Статус: {save_core.describe_profile(pinfo.score, plvl)}")
                    pw["preset"].configure(state="readonly")
                    pw["score"].configure(state="normal")
                    pw["level"].configure(state="readonly")

            # Body physique fields (Muscle & Fat/Weight)
            for who in ("lucia", "jason"):
                binfo = loaded.physique.get(who)
                bv = self._body_vars[who]
                bw = self._body_widgets[who]
                if binfo is None:
                    bv["muscle"].set("")
                    bv["weight"].set("")
                    bv["hint"].set("нет в этом сохранении")
                    bw["muscle"].configure(state="disabled")
                    bw["weight"].configure(state="disabled")
                else:
                    m_clamped = max(0, min(binfo.muscle_max, binfo.muscle))
                    bv["muscle"].set(save_core.MUSCLE_LABELS[who][m_clamped])
                    bw["muscle"].configure(state="readonly")
                    if binfo.weight is None:
                        bv["weight"].set("")
                        bw["weight"].configure(state="disabled")
                        bv["hint"].set(f"BodyShape: {binfo.body_value} (данных веса нет)")
                    else:
                        w_clamped = max(0, min(binfo.weight_max, binfo.weight))
                        if m_clamped >= binfo.muscle_max:
                            w_clamped = 0
                            bw["weight"].configure(state="disabled")
                        else:
                            bw["weight"].configure(state="readonly")
                        bv["weight"].set(save_core.WEIGHT_LABELS[w_clamped])
                        self._update_body_hint(who, m_clamped, w_clamped, binfo.muscle_max, binfo.needs_repair)

            self._set_editor_enabled(True, preserve_field_states=True)
            self._on_rel_auto_toggle()
        finally:
            self._updating_ui = False

    def _set_editor_enabled(self, enabled: bool, preserve_field_states: bool = False) -> None:
        state = "normal" if enabled else "disabled"
        self.btn_save.configure(state=state)
        self.btn_reset.configure(state=state)
        self.btn_restore.configure(state=state)
        self.rel_scale.configure(state=state)
        self.rel_entry.configure(state=state)
        self.btn_rel_max.configure(state=state)
        self.chk_rel_auto.configure(state=state)
        if not enabled:
            self.rel_combo.configure(state="disabled")
            self.chk_rel_unlock.configure(state="disabled")
            self.chk_black.configure(state="disabled")
            for w in self._money_widgets.values():
                w["entry"].configure(state="disabled")
                w["btn"].configure(state="disabled")
            for pw in self._profile_widgets.values():
                pw["preset"].configure(state="disabled")
                pw["score"].configure(state="disabled")
                pw["level"].configure(state="disabled")
            for bw in self._body_widgets.values():
                bw["muscle"].configure(state="disabled")
                bw["weight"].configure(state="disabled")
        elif not preserve_field_states:
            self.rel_combo.configure(state="readonly")
            for pw in self._profile_widgets.values():
                pw["preset"].configure(state="readonly")
                pw["score"].configure(state="normal")
                pw["level"].configure(state="readonly")
            for bw in self._body_widgets.values():
                bw["muscle"].configure(state="readonly")
                bw["weight"].configure(state="readonly")

    # ------------------------------------------------------------------ Interactive field helpers
    def _current_bank_max(self) -> int:
        if not self._loaded or "bank" not in self._loaded.items_by_key:
            return 0
        it = self._loaded.items_by_key["bank"]
        if self.bank_black_var.get() and it.get("tier") != "black":
            return 2_000_000
        return int(it["max"])

    def _on_black_toggle(self) -> None:
        if not self._loaded or "bank" not in self._loaded.items_by_key:
            return
        it = self._loaded.items_by_key["bank"]
        if self.bank_black_var.get():
            self._money_widgets["bank"]["hint"].configure(text="макс: 2 000 000 (black)")
        else:
            tier = it.get("tier") or "?"
            self._money_widgets["bank"]["hint"].configure(text=f"макс: {fmt_num(it['max'])} ({tier})")

    def _set_money_max(self, key: str) -> None:
        if not self._loaded or key not in self._loaded.items_by_key:
            return
        max_val = self._current_bank_max() if key == "bank" else int(self._loaded.items_by_key[key]["max"])
        self._money_widgets[key]["var"].set(str(max_val))

    def _on_rel_slider(self, val_str: str) -> None:
        if self._updating_ui or not self._loaded:
            return
        val = int(round(float(val_str)))
        self._updating_ui = True
        try:
            self.rel_score_var.set(val)
            self.rel_score_text.set(str(val))
            if self.rel_auto_level_var.get():
                lvl = save_core.suggest_rel_level(val, self._loaded.relationship.level)
                self.rel_level_var.set(save_core.REL_LEVEL_LABELS[lvl])
        finally:
            self._updating_ui = False

    def _on_rel_entry_change(self, _event=None) -> None:
        if self._updating_ui or not self._loaded:
            return
        txt = self.rel_score_text.get().strip()
        if not txt.isdigit():
            return
        val = int(txt)
        rel = self._loaded.relationship
        clamped = max(rel.lower_cap, min(rel.cap, val))
        self._updating_ui = True
        try:
            self.rel_score_var.set(clamped)
            self.rel_scale.set(clamped)
            if self.rel_auto_level_var.get():
                lvl = save_core.suggest_rel_level(clamped, rel.level)
                self.rel_level_var.set(save_core.REL_LEVEL_LABELS[lvl])
        finally:
            self._updating_ui = False

    def _on_rel_auto_toggle(self) -> None:
        if not self._loaded:
            return
        if self.rel_auto_level_var.get():
            self.rel_combo.configure(state="disabled")
            try:
                val = int(self.rel_score_text.get().strip())
            except ValueError:
                val = self._loaded.relationship.value
            lvl = save_core.suggest_rel_level(val, self._loaded.relationship.level)
            self.rel_level_var.set(save_core.REL_LEVEL_LABELS[lvl])
        else:
            self.rel_combo.configure(state="readonly")

    def _set_rel_max(self) -> None:
        if not self._loaded:
            return
        cap = self._loaded.relationship.cap
        self._updating_ui = True
        try:
            self.rel_score_var.set(cap)
            self.rel_scale.set(cap)
            self.rel_score_text.set(str(cap))
            lvl = save_core.suggest_rel_level(cap, self._loaded.relationship.level)
            self.rel_level_var.set(save_core.REL_LEVEL_LABELS[lvl])
        finally:
            self._updating_ui = False

    def _match_profile_preset(self, score: float, level: int) -> str:
        for _key, label, pscore, plvl in save_core.PROFILE_PRESETS:
            if abs(score - pscore) < 1e-4 and level == plvl:
                return label
        return CUSTOM_PRESET_LABEL

    def _parse_profile_level(self, who: str) -> int:
        label = self._profile_vars[who]["level"].get()
        for idx, text in save_core.PROFILE_LEVEL_LABELS.items():
            if text == label:
                return idx
        return 0

    def _on_profile_preset(self, who: str) -> None:
        if self._updating_ui or not self._loaded:
            return
        chosen = self._profile_vars[who]["preset"].get()
        for _key, label, pscore, plvl in save_core.PROFILE_PRESETS:
            if label == chosen:
                self._updating_ui = True
                try:
                    self._profile_vars[who]["score"].set(f"{pscore:.2f}")
                    self._profile_vars[who]["level"].set(save_core.PROFILE_LEVEL_LABELS[plvl])
                    self._profile_vars[who]["hint"].set(f"Статус: {save_core.describe_profile(pscore, plvl)}")
                finally:
                    self._updating_ui = False
                return

    def _on_profile_manual(self, who: str) -> None:
        if self._updating_ui or not self._loaded:
            return
        pv = self._profile_vars[who]
        lvl = self._parse_profile_level(who)
        raw = pv["score"].get().strip().replace(",", ".")
        try:
            sc = float(raw)
        except ValueError:
            return
        self._updating_ui = True
        try:
            pv["preset"].set(self._match_profile_preset(sc, lvl))
            pv["hint"].set(f"Статус: {save_core.describe_profile(sc, lvl)}")
        finally:
            self._updating_ui = False

    def _parse_body_selection(self, who: str) -> tuple:
        m_txt = self._body_vars[who]["muscle"].get()
        w_txt = self._body_vars[who]["weight"].get()
        m_val = 0
        for idx, text in save_core.MUSCLE_LABELS[who].items():
            if text == m_txt:
                m_val = idx
                break
        w_val = None
        for idx, text in save_core.WEIGHT_LABELS.items():
            if text == w_txt:
                w_val = idx
                break
        return m_val, w_val

    def _update_body_hint(self, who: str, m_val: int, w_val: int, m_max: int, needs_repair: bool = False) -> None:
        bval = 4 * m_val + w_val
        m_look = save_core.levels.MUSCLE_LOOK[who][m_val]
        w_look = save_core.levels.WEIGHT_LOOK[w_val]
        extra = "   •   при макс. мышцах жир фиксируется на 1/4" if m_val >= m_max else ""
        if needs_repair:
            extra += "   •   обнаружен рассинхрон (исправится при сохранении)"
        self._body_vars[who]["hint"].set(f"BodyShape: {bval} (мышцы={m_look}, жир={w_look}){extra}")

    def _on_body_change(self, who: str) -> None:
        if self._updating_ui or not self._loaded or who not in self._loaded.physique:
            return
        binfo = self._loaded.physique[who]
        m_val, w_val = self._parse_body_selection(who)
        if binfo.weight is None:
            return
        w_val = 0 if w_val is None else w_val
        self._updating_ui = True
        try:
            if m_val >= binfo.muscle_max:
                w_val = 0
                self._body_vars[who]["weight"].set(save_core.WEIGHT_LABELS[0])
                self._body_widgets[who]["weight"].configure(state="disabled")
            else:
                self._body_widgets[who]["weight"].configure(state="readonly")
            self._update_body_hint(who, m_val, w_val, binfo.muscle_max, binfo.needs_repair)
        finally:
            self._updating_ui = False

    def _reset_fields(self) -> None:
        if self._loaded is not None:
            self._populate_editor(self._loaded)
            self.status_var.set("Значения сброшены к текущим в файле.")

    # ------------------------------------------------------------------ Save & Restore
    def _parse_selected_level(self) -> int:
        label = self.rel_level_var.get()
        for idx, text in save_core.REL_LEVEL_LABELS.items():
            if text == label:
                return idx
        return self._loaded.relationship.level if self._loaded else 2

    def _on_save(self) -> None:
        if self._busy or self._loaded is None:
            return

        loaded = self._loaded
        try:
            lucia_cash = None
            if "lucia_cash" in loaded.items_by_key:
                it = loaded.items_by_key["lucia_cash"]
                lucia_cash = parse_int_input(self.lucia_cash_var.get(), "Наличные Люсии", 0, int(it["max"]))

            jason_cash = None
            if "jason_cash" in loaded.items_by_key:
                it = loaded.items_by_key["jason_cash"]
                jason_cash = parse_int_input(self.jason_cash_var.get(), "Наличные Джейсона", 0, int(it["max"]))

            bank_amount = None
            upgrade_black = bool(self.bank_black_var.get())
            if "bank" in loaded.items_by_key:
                bank_max = self._current_bank_max()
                bank_amount = parse_int_input(self.bank_var.get(), "Счёт в банке BuckMe", 0, bank_max)

            savings_amount = None
            if "savings" in loaded.items_by_key:
                it = loaded.items_by_key["savings"]
                savings_amount = parse_int_input(self.savings_var.get(), "Сбережения Family Savings", 0, int(it["max"]))

            stash_amount = None
            if "stash" in loaded.items_by_key:
                it = loaded.items_by_key["stash"]
                stash_amount = parse_int_input(self.stash_var.get(), "Заначка в убежище", 0, int(it["max"]))

            rel = loaded.relationship
            rel_value = parse_int_input(self.rel_score_text.get(), "Очки отношений", rel.lower_cap, rel.cap)
            rel_level = self._parse_selected_level()
            rel_unlock = bool(self.rel_unlock_var.get())

            lucia_profile = None
            if "lucia" in loaded.profiles:
                l_score = parse_float_input(
                    self._profile_vars["lucia"]["score"].get(),
                    "Криминальный профиль (Люсия)",
                    save_core.PROFILE_MIN,
                    save_core.PROFILE_MAX,
                )
                l_lvl = self._parse_profile_level("lucia")
                lucia_profile = (l_score, l_lvl)

            jason_profile = None
            if "jason" in loaded.profiles:
                j_score = parse_float_input(
                    self._profile_vars["jason"]["score"].get(),
                    "Криминальный профиль (Джейсон)",
                    save_core.PROFILE_MIN,
                    save_core.PROFILE_MAX,
                )
                j_lvl = self._parse_profile_level("jason")
                jason_profile = (j_score, j_lvl)

            lucia_body = None
            if "lucia" in loaded.physique:
                lm, lw = self._parse_body_selection("lucia")
                lucia_body = (lm, lw if loaded.physique["lucia"].weight is not None else None)

            jason_body = None
            if "jason" in loaded.physique:
                jm, jw = self._parse_body_selection("jason")
                jason_body = (jm, jw if loaded.physique["jason"].weight is not None else None)
        except ValueError as exc:
            messagebox.showerror("Проверьте значения", str(exc))
            return

        self._start_busy("Сохранение и проверка целостности...")

        def worker() -> None:
            try:
                res = save_core.apply_and_save(
                    loaded,
                    lucia_cash=lucia_cash,
                    jason_cash=jason_cash,
                    bank_amount=bank_amount,
                    upgrade_bank_to_black=upgrade_black,
                    savings_amount=savings_amount,
                    stash_amount=stash_amount,
                    rel_value=rel_value,
                    rel_level=rel_level,
                    rel_unlock=rel_unlock,
                    lucia_profile=lucia_profile,
                    jason_profile=jason_profile,
                    lucia_body=lucia_body,
                    jason_body=jason_body,
                    status_cb=lambda m: self._q.put(("status", m)),
                )
                reloaded = save_core.load_slot(loaded.summary) if res["changed"] else loaded
                self._q.put(("saved", (res, reloaded)))
            except Exception as exc:
                self._q.put(("error", f"Не удалось сохранить изменения:\n{exc}"))

        threading.Thread(target=worker, daemon=True).start()

    def _open_restore_dialog(self) -> None:
        if self._busy or self._loaded is None:
            return
        summary = self._loaded.summary
        backups = save_core.list_slot_backups(summary)
        if not backups:
            messagebox.showinfo(
                "Резервные копии",
                f"Для слота {summary.slot_code} пока нет автобэкапов редактора.\n"
                "Они создаются автоматически при каждом сохранении изменений.",
            )
            return

        dlg = tk.Toplevel(self)
        dlg.title(f"Восстановление бэкапа — {summary.slot_code}")
        dlg.geometry("520x340")
        dlg.configure(bg=BG)
        dlg.transient(self)
        dlg.grab_set()

        frm = ttk.Frame(dlg, padding=14)
        frm.pack(fill="both", expand=True)
        frm.rowconfigure(1, weight=1)
        frm.columnconfigure(0, weight=1)

        ttk.Label(frm, text=f"Выберите резервную копию для {summary.slot_code}:", font=("Segoe UI", 10, "bold")).grid(
            row=0, column=0, columnspan=2, sticky="w", pady=(0, 8)
        )

        lb = tk.Listbox(
            frm,
            bg=CARD,
            fg=FG,
            selectbackground="#334155",
            selectforeground="#ffffff",
            borderwidth=0,
            highlightthickness=1,
            highlightbackground=BORDER,
            font=("Consolas", 10),
        )
        lb.grid(row=1, column=0, sticky="nsew")
        sb = ttk.Scrollbar(frm, orient="vertical", command=lb.yview)
        lb.configure(yscrollcommand=sb.set)
        sb.grid(row=1, column=1, sticky="ns")

        for b in backups:
            mt = datetime.fromtimestamp(b.stat().st_mtime).strftime("%d.%m.%Y %H:%M:%S")
            lb.insert("end", f"{mt}   —   {b.name}")
        lb.selection_set(0)

        def do_restore() -> None:
            sel = lb.curselection()
            if not sel:
                return
            chosen = backups[sel[0]]
            if not messagebox.askyesno(
                "Подтверждение",
                f"Восстановить слот {summary.slot_code} из бэкапа:\n{chosen.name}?",
                parent=dlg,
            ):
                return
            try:
                save_core.restore_slot_backup(summary, chosen)
            except Exception as exc:
                messagebox.showerror("Ошибка восстановления", str(exc), parent=dlg)
                return
            dlg.destroy()
            self._start_busy(f"Перезагрузка {summary.slot_code}...")

            def reload_worker() -> None:
                try:
                    reloaded = save_core.load_slot(summary)
                    self._q.put(("restored", (chosen.name, reloaded)))
                except Exception as exc:
                    self._q.put(("error", f"Бэкап восстановлен, но не удалось перечитать слот:\n{exc}"))

            threading.Thread(target=reload_worker, daemon=True).start()

        btns = ttk.Frame(frm)
        btns.grid(row=2, column=0, columnspan=2, sticky="e", pady=(10, 0))
        ttk.Button(btns, text="Отмена", command=dlg.destroy).pack(side="right")
        ttk.Button(btns, text="Восстановить", style="Accent.TButton", command=do_restore).pack(side="right", padx=(0, 8))

    # ------------------------------------------------------------------ Thread queue & busy state
    def _start_busy(self, msg: str) -> None:
        self._busy = True
        self.status_var.set(msg)
        self.progress.start(12)
        self._set_editor_enabled(False)
        self.btn_browse.configure(state="disabled")
        self.btn_refresh.configure(state="disabled")

    def _stop_busy(self) -> None:
        self._busy = False
        self.progress.stop()
        self.btn_browse.configure(state="normal")
        self.btn_refresh.configure(state="normal")

    def _poll_queue(self) -> None:
        try:
            while True:
                kind, payload = self._q.get_nowait()
                if kind == "status":
                    self.status_var.set(payload)
                elif kind == "loaded":
                    self._stop_busy()
                    self._populate_editor(payload)
                    self.status_var.set(f"Загружено: {payload.summary.display_slot} ({payload.summary.title})")
                elif kind == "saved":
                    res, reloaded = payload
                    self._stop_busy()
                    self._populate_editor(reloaded)
                    if not res["changed"]:
                        self.status_var.set("Изменений не было — файл не перезаписан.")
                        messagebox.showinfo("Без изменений", "Вы не изменили ни одного значения.")
                    else:
                        lines = "\n".join(f"• {x}" for x in res["log"])
                        self.status_var.set("Изменения успешно сохранены и проверены!")
                        messagebox.showinfo(
                            "Сохранено успешно",
                            f"Изменения записаны и прошли полную проверку целостности:\n\n{lines}\n\n"
                            f"Автобэкап создан:\n{res['backup']}",
                        )
                elif kind == "restored":
                    bname, reloaded = payload
                    self._stop_busy()
                    self._populate_editor(reloaded)
                    self.status_var.set(f"Восстановлено из бэкапа: {bname}")
                    messagebox.showinfo("Готово", f"Слот успешно восстановлен из бэкапа:\n{bname}")
                elif kind == "error":
                    self._stop_busy()
                    if self._loaded is not None:
                        self._populate_editor(self._loaded)
                    self.status_var.set("Ошибка выполнения операции.")
                    messagebox.showerror("Ошибка", str(payload))
        except queue.Empty:
            pass
        self.after(80, self._poll_queue)


def main() -> None:
    app = SaveEditorApp()
    app.mainloop()


if __name__ == "__main__":
    main()
