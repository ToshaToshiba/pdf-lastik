# -*- coding: utf-8 -*-
"""PDF-ластик — простой редактор PDF для Windows (интерфейс).

Ядро — lastik_core.py, обновления — lastik_update.py.
Запуск:  pythonw pdf_lastik.pyw [файл.pdf]
"""
import ctypes
import datetime as dt
import json
import os
import secrets
import sys
import tempfile
import threading
import tkinter as tk
import tkinter.font as tkfont
from tkinter import colorchooser, filedialog, messagebox, simpledialog, ttk

import pymupdf as fitz

import lastik_update as upd
from lastik_core import (DATA_DIR, USER_FONTS, FontManager, POSITIONS, _family, add_page_numbers,
                         add_watermark, compress, erase_areas, export_images, hex2rgb, human_size,
                         insert_text, parse_pages, pdf_date, resource, rgb2hex, set_file_times, text_angle)

try:
    from tkinterdnd2 import DND_FILES, TkinterDnD
    TkBase = TkinterDnD.Tk
except Exception:
    DND_FILES, TkBase = None, tk.Tk

APP = "PDF-ластик"
VERSION = "2.1.0"
UNDO_LIMIT = 12
SETTINGS = os.path.join(DATA_DIR, "settings.json")
DEFAULT_UPDATE_SOURCE = "ToshaToshiba/pdf-lastik"  # GitHub-релизы
RECOVERY = os.path.join(DATA_DIR, "recovery")

# ====================================================================== темы
LIGHT = dict(bg="#f4f5f7", card="#ffffff", border="#e3e6eb", text="#1f2937", muted="#6b7280", faint="#9ca3af",
             accent="#2563eb", accent_hi="#1d4ed8", accent_soft="#eaf1ff", danger="#dc2626", danger_soft="#fdecec",
             ok="#059669", warn="#b45309", warn_soft="#fff6e5", view="#3b3f45", hover="#eef0f3", hover2="#f5f7fa",
             shadow="#2a2d31", thumb_shadow="#d9dde3", tip_bg="#111827", tip_fg="#ffffff", input="#ffffff",
             scroll="#d3d7de", radio_border="#9ca3af", primary_hover="#1d4ed8")
DARK = dict(bg="#15171c", card="#1e2128", border="#2d313a", text="#e6e8eb", muted="#9aa1ac", faint="#6b7280",
            accent="#3b82f6", accent_hi="#7cb0ff", accent_soft="#1b2a45", danger="#f87171", danger_soft="#3b1d20",
            ok="#34d399", warn="#fbbf24", warn_soft="#3a2e12", view="#0e1013", hover="#2a2e37", hover2="#252931",
            shadow="#000000", thumb_shadow="#0b0c0f", tip_bg="#e5e7eb", tip_fg="#111827", input="#262a32",
            scroll="#3a3f49", radio_border="#6b7280", primary_hover="#2563eb")
P = dict(LIGHT)


def system_dark():
    try:
        import winreg
        k = winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize")
        return winreg.QueryValueEx(k, "AppsUseLightTheme")[0] == 0
    except Exception:
        return False


def apply_palette(theme):
    dark = theme == "dark" or (theme == "system" and system_dark())
    P.clear()
    P.update(DARK if dark else LIGHT)
    P["dark"] = dark


def dark_titlebar(win):
    """Тёмный/светлый заголовок окна Windows под тему."""
    if os.name != "nt":
        return
    try:
        hwnd = ctypes.windll.user32.GetParent(win.winfo_id())
        val = ctypes.c_int(1 if P.get("dark") else 0)
        for attr in (20, 19):
            if ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(val), 4) == 0:
                break
    except Exception:
        pass


# ====================================================================== настройки
class Settings(dict):
    DEFAULTS = {"recent": [], "auto_fonts": True, "font": None, "size": 11.0, "color": [0, 0, 0],
                "theme": "system", "update_check": True, "update_source": "", "skip_version": ""}

    def __init__(self):
        super().__init__(self.DEFAULTS)
        try:
            with open(SETTINGS, encoding="utf-8") as f:
                self.update(json.load(f))
        except Exception:
            pass

    def save(self):
        try:
            os.makedirs(DATA_DIR, exist_ok=True)
            with open(SETTINGS, "w", encoding="utf-8") as f:
                json.dump(self, f, ensure_ascii=False, indent=1)
        except Exception:
            pass

    def add_recent(self, path):
        r = [p for p in self["recent"] if os.path.normcase(p) != os.path.normcase(path)]
        self["recent"] = [path] + r[:7]
        self.save()


# ====================================================================== виджеты
ICON_FONT = None
ICONS = {
    "open": "", "save": "", "undo": "", "redo": "", "prev": "", "next": "",
    "up": "", "down": "", "zoomout": "", "zoomin": "", "fit": "", "width": "",
    "clock": "", "help": "", "erase": "", "edit": "", "add": "", "image": "",
    "find": "", "pages": "", "rotl": "", "rotr": "", "delete": "", "export": "",
    "check": "", "font": "", "doc": "", "clear": "", "gear": "", "moon": "",
    "sun": "", "cmd": "", "lock": "", "info": "", "merge": "", "zip": "",
    "number": "", "water": "", "batch": "", "print": "", "update": "",
    "photo": "", "copy": "", "folder": "", "blank": "",
}
FALLBACK = {"open": "📂", "save": "💾", "undo": "↶", "redo": "↷", "prev": "◀", "next": "▶", "up": "▲", "down": "▼",
            "zoomout": "−", "zoomin": "+", "help": "?", "check": "✔", "clear": "✕", "delete": "✕", "moon": "☾",
            "sun": "☀", "gear": "⚙"}


def icon(name):
    return ICONS[name] if ICON_FONT else FALLBACK.get(name, "•")


def ifont(size=11):
    return (ICON_FONT, size) if ICON_FONT else ("Segoe UI", size)


class Tooltip:
    def __init__(self, widget, text):
        self.w, self.text, self.tip, self._job = widget, text, None, None
        widget.bind("<Enter>", self._sched, add="+")
        widget.bind("<Leave>", self._hide, add="+")
        widget.bind("<ButtonPress>", self._hide, add="+")

    def _sched(self, _):
        self._job = self.w.after(450, self._show)

    def _show(self):
        if self.tip or not self.text or not self.w.winfo_exists():
            return
        x = self.w.winfo_rootx() + 6
        y = self.w.winfo_rooty() + self.w.winfo_height() + 6
        self.tip = tk.Toplevel(self.w)
        self.tip.wm_overrideredirect(True)
        self.tip.attributes("-topmost", True)
        self.tip.wm_geometry(f"+{x}+{y}")
        tk.Label(self.tip, text=self.text, bg=P["tip_bg"], fg=P["tip_fg"], font=("Segoe UI", 9),
                 padx=8, pady=4, justify="left").pack()

    def _hide(self, _=None):
        if self._job:
            self.w.after_cancel(self._job)
            self._job = None
        if self.tip:
            self.tip.destroy()
            self.tip = None


class Btn(tk.Frame):
    """Плоская кнопка: иконка + текст. kind: ghost | primary | outline | danger."""

    def __init__(self, parent, text="", ico=None, command=None, kind="ghost", tip=None, pad=(10, 6), bg=None):
        bgc, fg, hov, border = {
            "ghost": (bg or P["card"], P["text"], P["hover"], bg or P["card"]),
            "primary": (P["accent"], "#ffffff", P["primary_hover"], P["accent"]),
            "outline": (P["card"], P["text"], P["hover"], P["border"]),
            "danger": (P["card"], P["danger"], P["danger_soft"], P["danger_soft"]),
        }[kind]
        super().__init__(parent, bg=bgc, highlightthickness=1, highlightbackground=border, cursor="hand2")
        self.cmd, self.bgc, self.hov = command, bgc, hov
        self.parts = []
        if ico:
            lbl = tk.Label(self, text=icon(ico), bg=bgc, fg=fg, font=ifont(11))
            lbl.pack(side="left", padx=(pad[0], 0 if text else pad[0]), pady=pad[1])
            self.parts.append(lbl)
        if text:
            fnt = ("Segoe UI Semibold", 10) if kind == "primary" else ("Segoe UI", 10)
            lbl = tk.Label(self, text=text, bg=bgc, fg=fg, font=fnt)
            lbl.pack(side="left", padx=(6 if ico else pad[0], pad[0]), pady=pad[1])
            self.parts.append(lbl)
        for w in [self] + self.parts:
            w.bind("<Enter>", lambda e: self._paint(self.hov))
            w.bind("<Leave>", lambda e: self._paint(self.bgc))
            w.bind("<ButtonRelease-1>", self._click)
        if tip:
            Tooltip(self, tip)

    def _paint(self, c):
        self.config(bg=c)
        for p in self.parts:
            p.config(bg=c)

    def _click(self, e):
        x, y = e.x_root - self.winfo_rootx(), e.y_root - self.winfo_rooty()
        if 0 <= x < self.winfo_width() and 0 <= y < self.winfo_height() and self.cmd:
            self.cmd()


class ToolItem(tk.Frame):
    def __init__(self, parent, ico, title, sub, key, command):
        super().__init__(parent, bg=P["card"], cursor="hand2")
        self.bar = tk.Frame(self, bg=P["card"], width=3)
        self.bar.pack(side="left", fill="y")
        self.ic = tk.Label(self, text=icon(ico), bg=P["card"], fg=P["muted"], width=3, font=ifont(13))
        self.ic.pack(side="left", padx=(8, 4), pady=4)
        box = tk.Frame(self, bg=P["card"])
        box.pack(side="left", fill="x", expand=True, pady=3)
        self.t = tk.Label(box, text=title, bg=P["card"], fg=P["text"], font=("Segoe UI Semibold", 10), anchor="w")
        self.t.pack(fill="x")
        self.s = tk.Label(box, text=sub, bg=P["card"], fg=P["faint"], font=("Segoe UI", 8), anchor="w")
        self.s.pack(fill="x")
        self.k = tk.Label(self, text=key, bg=P["card"], fg=P["faint"], font=("Segoe UI", 8))
        self.k.pack(side="right", padx=10)
        self.sel = False
        self.parts = [self, box, self.ic, self.t, self.s, self.k]
        for w in self.parts:
            w.bind("<Button-1>", lambda e: command())
            w.bind("<Enter>", lambda e: self.sel or self._bg(P["hover2"]))
            w.bind("<Leave>", lambda e: self.sel or self._bg(P["card"]))
        Tooltip(self, f"Горячая клавиша: {key}")

    def _bg(self, c):
        for w in self.parts:
            w.config(bg=c)

    def select(self, on):
        self.sel = on
        self._bg(P["accent_soft"] if on else P["card"])
        self.bar.config(bg=P["accent"] if on else P["card"])
        self.ic.config(fg=P["accent"] if on else P["muted"])
        self.t.config(fg=P["accent_hi"] if on else P["text"])


def card(parent, title=None):
    outer = tk.Frame(parent, bg=P["card"], highlightthickness=1, highlightbackground=P["border"])
    if title:
        tk.Label(outer, text=title.upper(), bg=P["card"], fg=P["faint"], font=("Segoe UI Semibold", 8),
                 anchor="w").pack(fill="x", padx=12, pady=(8, 0))
    inner = tk.Frame(outer, bg=P["card"])
    inner.pack(fill="both", expand=True, padx=12, pady=(4, 10))
    return outer, inner


def label(parent, text, fg=None, size=9, wrap=280, **kw):
    return tk.Label(parent, text=text, bg=parent["bg"], fg=fg or P["muted"], font=("Segoe UI", size),
                    justify="left", anchor="w", wraplength=wrap, **kw)


# ====================================================================== диалоги
class Dialog(tk.Toplevel):
    def __init__(self, master, title):
        super().__init__(master)
        self.withdraw()
        self.title(title)
        self.configure(bg=P["card"])
        self.transient(master)
        self.resizable(False, False)
        self.result = None
        self.body = tk.Frame(self, bg=P["card"], padx=18, pady=16)
        self.body.pack(fill="both", expand=True)
        self.bind("<Escape>", lambda e: self.destroy())

    def buttons(self, ok_text, hint="", ok_ico="check"):
        bar = tk.Frame(self, bg=P["bg"], padx=18, pady=10)
        bar.pack(fill="x")
        if hint:
            label(bar, hint, fg=P["faint"], size=8).pack(side="left")
        Btn(bar, ok_text, ok_ico, self.ok, kind="primary").pack(side="right")
        Btn(bar, "Отмена", None, self.destroy, kind="outline").pack(side="right", padx=8)

    def run(self):
        self.update_idletasks()
        m = self.master
        x = m.winfo_rootx() + (m.winfo_width() - self.winfo_reqwidth()) // 2
        y = m.winfo_rooty() + (m.winfo_height() - self.winfo_reqheight()) // 3
        self.geometry(f"+{max(0, x)}+{max(0, y)}")
        self.deiconify()
        dark_titlebar(self)
        self.grab_set()
        self.wait_window()
        return self.result

    def ok(self):
        self.destroy()


class FormDialog(Dialog):
    """Форма из описания полей: (ключ, подпись, тип, значение по умолчанию, доп)."""

    def __init__(self, master, title, fields, ok_text="Готово", intro=None, validate=None, fonts=()):
        super().__init__(master, title)
        self.validate, self.vars = validate, {}
        b = self.body
        r = 0
        if intro:
            label(b, intro, wrap=440).grid(row=r, column=0, columnspan=2, sticky="w", pady=(0, 10))
            r += 1
        for key, text, kind, default, extra in fields:
            if kind == "label":
                label(b, text, wrap=440, fg=P["faint"], size=8).grid(row=r, column=0, columnspan=2, sticky="w",
                                                                     pady=(0, 6))
                r += 1
                continue
            if kind != "check":
                label(b, text, fg=P["text"], size=10, wrap=200).grid(row=r, column=0, sticky="nw", pady=5,
                                                                     padx=(0, 14))
            if kind in ("entry", "pages", "password"):
                v = tk.StringVar(value=default)
                w = ttk.Entry(b, textvariable=v, width=34, show="•" if kind == "password" else "")
            elif kind == "text":
                v = tk.Text(b, width=38, height=extra or 3, font=("Segoe UI", 10), relief="flat", wrap="word",
                            bg=P["input"], fg=P["text"], insertbackground=P["text"], highlightthickness=1,
                            highlightbackground=P["border"], highlightcolor=P["accent"], padx=6, pady=4)
                v.insert("1.0", default)
                w = v
            elif kind in ("combo", "combo_edit", "font"):
                v = tk.StringVar(value=default)
                vals = list(fonts) if kind == "font" else list(extra)
                w = ttk.Combobox(b, textvariable=v, values=vals, width=32, height=16,
                                 state="readonly" if kind == "combo" else "normal")
            elif kind == "spin":
                v = tk.StringVar(value=f"{default:g}")
                lo, hi, inc = extra
                w = ttk.Spinbox(b, from_=lo, to=hi, increment=inc, textvariable=v, width=8)
            elif kind == "color":
                v = [tuple(default)]
                w = tk.Label(b, bg=rgb2hex(default), width=5, highlightthickness=1,
                             highlightbackground=P["border"], cursor="hand2")
                w.bind("<Button-1>", lambda e, v_=v, w_=w: self._pick(v_, w_))
            elif kind == "check":
                v = tk.BooleanVar(value=default)
                w = ttk.Checkbutton(b, text=text, variable=v)
            elif kind == "scale":
                v = tk.IntVar(value=default)
                w = tk.Scale(b, from_=extra[0], to=extra[1], orient="horizontal", variable=v, length=220,
                             bg=P["card"], fg=P["text"], troughcolor=P["border"], highlightthickness=0,
                             activebackground=P["accent"], sliderrelief="flat", bd=0)
            else:
                raise ValueError(kind)
            if kind == "check":
                w.grid(row=r, column=0, columnspan=2, sticky="w", pady=5)
            else:
                w.grid(row=r, column=1, sticky="w" if kind in ("spin", "color", "scale") else "ew", pady=5)
            if kind == "pages":
                label(b, "например: 1-10, 15; пусто — все", fg=P["faint"], size=8).grid(row=r + 1, column=1, sticky="w")
                r += 1
            self.vars[key] = (kind, v)
            r += 1
        b.columnconfigure(1, weight=1)
        self.buttons(ok_text)
        self.bind("<Return>", lambda e: None if isinstance(self.focus_get(), tk.Text) else self.ok())

    def _pick(self, v, w):
        c = colorchooser.askcolor(color=rgb2hex(v[0]), parent=self)
        if c and c[1]:
            v[0] = hex2rgb(c[1])
            w.config(bg=c[1])

    def values(self):
        out = {}
        for k, (kind, v) in self.vars.items():
            if kind == "text":
                out[k] = v.get("1.0", "end-1c")
            elif kind == "color":
                out[k] = v[0]
            elif kind == "spin":
                out[k] = float(str(v.get()).replace(",", "."))
            else:
                out[k] = v.get()
        return out

    def ok(self):
        try:
            vals = self.values()
        except ValueError:
            messagebox.showerror(APP, "Проверьте числа в полях", parent=self)
            return
        err = self.validate(vals) if self.validate else None
        if err:
            messagebox.showerror(APP, err, parent=self)
            return
        self.result = vals
        self.destroy()


class TextDialog(Dialog):
    def __init__(self, master, title, fonts, text="", font=None, size=10.0, color=(0, 0, 0),
                 ok_text="Готово", note="", extra_fonts=()):
        super().__init__(master, title)
        self.color = color
        b = self.body
        label(b, "Текст", fg=P["text"], size=10).grid(row=0, column=0, sticky="w")
        self.txt = tk.Text(b, width=54, height=4, font=("Segoe UI", 11), wrap="word", relief="flat",
                           bg=P["input"], fg=P["text"], insertbackground=P["text"], highlightthickness=1,
                           highlightbackground=P["border"], highlightcolor=P["accent"], padx=8, pady=6, undo=True)
        self.txt.grid(row=1, column=0, columnspan=3, sticky="ew", pady=(4, 12))
        self.txt.insert("1.0", text)
        self.txt.tag_add("sel", "1.0", "end-1c")
        label(b, "Шрифт", fg=P["text"], size=10).grid(row=2, column=0, sticky="w")
        label(b, "Размер", fg=P["text"], size=10).grid(row=2, column=1, sticky="w", padx=(10, 0))
        label(b, "Цвет", fg=P["text"], size=10).grid(row=2, column=2, sticky="w", padx=(10, 0))
        self.font = tk.StringVar(value=font or "")
        ttk.Combobox(b, textvariable=self.font, values=list(extra_fonts) + list(fonts), width=34, height=18).grid(
            row=3, column=0, sticky="ew", pady=(4, 0))
        self.size = tk.StringVar(value=f"{size:g}")
        ttk.Spinbox(b, from_=3, to=300, increment=0.5, textvariable=self.size, width=7).grid(
            row=3, column=1, sticky="w", padx=(10, 0), pady=(4, 0))
        self.sw = tk.Label(b, bg=rgb2hex(color), width=4, highlightthickness=1,
                           highlightbackground=P["border"], cursor="hand2")
        self.sw.grid(row=3, column=2, sticky="nsw", padx=(10, 0), pady=(4, 0))
        self.sw.bind("<Button-1>", lambda e: self.pick_color())
        if note:
            label(b, "ⓘ " + note, size=9, wrap=460).grid(row=4, column=0, columnspan=3, sticky="w", pady=(10, 0))
        b.columnconfigure(0, weight=1)
        self.buttons(ok_text, "Ctrl+Enter — готово · Esc — отмена")
        self.bind("<Control-Return>", lambda e: self.ok())
        self.txt.focus_set()

    def pick_color(self):
        c = colorchooser.askcolor(color=rgb2hex(self.color), parent=self)
        if c and c[1]:
            self.color = hex2rgb(c[1])
            self.sw.config(bg=c[1])

    def ok(self):
        try:
            size = float(self.size.get().replace(",", "."))
            assert 1 <= size <= 1000
        except Exception:
            messagebox.showerror(APP, "Размер — число, например 10 или 12.5", parent=self)
            return
        self.result = dict(text=self.txt.get("1.0", "end-1c"), font=self.font.get(), size=size, color=self.color)
        self.destroy()


class DateDialog(Dialog):
    def __init__(self, master, path):
        super().__init__(master, "Дата файла")
        b = self.body
        label(b, os.path.basename(path), fg=P["text"], size=10, wrap=380).pack(anchor="w")
        label(b, "Новая дата создания и изменения файла.\nМожно просто «14:37» — тогда сегодня.").pack(
            anchor="w", pady=(4, 10))
        self.val = tk.StringVar(value=dt.datetime.now().strftime("%d.%m.%Y %H:%M"))
        e = ttk.Entry(b, textvariable=self.val, width=28, font=("Segoe UI", 12))
        e.pack(anchor="w")
        e.select_range(0, "end")
        e.focus_set()
        self.inner = tk.BooleanVar(value=path.lower().endswith(".pdf"))
        if path.lower().endswith(".pdf"):
            ttk.Checkbutton(b, text="И внутри PDF (дата изменения в свойствах документа)",
                            variable=self.inner).pack(anchor="w", pady=(10, 0))
        self.buttons("Применить")
        self.bind("<Return>", lambda e: self.ok())

    def ok(self):
        s, now = self.val.get().strip(), dt.datetime.now().replace(second=0, microsecond=0)
        for fmt in ("%d.%m.%Y %H:%M:%S", "%d.%m.%Y %H:%M", "%d.%m.%Y", "%H:%M"):
            try:
                t = dt.datetime.strptime(s, fmt)
                if fmt == "%H:%M":
                    t = now.replace(hour=t.hour, minute=t.minute)
                self.result = (t, self.inner.get())
                self.destroy()
                return
            except ValueError:
                pass
        messagebox.showerror(APP, "Формат: 26.11.2026 14:37  (или просто 14:37)", parent=self)


class Palette(tk.Toplevel):
    """Палитра команд (Ctrl+K): найти любое действие по названию."""

    def __init__(self, app):
        super().__init__(app)
        self.app = app
        self.overrideredirect(True)
        self.attributes("-topmost", True)
        self.configure(bg=P["border"])
        k = app.k
        w = int(560 * k)
        x = app.winfo_rootx() + (app.winfo_width() - w) // 2
        y = app.winfo_rooty() + int(90 * k)
        self.geometry(f"{w}x{int(380 * k)}+{x}+{y}")
        inner = tk.Frame(self, bg=P["card"])
        inner.pack(fill="both", expand=True, padx=1, pady=1)
        top = tk.Frame(inner, bg=P["card"])
        top.pack(fill="x", padx=12, pady=(10, 6))
        tk.Label(top, text=icon("find"), bg=P["card"], fg=P["muted"], font=ifont(12)).pack(side="left")
        self.q = tk.StringVar()
        e = tk.Entry(top, textvariable=self.q, relief="flat", font=("Segoe UI", 13), bg=P["card"], fg=P["text"],
                     insertbackground=P["text"])
        e.pack(side="left", fill="x", expand=True, padx=8)
        tk.Label(top, text="Esc", bg=P["card"], fg=P["faint"], font=("Segoe UI", 8)).pack(side="right")
        tk.Frame(inner, bg=P["border"], height=1).pack(fill="x")
        self.lb = tk.Listbox(inner, relief="flat", bd=0, highlightthickness=0, font=("Segoe UI", 11),
                             bg=P["card"], fg=P["text"], selectbackground=P["accent"], selectforeground="white",
                             activestyle="none")
        self.lb.pack(fill="both", expand=True, padx=6, pady=6)
        self.cmds = app.commands()
        self.q.trace_add("write", lambda *a: self.refresh())
        e.bind("<Down>", lambda ev: self.move(1))
        e.bind("<Up>", lambda ev: self.move(-1))
        e.bind("<Return>", lambda ev: self.run())
        e.bind("<Escape>", lambda ev: self.destroy())
        self.lb.bind("<Double-Button-1>", lambda ev: self.run())
        self.lb.bind("<Return>", lambda ev: self.run())
        self.lb.bind("<Escape>", lambda ev: self.destroy())
        self.bind("<FocusOut>", lambda ev: self.after(150, self._maybe_close))
        self.refresh()
        e.focus_force()

    def _maybe_close(self):
        try:
            if self.winfo_exists() and self.focus_get() is None:
                self.destroy()
        except Exception:
            pass

    def refresh(self):
        words = self.q.get().lower().split()
        self.shown = [c for c in self.cmds if all(w in (c[0] + " " + c[3]).lower() for w in words)]
        self.lb.delete(0, "end")
        for title, key, _, _ in self.shown:
            self.lb.insert("end", f"  {title}" + (f"   ·  {key}" if key else ""))
        if self.shown:
            self.lb.selection_set(0)

    def move(self, d):
        if not self.shown:
            return "break"
        cur = (self.lb.curselection() or (0,))[0]
        n = max(0, min(len(self.shown) - 1, cur + d))
        self.lb.selection_clear(0, "end")
        self.lb.selection_set(n)
        self.lb.see(n)
        return "break"

    def run(self):
        sel = self.lb.curselection()
        if sel and self.shown:
            fn = self.shown[sel[0]][2]
            self.destroy()
            self.app.after(10, fn)


# ====================================================================== приложение
class App(TkBase):
    TOOLS = [
        ("erase", "erase", "Стереть область", "штампы, номера, подписи", "E"),
        ("edit", "edit", "Править текст", "клик по надписи", "T"),
        ("add", "add", "Добавить текст", "клик в нужное место", "A"),
        ("image", "image", "Картинка", "подпись, печать, логотип", "I"),
        ("find", "find", "Найти и заменить", "по всему документу", "F"),
        ("pages", "pages", "Страницы", "повернуть, удалить, вынести", "P"),
        ("doc", "doc", "Документ", "нумерация, знак, сжатие, пароль…", "D"),
    ]
    KEYCODES = {69: "erase", 84: "edit", 65: "add", 73: "image", 70: "find", 80: "pages", 68: "doc"}
    HINTS = {
        "erase": "Обведите мышкой, что стереть. Областей может быть несколько — они общие для всех страниц. "
                 "Правый клик по области — убрать её.",
        "edit": "Наведите на надпись — она подсветится. Клик — исправить, правый клик — удалить.",
        "add": "Кликните туда, где должен начинаться текст (это нижняя линия строки).",
        "image": "Выберите картинку и обведите на листе место для неё.",
        "find": "Найденное подсвечивается синим, текущее — оранжевым. Enter — следующее.",
        "pages": "Действия применяются к выбранным страницам. Листы можно перетаскивать мышкой в миниатюрах слева.",
        "doc": "Операции над всем документом. Всё отменяется Ctrl+Z.",
    }

    def __init__(self, path=None):
        super().__init__()
        global ICON_FONT
        fams = set(tkfont.families(self))
        ICON_FONT = next((f for f in ("Segoe Fluent Icons", "Segoe MDL2 Assets") if f in fams), None)
        self.k = max(1.0, self.winfo_fpixels("1i") / 96)
        self.cfg = Settings()
        apply_palette(self.cfg.get("theme", "system"))
        self.fonts = FontManager()
        self.title(APP)
        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        self.geometry(f"{min(int(1500 * self.k), sw - 60)}x{min(int(940 * self.k), sh - 100)}+20+20")
        self.minsize(int(1050 * self.k), int(620 * self.k))
        try:
            self.state("zoomed")
        except tk.TclError:
            pass
        try:
            self._icon = tk.PhotoImage(file=resource("icon.png"))
            self.iconphoto(True, self._icon)
        except Exception:
            pass

        self.doc = self.path = None
        self.page_no, self.zoom, self.fit = 0, 1.0, "page"
        self.areas, self.hits, self.hit_i = [], [], -1
        self.undo, self.redo = [], []
        self.dirty = False
        self.image_path = None
        self._drag = self._img = self._spans = None
        self._thumbs, self._thumb_gen, self._thumb_queue = [], 0, []
        self._tdrag = None
        self._resize_job = None
        self.update_info = None
        self.ox = self.oy = 12
        self.tool = "erase"
        self.vars = {}

        self.bind_all("<MouseWheel>", self._side_wheel, add="+")
        self.bind("<KeyPress>", self.on_key)
        self.bind("<Prior>", lambda e: self._typing() or self.goto(self.page_no - 1))
        self.bind("<Next>", lambda e: self._typing() or self.goto(self.page_no + 1))
        self.bind("<Delete>", lambda e: self._typing() or self.clear_areas())
        self.bind("<Escape>", lambda e: self.clear_areas())
        self.bind("<F1>", lambda e: self.show_help())
        self.protocol("WM_DELETE_WINDOW", self.on_close)

        self.build_ui()
        self.after(80, self.show_empty)
        self.after(300, lambda: dark_titlebar(self))
        self.after(400, self.check_recovery)
        self.after(60_000, self.autosave_tick)
        if self.cfg.get("update_check") and self.update_source:
            self.after(3000, lambda: self.check_updates(silent=True))
        if path:
            self.after(200, lambda: self.open_pdf(path))

    # ------------------------------------------------------------------ тема и каркас
    def _style(self):
        st = ttk.Style(self)
        st.theme_use("clam")
        st.configure(".", background=P["card"], foreground=P["text"], font=("Segoe UI", 10))
        st.configure("TRadiobutton", background=P["card"], foreground=P["text"], indicatorbackground=P["card"],
                     indicatorforeground=P["accent"], indicatormargin=(0, 0, 6, 0),
                     upperbordercolor=P["radio_border"], lowerbordercolor=P["radio_border"])
        st.map("TRadiobutton", background=[("active", P["card"])], indicatorbackground=[("active", P["accent_soft"])])
        st.configure("TCheckbutton", background=P["card"], foreground=P["text"], indicatorbackground=P["card"],
                     indicatorforeground="white", indicatormargin=(0, 0, 6, 0),
                     upperbordercolor=P["radio_border"], lowerbordercolor=P["radio_border"])
        st.map("TCheckbutton", background=[("active", P["card"])],
               indicatorbackground=[("selected", P["accent"]), ("active", P["accent_soft"])],
               upperbordercolor=[("selected", P["accent"])], lowerbordercolor=[("selected", P["accent"])])
        for w in ("TEntry", "TCombobox", "TSpinbox"):
            st.configure(w, fieldbackground=P["input"], foreground=P["text"], bordercolor=P["border"],
                         lightcolor=P["border"], darkcolor=P["border"], insertcolor=P["text"], padding=4,
                         background=P["card"], arrowcolor=P["muted"], selectbackground=P["accent"],
                         selectforeground="white")
            st.map(w, bordercolor=[("focus", P["accent"])], lightcolor=[("focus", P["accent"])],
                   fieldbackground=[("readonly", P["input"])], foreground=[("readonly", P["text"])])
        for o in ("Vertical", "Horizontal"):
            st.configure(f"{o}.TScrollbar", background=P["scroll"], troughcolor=P["bg"], bordercolor=P["bg"],
                         arrowcolor=P["muted"], lightcolor=P["scroll"], darkcolor=P["scroll"])
            st.map(f"{o}.TScrollbar", background=[("active", P["faint"])])
        for opt, val in (("*TCombobox*Listbox.background", P["input"]), ("*TCombobox*Listbox.foreground", P["text"]),
                         ("*TCombobox*Listbox.selectBackground", P["accent"]),
                         ("*TCombobox*Listbox.selectForeground", "white"), ("*Menu.background", P["card"]),
                         ("*Menu.foreground", P["text"]), ("*Menu.activeBackground", P["accent"]),
                         ("*Menu.activeForeground", "white")):
            self.option_add(opt, val)
        self.configure(bg=P["bg"])

    def build_ui(self):
        self._style()
        k = self.k
        # ---- верхняя панель
        self.topbar = top = tk.Frame(self, bg=P["card"], highlightthickness=1, highlightbackground=P["border"])
        top.pack(fill="x")
        row = tk.Frame(top, bg=P["card"], padx=10, pady=6)
        row.pack(fill="x")
        logo = tk.Frame(row, bg=P["card"])
        logo.pack(side="left", padx=(0, 14))
        tk.Label(logo, text=icon("erase"), bg=P["accent"], fg="white", width=2, font=ifont(12)).pack(side="left", ipady=2)
        tk.Label(logo, text=" PDF-ластик", bg=P["card"], fg=P["text"], font=("Segoe UI Semibold", 12)).pack(side="left")

        def sep():
            tk.Frame(row, bg=P["border"], width=1).pack(side="left", fill="y", padx=8, pady=4)

        Btn(row, "Открыть", "open", self.ask_open, tip="Открыть PDF (Ctrl+O)").pack(side="left")
        Btn(row, "Сохранить как…", "save", self.save_as, tip="Сохранить копию (Ctrl+S)").pack(side="left", padx=2)
        sep()
        Btn(row, None, "undo", self.do_undo, tip="Отменить (Ctrl+Z)").pack(side="left")
        Btn(row, None, "redo", self.do_redo, tip="Вернуть (Ctrl+Y)").pack(side="left", padx=2)
        sep()
        Btn(row, None, "prev", lambda: self.goto(self.page_no - 1), tip="Предыдущая (PageUp)").pack(side="left")
        self.page_var = tk.StringVar(value="—")
        pe = ttk.Entry(row, textvariable=self.page_var, width=5, justify="center")
        pe.pack(side="left", padx=4)
        pe.bind("<Return>", lambda e: self._goto_typed())
        self.count_lbl = tk.Label(row, text="/ —", bg=P["card"], fg=P["muted"], font=("Segoe UI", 10))
        self.count_lbl.pack(side="left")
        Btn(row, None, "next", lambda: self.goto(self.page_no + 1), tip="Следующая (PageDown)").pack(side="left", padx=(4, 0))
        sep()
        Btn(row, None, "zoomout", lambda: self.set_zoom(self.zoom / 1.25), tip="Уменьшить (Ctrl −)").pack(side="left")
        self.zoom_lbl = tk.Label(row, text="—", bg=P["card"], fg=P["text"], width=5, font=("Segoe UI", 10))
        self.zoom_lbl.pack(side="left")
        Btn(row, None, "zoomin", lambda: self.set_zoom(self.zoom * 1.25), tip="Увеличить (Ctrl +)").pack(side="left")
        Btn(row, None, "fit", lambda: self.zoom_fit("page"), tip="Лист целиком (Ctrl+0)").pack(side="left", padx=(2, 0))
        Btn(row, None, "width", lambda: self.zoom_fit("width"), tip="По ширине (Ctrl+9)").pack(side="left")

        Btn(row, None, "help", self.show_help, tip="Подсказка (F1)").pack(side="right")
        Btn(row, None, "gear", self.settings_dialog, tip="Настройки").pack(side="right", padx=2)
        Btn(row, None, "sun" if P.get("dark") else "moon", self.toggle_theme,
            tip="Светлая тема" if P.get("dark") else "Тёмная тема").pack(side="right")
        Btn(row, "Все команды", "cmd", self.open_palette, kind="outline", tip="Палитра команд (Ctrl+K)").pack(
            side="right", padx=8)
        Btn(row, "Дата файла", "clock", self.file_date_dialog, tip="Поставить файлу дату и время").pack(side="right")

        # ---- плашка обновления (показывается при необходимости)
        self.banner = tk.Frame(self, bg=P["accent_soft"])

        # ---- строка состояния
        bottom = tk.Frame(self, bg=P["card"], highlightthickness=1, highlightbackground=P["border"])
        bottom.pack(fill="x", side="bottom")
        self.status = tk.StringVar(value="Готов к работе")
        self.status_lbl = tk.Label(bottom, textvariable=self.status, bg=P["card"], fg=P["muted"], anchor="w",
                                   font=("Segoe UI", 9), padx=10, pady=4)
        self.status_lbl.pack(side="left", fill="x", expand=True)
        tk.Label(bottom, text=f"v{VERSION}", bg=P["card"], fg=P["faint"], font=("Segoe UI", 8), padx=10).pack(side="right")
        self.info = tk.Label(bottom, text="", bg=P["card"], fg=P["faint"], font=("Segoe UI", 9), padx=6)
        self.info.pack(side="right")

        body = tk.Frame(self, bg=P["bg"])
        body.pack(fill="both", expand=True)

        # ---- миниатюры
        left = tk.Frame(body, bg=P["bg"], width=int(176 * k))
        left.pack(side="left", fill="y")
        left.pack_propagate(False)
        tk.Label(left, text="СТРАНИЦЫ", bg=P["bg"], fg=P["faint"], font=("Segoe UI Semibold", 8), anchor="w").pack(
            fill="x", padx=14, pady=(10, 4))
        self.tcv = tk.Canvas(left, bg=P["bg"], highlightthickness=0)
        tsb = ttk.Scrollbar(left, orient="vertical", command=self.tcv.yview)
        self.tcv.configure(yscrollcommand=tsb.set)
        tsb.pack(side="right", fill="y")
        self.tcv.pack(side="left", fill="both", expand=True)
        self.tcv.bind("<ButtonPress-1>", self.on_thumb_press)
        self.tcv.bind("<B1-Motion>", self.on_thumb_drag)
        self.tcv.bind("<ButtonRelease-1>", self.on_thumb_release)
        self.tcv.bind("<Button-3>", self.on_thumb_menu)

        # ---- правая панель
        side = tk.Frame(body, bg=P["bg"], width=int(340 * k))
        side.pack(side="right", fill="y")
        side.pack_propagate(False)
        tools_card, tools = card(side, "Инструменты")
        tools_card.pack(fill="x", padx=(8, 12), pady=(10, 6))
        tools.pack_configure(padx=0, pady=(2, 6))
        self.tool_items = {}
        for key, ico, title, sub, hot in self.TOOLS:
            ti = ToolItem(tools, ico, title, sub, hot, lambda k_=key: self.set_tool(k_))
            ti.pack(fill="x")
            self.tool_items[key] = ti
        self.hint_lbl = tk.Label(side, text="", bg=P["bg"], fg=P["muted"], font=("Segoe UI", 9), justify="left",
                                 anchor="w", wraplength=int(305 * k))
        self.hint_lbl.pack(fill="x", padx=(12, 14), pady=(0, 6))
        wrap = tk.Frame(side, bg=P["bg"])
        wrap.pack(fill="both", expand=True, padx=(8, 4))
        self.side_cv = tk.Canvas(wrap, bg=P["bg"], highlightthickness=0)
        self.side_sb = ttk.Scrollbar(wrap, orient="vertical", command=self.side_cv.yview)
        self.side_cv.configure(yscrollcommand=self.side_sb.set)
        self.side_cv.pack(side="left", fill="both", expand=True)
        self.panel_host = tk.Frame(self.side_cv, bg=P["bg"])
        win = self.side_cv.create_window(0, 0, window=self.panel_host, anchor="nw")
        self.side_cv.bind("<Configure>", lambda e: (self.side_cv.itemconfig(win, width=e.width), self._side_scroll()))
        self.panel_host.bind("<Configure>", lambda e: self._side_scroll())
        self.panels = {key: getattr(self, f"_panel_{key}")(self.panel_host) for key, *_ in self.TOOLS}

        # ---- просмотр
        view = tk.Frame(body, bg=P["view"])
        view.pack(side="left", fill="both", expand=True, pady=(10, 10))
        self.cv = tk.Canvas(view, bg=P["view"], highlightthickness=0)
        ys = ttk.Scrollbar(view, orient="vertical", command=self.cv.yview)
        xs = ttk.Scrollbar(view, orient="horizontal", command=self.cv.xview)
        self.cv.configure(yscrollcommand=ys.set, xscrollcommand=xs.set)
        self.cv.grid(row=0, column=0, sticky="nsew")
        ys.grid(row=0, column=1, sticky="ns")
        xs.grid(row=1, column=0, sticky="ew")
        view.rowconfigure(0, weight=1)
        view.columnconfigure(0, weight=1)
        cv = self.cv
        cv.bind("<ButtonPress-1>", self.on_press)
        cv.bind("<B1-Motion>", self.on_motion)
        cv.bind("<ButtonRelease-1>", self.on_release)
        cv.bind("<Button-3>", self.on_right)
        cv.bind("<Motion>", self.on_hover)
        cv.bind("<Leave>", lambda e: cv.delete("hover"))
        cv.bind("<MouseWheel>", self.on_wheel)
        cv.bind("<ButtonPress-2>", lambda e: cv.scan_mark(e.x, e.y))
        cv.bind("<B2-Motion>", lambda e: cv.scan_dragto(e.x, e.y, gain=1))
        cv.bind("<Configure>", self._on_resize)
        if DND_FILES:
            for w in (cv, self.tcv):
                w.drop_target_register(DND_FILES)
                w.dnd_bind("<<Drop>>", self.on_drop)
        self.set_tool(self.tool)
        if self.update_info:
            self.show_update_banner(self.update_info)

    def _var(self, name, factory, default):
        """Переменные переживают пересборку интерфейса (смену темы)."""
        if name not in self.vars:
            self.vars[name] = factory(value=default)
        return self.vars[name]

    def rebuild_ui(self):
        for w in self.winfo_children():
            if not isinstance(w, tk.Toplevel):
                w.destroy()
        self._thumbs = []
        self.build_ui()
        dark_titlebar(self)
        if self.doc:
            self.update_idletasks()
            self.render()
            self.build_thumbs()
            self.update_title()
        else:
            self.after(50, self.show_empty)

    def toggle_theme(self):
        self.cfg["theme"] = "light" if P.get("dark") else "dark"
        self.cfg.save()
        apply_palette(self.cfg["theme"])
        self.rebuild_ui()
        self.set_status("Тема: " + ("тёмная" if P["dark"] else "светлая"), P["ok"])

    def _side_scroll(self):
        if not self.side_cv.winfo_exists():
            return
        self.side_cv.configure(scrollregion=self.side_cv.bbox("all"))
        need = self.panel_host.winfo_reqheight() > self.side_cv.winfo_height() + 2
        if need and not self.side_sb.winfo_ismapped():
            self.side_sb.pack(side="right", fill="y")
        elif not need and self.side_sb.winfo_ismapped():
            self.side_sb.pack_forget()
            self.side_cv.yview_moveto(0)

    def _side_wheel(self, e):
        try:
            w = self.winfo_containing(e.x_root, e.y_root)
        except Exception:
            return
        chain = []
        while w is not None:
            chain.append(w)
            w = getattr(w, "master", None)
        if getattr(self, "side_cv", None) in chain:
            bb = self.side_cv.bbox("all")
            if bb and bb[3] > self.side_cv.winfo_height():
                self.side_cv.yview_scroll(-1 if e.delta > 0 else 1, "units")
        elif getattr(self, "tcv", None) in chain:
            self.tcv.yview_scroll(-1 if e.delta > 0 else 1, "units")

    def _typing(self):
        return isinstance(self.focus_get(), (tk.Entry, ttk.Entry, tk.Text, ttk.Combobox, ttk.Spinbox))

    def on_key(self, e):
        """Горячие клавиши по коду клавиши — работают в любой раскладке."""
        try:
            if e.widget.winfo_toplevel() is not self:
                return
        except Exception:
            pass
        ctrl, shift = e.state & 0x4, e.state & 0x1
        kc = e.keycode
        if ctrl:
            act = {90: self.do_redo if shift else self.do_undo, 89: self.do_redo,
                   83: self.save_as, 79: self.ask_open, 48: lambda: self.zoom_fit("page"),
                   57: lambda: self.zoom_fit("width"), 75: self.open_palette, 80: self.print_doc,
                   187: lambda: self.set_zoom(self.zoom * 1.25), 107: lambda: self.set_zoom(self.zoom * 1.25),
                   189: lambda: self.set_zoom(self.zoom / 1.25), 109: lambda: self.set_zoom(self.zoom / 1.25),
                   70: lambda: (self.set_tool("find"), self.find_entry.focus_set())}.get(kc)
            if act and not (self._typing() and kc in (90, 89)):
                act()
                return "break"
        elif not self._typing() and kc in self.KEYCODES and not e.state & 0x20000:
            self.set_tool(self.KEYCODES[kc])

    # ---------- общие куски панелей
    @property
    def scope(self):
        return self._var("scope", tk.StringVar, "cur")

    @property
    def range_var(self):
        return self._var("range", tk.StringVar, "1-")

    def _scope_box(self, parent, title="Где"):
        c, b = card(parent, title)
        ttk.Radiobutton(b, text="Только эта страница", value="cur", variable=self.scope).pack(anchor="w", pady=1)
        ttk.Radiobutton(b, text="Все страницы", value="all", variable=self.scope).pack(anchor="w", pady=1)
        row = tk.Frame(b, bg=P["card"])
        row.pack(anchor="w", fill="x", pady=1)
        ttk.Radiobutton(row, text="Страницы:", value="range", variable=self.scope).pack(side="left")
        ent = ttk.Entry(row, textvariable=self.range_var, width=13)
        ent.pack(side="left", padx=6)
        ent.bind("<FocusIn>", lambda e: self.scope.set("range"))
        label(b, "например: 3-33, 40", fg=P["faint"], size=8).pack(anchor="w", padx=(22, 0))
        return c

    def _panel_erase(self, host):
        f = tk.Frame(host, bg=P["bg"])
        act = tk.Frame(f, bg=P["bg"])
        act.pack(fill="x", pady=(0, 8))
        Btn(act, "Стереть", "check", self.apply_areas, kind="primary", pad=(14, 8)).pack(side="right")
        Btn(act, None, "clear", self.clear_areas, kind="outline", tip="Убрать все области (Esc)",
            pad=(9, 8)).pack(side="right", padx=6)
        self.areas_lbl = tk.Label(act, text=f"Областей: {len(self.areas)}", bg=P["bg"], fg=P["muted"],
                                  font=("Segoe UI", 9))
        self.areas_lbl.pack(side="left")
        c, b = card(f, "Что стереть")
        c.pack(fill="x")
        mode = self._var("mode", tk.StringVar, "all")
        for key, v in [("all", "Всё в области"), ("text", "Только текст"), ("white", "Закрасить белым")]:
            ttk.Radiobutton(b, text=v, value=key, variable=mode).pack(anchor="w", pady=1)
        ttk.Checkbutton(b, text="Беречь рамку листа и линии,\nвыходящие за область",
                        variable=self._var("keep", tk.BooleanVar, True)).pack(anchor="w", pady=(8, 0))
        self._scope_box(f).pack(fill="x", pady=(8, 0))
        return f

    def _fonts_card(self, f):
        c, b = card(f, "Шрифты")
        auto = self._var("auto_fonts", tk.BooleanVar, bool(self.cfg.get("auto_fonts", True)))
        ttk.Checkbutton(b, text="Догружать недостающие шрифты", variable=auto,
                        command=lambda: (self.cfg.update(auto_fonts=bool(auto.get())), self.cfg.save())).pack(anchor="w")
        label(b, "В комплекте 70+ популярных шрифтов с кириллицей: Roboto, PT Sans/Serif, Montserrat, Golos, "
                 "Inter, ГОСТ osifont, рукописные… Если нужного нет — возьмём из PDF или скачаем.",
              size=8, wrap=int(290 * self.k)).pack(anchor="w", pady=(6, 0))
        Btn(b, "Папка скачанных шрифтов", "folder", self.open_fonts_dir, kind="outline").pack(anchor="w", pady=(8, 0))
        return c

    def open_fonts_dir(self):
        os.makedirs(USER_FONTS, exist_ok=True)
        os.startfile(USER_FONTS)

    def _panel_edit(self, host):
        f = tk.Frame(host, bg=P["bg"])
        c, b = card(f, "Как это работает")
        c.pack(fill="x")
        label(b, "Шрифт, размер и цвет подставятся как у исходной надписи. Новый текст встаёт на ту же строку.",
              wrap=int(290 * self.k)).pack(anchor="w")
        self._fonts_card(f).pack(fill="x", pady=8)
        return f

    def _panel_add(self, host):
        f = tk.Frame(host, bg=P["bg"])
        c, b = card(f, "Подсказка")
        c.pack(fill="x")
        label(b, "Можно несколько строк — переносите Enter. Последние шрифт, размер и цвет запоминаются. "
                 "Для подписи от руки попробуйте Caveat или Marck Script.", wrap=int(290 * self.k)).pack(anchor="w")
        self._fonts_card(f).pack(fill="x", pady=8)
        return f

    def _panel_image(self, host):
        f = tk.Frame(host, bg=P["bg"])
        c, b = card(f, "Картинка")
        c.pack(fill="x")
        Btn(b, "Выбрать файл…", "image", self.pick_image, kind="outline").pack(fill="x")
        self.img_lbl = label(b, os.path.basename(self.image_path) if self.image_path else "не выбрана",
                             fg=P["text"] if self.image_path else P["faint"])
        self.img_lbl.pack(anchor="w", pady=(6, 6))
        ttk.Checkbutton(b, text="Сохранять пропорции",
                        variable=self._var("keep_prop", tk.BooleanVar, True)).pack(anchor="w")
        label(b, "Для подписи и печати лучше PNG с прозрачным фоном.", fg=P["faint"], size=8,
              wrap=int(290 * self.k)).pack(anchor="w", pady=(6, 0))
        self._scope_box(f, "На какие страницы").pack(fill="x", pady=8)
        return f

    def _panel_find(self, host):
        f = tk.Frame(host, bg=P["bg"])
        c, b = card(f, "Найти и заменить")
        c.pack(fill="x")
        label(b, "Найти", fg=P["text"]).pack(anchor="w")
        self.find_var = self._var("find", tk.StringVar, "")
        self.find_entry = ttk.Entry(b, textvariable=self.find_var)
        self.find_entry.pack(fill="x", pady=(2, 8))
        self.find_entry.bind("<Return>", lambda e: self.next_hit(1) if self.hits else self.find_text())
        label(b, "Заменить на", fg=P["text"]).pack(anchor="w")
        self.repl_var = self._var("repl", tk.StringVar, "")
        ttk.Entry(b, textvariable=self.repl_var).pack(fill="x", pady=(2, 10))
        row = tk.Frame(b, bg=P["card"])
        row.pack(fill="x")
        Btn(row, "Найти", "find", self.find_text, kind="outline").pack(side="left", fill="x", expand=True)
        Btn(row, None, "up", lambda: self.next_hit(-1), kind="outline", tip="Предыдущее").pack(side="left", padx=(6, 0))
        Btn(row, None, "down", lambda: self.next_hit(1), kind="outline", tip="Следующее (Enter)").pack(side="left", padx=(4, 0))
        Btn(b, "Заменить всё", "check", self.replace_hits, kind="primary").pack(fill="x", pady=(6, 0))
        Btn(b, "Удалить всё найденное", "delete", self.delete_hits, kind="danger").pack(fill="x", pady=(6, 0))
        self.find_lbl = label(b, "", wrap=int(290 * self.k))
        self.find_lbl.pack(anchor="w", pady=(8, 0))
        self._scope_box(f, "Где искать").pack(fill="x", pady=8)
        return f

    def _panel_pages(self, host):
        f = tk.Frame(host, bg=P["bg"])
        self._scope_box(f, "Какие страницы").pack(fill="x")
        c, b = card(f, "Действия")
        c.pack(fill="x", pady=8)
        row = tk.Frame(b, bg=P["card"])
        row.pack(fill="x")
        Btn(row, "Влево", "rotl", lambda: self.rotate_pages(-90), kind="outline").pack(side="left", fill="x", expand=True)
        Btn(row, "Вправо", "rotr", lambda: self.rotate_pages(90), kind="outline").pack(
            side="left", fill="x", expand=True, padx=(6, 0))
        for text, ico, fn, kind in [("Дублировать", "copy", self.duplicate_pages, "outline"),
                                    ("Вставить пустую после текущей", "blank", self.insert_blank, "outline"),
                                    ("Сохранить в отдельный PDF…", "export", self.extract_pages, "outline"),
                                    ("Удалить страницы", "delete", self.delete_pages, "danger")]:
            Btn(b, text, ico, fn, kind=kind).pack(fill="x", pady=(6, 0))
        return f

    def _panel_doc(self, host):
        f = tk.Frame(host, bg=P["bg"])
        groups = [
            ("Оформление", [("Нумерация страниц…", "number", self.numbering_dialog),
                            ("Водяной знак…", "water", self.watermark_dialog)]),
            ("Файл", [("Свойства документа…", "info", self.properties_dialog),
                      ("Вставить страницы из PDF…", "merge", self.insert_pdf),
                      ("Сжать и сохранить…", "zip", self.compress_dialog),
                      ("Сохранить с паролем…", "lock", self.password_dialog),
                      ("Страницы → картинки…", "photo", self.export_dialog),
                      ("Печать", "print", self.print_doc)]),
            ("Много файлов", [("Пакетная обработка…", "batch", self.batch_dialog)]),
        ]
        for title, items in groups:
            c, b = card(f, title)
            c.pack(fill="x", pady=(0, 8))
            for text, ico, fn in items:
                Btn(b, text, ico, fn, kind="ghost").pack(fill="x", pady=1)
        return f

    def set_tool(self, key):
        self.tool = key
        for k_, ti in self.tool_items.items():
            ti.select(k_ == key)
        for p in self.panels.values():
            p.pack_forget()
        self.panels[key].pack(fill="x", padx=(0, 4), pady=(0, 10))
        self.side_cv.yview_moveto(0)
        self.after_idle(self._side_scroll)
        self.hint_lbl.config(text=self.HINTS[key])
        self._cursor()
        self.cv.delete("hover")
        if self.doc:
            self.draw_overlays()

    def _cursor(self):
        if self.cv.winfo_exists():
            self.cv.config(cursor={"erase": "crosshair", "edit": "xterm", "add": "xterm",
                                   "image": "crosshair"}.get(self.tool, "arrow"))

    # ------------------------------------------------------------------ палитра команд
    def commands(self):
        T = self.set_tool
        return [
            ("Открыть PDF", "Ctrl+O", self.ask_open, "файл"),
            ("Сохранить как…", "Ctrl+S", self.save_as, "файл копия"),
            ("Печать", "Ctrl+P", self.print_doc, "принтер"),
            ("Отменить", "Ctrl+Z", self.do_undo, ""), ("Вернуть", "Ctrl+Y", self.do_redo, "повторить"),
            ("Стереть область", "E", lambda: T("erase"), "ластик штамп"),
            ("Править текст", "T", lambda: T("edit"), "редактировать надпись"),
            ("Добавить текст", "A", lambda: T("add"), "надпись"),
            ("Вставить картинку / подпись", "I", lambda: T("image"), "изображение печать логотип"),
            ("Найти и заменить", "Ctrl+F", lambda: (T("find"), self.find_entry.focus_set()), "поиск"),
            ("Страницы: повернуть, удалить, вынести", "P", lambda: T("pages"), "лист"),
            ("Нумерация страниц…", "", self.numbering_dialog, "номер лист"),
            ("Водяной знак…", "", self.watermark_dialog, "образец черновик"),
            ("Свойства документа (автор, название)…", "", self.properties_dialog, "метаданные"),
            ("Очистить метаданные", "", self.clear_metadata, "приватность автор"),
            ("Вставить страницы из другого PDF…", "", self.insert_pdf, "объединить склеить merge"),
            ("Сжать и сохранить…", "", self.compress_dialog, "уменьшить размер оптимизировать"),
            ("Сохранить с паролем…", "", self.password_dialog, "защита шифрование"),
            ("Экспорт страниц в картинки…", "", self.export_dialog, "png jpg"),
            ("Пакетная обработка файлов…", "", self.batch_dialog, "много папка"),
            ("Дублировать страницы", "", self.duplicate_pages, "копия"),
            ("Вставить пустую страницу", "", self.insert_blank, "лист"),
            ("Повернуть влево", "", lambda: self.rotate_pages(-90), ""),
            ("Повернуть вправо", "", lambda: self.rotate_pages(90), ""),
            ("Удалить страницы…", "", self.delete_pages, ""),
            ("Дата файла…", "", self.file_date_dialog, "время создания изменения"),
            ("Лист целиком", "Ctrl+0", lambda: self.zoom_fit("page"), "масштаб"),
            ("По ширине", "Ctrl+9", lambda: self.zoom_fit("width"), "масштаб"),
            ("Тёмная / светлая тема", "", self.toggle_theme, "оформление ночь"),
            ("Настройки…", "", self.settings_dialog, "параметры"),
            ("Проверить обновления", "", lambda: self.check_updates(silent=False), "версия"),
            ("Открыть папку с файлом", "", self.reveal_file, "проводник"),
            ("Справка", "F1", self.show_help, "помощь клавиши"),
        ]

    def open_palette(self):
        Palette(self)

    # ------------------------------------------------------------------ пустой экран
    def show_empty(self):
        if self.doc or not self.cv.winfo_exists():
            return
        cv = self.cv
        cv.delete("all")
        w, h = max(cv.winfo_width(), 400), max(cv.winfo_height(), 300)
        cx, cy = w // 2, h // 2 - 70
        cv.create_text(cx, cy - 40, text=icon("doc"), fill="#8a939e", font=ifont(48))
        cv.create_text(cx, cy + 30, text="Откройте PDF", fill="#ffffff", font=("Segoe UI Semibold", 18))
        cv.create_text(cx, cy + 62, fill="#b8bfc8", font=("Segoe UI", 11),
                       text="Ctrl+O, кнопка «Открыть»" + (" или перетащите файл сюда" if DND_FILES else ""))
        cv.create_text(cx, cy + 86, fill="#8a939e", font=("Segoe UI", 9), text="Ctrl+K — все команды")
        recent = [p for p in self.cfg.get("recent", []) if os.path.exists(p)][:6]
        if recent:
            cv.create_text(cx, cy + 128, text="НЕДАВНИЕ", fill="#8a939e", font=("Segoe UI Semibold", 8))
            for i, p in enumerate(recent):
                tag = f"rec{i}"
                cv.create_text(cx, cy + 156 + i * 26, text=os.path.basename(p), fill="#93c5fd",
                               font=("Segoe UI", 11, "underline"), tags=(tag, "rec"))
                cv.tag_bind(tag, "<Button-1>", lambda e, p_=p: self.open_pdf(p_))
                cv.tag_bind(tag, "<Enter>", lambda e: cv.config(cursor="hand2"))
                cv.tag_bind(tag, "<Leave>", lambda e: self._cursor())

    # ------------------------------------------------------------------ файл
    def on_drop(self, e):
        files = [f for f in self.tk.splitlist(e.data) if f.lower().endswith(".pdf")]
        if files and self.confirm_discard():
            self.open_pdf(files[0])

    def ask_open(self):
        if not self.confirm_discard():
            return
        p = filedialog.askopenfilename(title="Открыть PDF", parent=self,
                                       filetypes=[("PDF", "*.pdf"), ("Все файлы", "*.*")])
        if p:
            self.open_pdf(p)

    def _open_doc(self, p):
        doc = fitz.open(p)
        if not doc.is_pdf:
            raise ValueError("Это не PDF")
        if doc.needs_pass:
            pw = simpledialog.askstring(APP, f"«{os.path.basename(p)}» защищён паролем. Пароль:", show="*",
                                        parent=self)
            if not pw or not doc.authenticate(pw):
                raise ValueError("Неверный пароль")
        return doc

    def open_pdf(self, p, doc=None):
        try:
            doc = doc or self._open_doc(p)
        except Exception as e:
            messagebox.showerror(APP, f"Не удалось открыть файл:\n{e}", parent=self)
            return
        if self.doc:
            self.doc.close()
        self.clear_recovery()
        self.doc, self.path = doc, p
        self.undo.clear()
        self.redo.clear()
        self.hits.clear()
        self.areas.clear()
        self.dirty = False
        self.page_no, self.fit = 0, "page"
        self.range_var.set(f"1-{len(doc)}")
        if os.path.exists(p):
            self.cfg.add_recent(os.path.abspath(p))
        self.update_title()
        self.render()
        self.build_thumbs()
        size = f", {human_size(os.path.getsize(p))}" if os.path.exists(p) else ""
        self.set_status(f"Открыт {os.path.basename(p)} — {len(doc)} стр.{size}", P["ok"])

    def update_title(self):
        if self.path:
            self.title(f"{'● ' if self.dirty else ''}{os.path.basename(self.path)} — {APP}")

    def save_as(self):
        if not self.doc:
            return
        base = os.path.splitext(self.path)[0]
        p = filedialog.asksaveasfilename(
            title="Сохранить копию", defaultextension=".pdf", filetypes=[("PDF", "*.pdf")], parent=self,
            initialdir=os.path.dirname(self.path), initialfile=os.path.basename(base) + "_правка.pdf")
        if p and self.save_to(p):
            if messagebox.askyesno(APP, "Сохранено.\n\nПоставить файлу свою дату и время?", parent=self):
                self.file_date_dialog(p)

    def save_to(self, p, **save_kw):
        """Сохранить документ. С save_kw (шифрование) — это «копия», текущий файл не меняется."""
        self.busy(True, "Сохраняю…")
        try:
            try:
                self.doc.subset_fonts()
            except Exception:
                pass
            same = os.path.exists(p) and os.path.exists(self.path) and os.path.samefile(p, self.path)
            if same:
                tmp = p + ".tmp"
                self.doc.save(tmp, garbage=3, deflate=True, **save_kw)
                data = self.doc.tobytes()
                self.doc.close()
                try:
                    os.replace(tmp, p)
                    self.doc = fitz.open(p) if not save_kw else fitz.open("pdf", data)
                except Exception:
                    self.doc = fitz.open("pdf", data)
                    raise
            else:
                self.doc.save(p, garbage=3, deflate=True, **save_kw)
            if not save_kw:
                self.path = p
                self.dirty = False
                self.clear_recovery()
                self.cfg.add_recent(os.path.abspath(p))
                self.update_title()
            self.set_status(f"Сохранено: {p} ({human_size(os.path.getsize(p))})", P["ok"])
            return True
        except Exception as e:
            messagebox.showerror(APP, f"Не удалось сохранить:\n{e}", parent=self)
            return False
        finally:
            self.busy(False)

    def confirm_discard(self):
        if self.dirty:
            return messagebox.askyesno(APP, "Есть несохранённые правки. Выбросить их?", parent=self)
        return True

    def on_close(self):
        if self.confirm_discard():
            self.clear_recovery()
            self.destroy()

    def reveal_file(self):
        if self.path and os.path.exists(self.path):
            os.system(f'explorer /select,"{os.path.normpath(self.path)}"')

    # ---------- автосохранение черновика
    def autosave_tick(self):
        try:
            if self.doc and self.dirty:
                os.makedirs(RECOVERY, exist_ok=True)
                self.doc.save(os.path.join(RECOVERY, "draft.pdf"), garbage=1, deflate=True)
                with open(os.path.join(RECOVERY, "draft.json"), "w", encoding="utf-8") as f:
                    json.dump({"path": self.path, "time": dt.datetime.now().strftime("%d.%m.%Y %H:%M")}, f,
                              ensure_ascii=False)
        except Exception:
            pass
        self.after(60_000, self.autosave_tick)

    def clear_recovery(self):
        for n in ("draft.pdf", "draft.json"):
            try:
                os.remove(os.path.join(RECOVERY, n))
            except OSError:
                pass

    def check_recovery(self):
        meta = os.path.join(RECOVERY, "draft.json")
        if self.doc or not os.path.exists(meta):
            return
        try:
            with open(meta, encoding="utf-8") as f:
                info = json.load(f)
        except Exception:
            return self.clear_recovery()
        if messagebox.askyesno(APP, f"Нашёлся несохранённый черновик от {info.get('time')}\n"
                                    f"({os.path.basename(info.get('path') or '')}).\n\nВосстановить?", parent=self):
            with open(os.path.join(RECOVERY, "draft.pdf"), "rb") as f:
                data = f.read()
            self.open_pdf(info.get("path") or "черновик.pdf", doc=fitz.open("pdf", data))
            self.dirty = True
            self.update_title()
            self.set_status("Черновик восстановлен — не забудьте «Сохранить как…»", P["warn"])
        else:
            self.clear_recovery()

    # ------------------------------------------------------------------ просмотр
    def goto(self, n):
        if not self.doc:
            return
        n = max(0, min(len(self.doc) - 1, n))
        if n != self.page_no:
            self.page_no = n
            self.render()
            self.cv.yview_moveto(0)

    def _goto_typed(self):
        try:
            self.goto(int(self.page_var.get()) - 1)
        except ValueError:
            pass
        self.render()
        self.cv.focus_set()

    def zoom_fit(self, mode="page"):
        if self.doc:
            self.fit = mode
            self.render()

    def set_zoom(self, z):
        if self.doc:
            self.fit = None
            self.zoom = max(0.1, min(8.0, z))
            self.render()

    def _on_resize(self, _):
        if self._resize_job:
            self.after_cancel(self._resize_job)
        self._resize_job = self.after(150, lambda: self.render() if (self.doc and self.fit) else self.show_empty())

    def render(self):
        if not self.doc or not self.cv.winfo_exists():
            return
        page = self.doc[self.page_no]
        r = page.rect
        w = max(100, self.cv.winfo_width() - 32)
        h = max(100, self.cv.winfo_height() - 32)
        if self.fit == "page":
            self.zoom = min(w / r.width, h / r.height)
        elif self.fit == "width":
            self.zoom = (w - 14) / r.width
        pix = page.get_pixmap(matrix=fitz.Matrix(self.zoom, self.zoom), alpha=False)
        self._img = tk.PhotoImage(data=pix.tobytes("ppm"))
        self._spans = None
        self.cv.delete("all")
        cw = max(self.cv.winfo_width(), pix.width + 32)
        ch = max(self.cv.winfo_height(), pix.height + 32)
        self.ox = max(16, (cw - pix.width) // 2)
        self.oy = max(16, (ch - pix.height) // 2) if self.fit == "page" else 16
        self.cv.create_rectangle(self.ox + 3, self.oy + 4, self.ox + pix.width + 5, self.oy + pix.height + 6,
                                 fill=P["shadow"], outline="")
        self.cv.create_image(self.ox, self.oy, image=self._img, anchor="nw")
        self.cv.configure(scrollregion=(0, 0, self.ox + pix.width + 16, self.oy + pix.height + 16))
        self.page_var.set(str(self.page_no + 1))
        self.count_lbl.config(text=f"/ {len(self.doc)}")
        self.zoom_lbl.config(text=f"{self.zoom * 100:.0f}%")
        mm = r.width * 25.4 / 72, r.height * 25.4 / 72
        self.info.config(text=f"{mm[0]:.0f} × {mm[1]:.0f} мм")
        self.draw_overlays()
        self.mark_thumb()

    def pdf2cv(self, rect):
        page = self.doc[self.page_no]
        rr = fitz.Rect(rect) * page.rotation_matrix * self.zoom
        return rr.x0 + self.ox, rr.y0 + self.oy, rr.x1 + self.ox, rr.y1 + self.oy

    def cv2pdf(self, x, y):
        page = self.doc[self.page_no]
        return fitz.Point((x - self.ox) / self.zoom, (y - self.oy) / self.zoom) * page.derotation_matrix

    def draw_overlays(self):
        self.cv.delete("ov")
        if self.tool == "erase":
            for a in self.areas:
                self.cv.create_rectangle(*self.pdf2cv(a), outline="#ef4444", width=2, dash=(6, 3),
                                         fill="#ef4444", stipple="gray12", tags="ov")
        for i, (pn, r) in enumerate(self.hits):
            if pn == self.page_no:
                cur = i == self.hit_i
                self.cv.create_rectangle(*self.pdf2cv(r), outline="#f59e0b" if cur else "#3b82f6", width=2,
                                         fill="#f59e0b" if cur else "#3b82f6", stipple="gray25", tags="ov")
        if getattr(self, "areas_lbl", None) and self.areas_lbl.winfo_exists():
            self.areas_lbl.config(text=f"Областей: {len(self.areas)}")

    # ---------- миниатюры
    def build_thumbs(self):
        self._thumb_gen += 1
        gen = self._thumb_gen
        self.tcv.delete("all")
        self._thumbs = []
        tw = int(118 * self.k)
        x = (int(160 * self.k) - tw) // 2
        y = 6
        for i, page in enumerate(self.doc):
            r = page.rect
            th = int(tw * r.height / r.width)
            self.tcv.create_rectangle(x + 2, y + 3, x + tw + 2, y + th + 3, fill=P["thumb_shadow"], outline="")
            self.tcv.create_rectangle(x, y, x + tw, y + th, fill="white", outline=P["border"])
            self.tcv.create_text(x + tw // 2, y + th + 12, text=str(i + 1), fill=P["muted"], font=("Segoe UI", 9),
                                 tags=f"num{i}")
            self._thumbs.append([x, y, tw, th, None])
            y += th + 32
        self.tcv.configure(scrollregion=(0, 0, x * 2 + tw, y))
        self.mark_thumb()
        self._thumb_queue = sorted(range(len(self.doc)), key=lambda n: (abs(n - self.page_no) > 3, n))
        self.after(40, lambda: self._thumb_step(gen))

    def refresh_thumbs(self, pages):
        if len(self._thumbs) != len(self.doc):
            return self.build_thumbs()
        idle = not self._thumb_queue
        self._thumb_queue = sorted(set(self._thumb_queue) | set(pages), key=lambda n: (n != self.page_no, n))
        if idle:
            gen = self._thumb_gen
            self.after(30, lambda: self._thumb_step(gen))

    def _thumb_step(self, gen):
        if gen != self._thumb_gen or not self.doc or not self._thumb_queue or not self.tcv.winfo_exists():
            return
        i = self._thumb_queue.pop(0)
        if i < len(self.doc) and i < len(self._thumbs):
            x, y, tw, th, _ = self._thumbs[i]
            page = self.doc[i]
            z = tw / page.rect.width
            try:
                pix = page.get_pixmap(matrix=fitz.Matrix(z, z), alpha=False)
                img = tk.PhotoImage(data=pix.tobytes("ppm"))
                self._thumbs[i][4] = img
                self.tcv.delete(f"img{i}")
                self.tcv.create_image(x, y, image=img, anchor="nw", tags=f"img{i}")
                self.tcv.tag_raise("cur")
            except Exception:
                pass
        if self._thumb_queue:
            self.after(1, lambda: self._thumb_step(gen))

    def mark_thumb(self):
        if not self.tcv.winfo_exists():
            return
        self.tcv.delete("cur")
        for i in range(len(self._thumbs)):
            self.tcv.itemconfig(f"num{i}", fill=P["accent"] if i == self.page_no else P["muted"],
                                font=("Segoe UI Semibold" if i == self.page_no else "Segoe UI", 9))
        if self.page_no < len(self._thumbs):
            x, y, tw, th, _ = self._thumbs[self.page_no]
            self.tcv.create_rectangle(x - 4, y - 4, x + tw + 4, y + th + 4, outline=P["accent"], width=3, tags="cur")
            sr = self.tcv.cget("scrollregion").split()
            total = float(sr[3]) if len(sr) == 4 else 1.0
            top, bot = self.tcv.yview()
            if not (top * total <= y and y + th <= bot * total):
                self.tcv.yview_moveto(max(0.0, (y - 20) / total))

    def _thumb_at(self, y):
        for i, (x, ty, tw, th, _) in enumerate(self._thumbs):
            if ty - 8 <= y <= ty + th + 24:
                return i
        return None

    def _insert_index(self, y):
        for i, (x, ty, tw, th, _) in enumerate(self._thumbs):
            if y < ty + th / 2:
                return i
        return len(self._thumbs)

    def on_thumb_press(self, e):
        y = self.tcv.canvasy(e.y)
        i = self._thumb_at(y)
        self._tdrag = (i, y, False) if i is not None else None

    def on_thumb_drag(self, e):
        if not self._tdrag:
            return
        i, y0, moving = self._tdrag
        y = self.tcv.canvasy(e.y)
        if not moving and abs(y - y0) < 10:
            return
        self._tdrag = (i, y0, True)
        ins = self._insert_index(y)
        self.tcv.delete("drop")
        if self._thumbs:
            x, ty, tw, th, _ = self._thumbs[min(ins, len(self._thumbs) - 1)]
            ly = ty - 14 if ins < len(self._thumbs) else ty + th + 26
            self.tcv.create_line(x - 6, ly, x + tw + 6, ly, fill=P["accent"], width=3, tags="drop")
        self.tcv.config(cursor="fleur")

    def on_thumb_release(self, e):
        self.tcv.delete("drop")
        self.tcv.config(cursor="")
        if not self._tdrag:
            return
        i, y0, moving = self._tdrag
        self._tdrag = None
        if not moving:
            return self.goto(i)
        self.move_page(i, self._insert_index(self.tcv.canvasy(e.y)))

    def move_page(self, i, ins):
        """Переставить лист i в позицию ins (0..n — «перед листом ins»)."""
        if ins in (i, i + 1) or not self.doc:
            return
        self.push_undo()
        self.doc.move_page(i, ins if ins < len(self.doc) else -1)
        self.page_no = ins if ins < i else ins - 1
        self.dirty = True
        self.update_title()
        self.render()
        self.build_thumbs()
        self.set_status(f"Лист {i + 1} перемещён на место {self.page_no + 1} · Ctrl+Z — вернуть", P["ok"])

    def on_thumb_menu(self, e):
        i = self._thumb_at(self.tcv.canvasy(e.y))
        if i is None or not self.doc:
            return
        self.goto(i)
        m = tk.Menu(self, tearoff=0, bg=P["card"], fg=P["text"], activebackground=P["accent"],
                    activeforeground="white", font=("Segoe UI", 10))
        one = lambda fn: (lambda: self._on_page(i, fn))
        m.add_command(label="Повернуть влево", command=one(lambda: self.rotate_pages(-90)))
        m.add_command(label="Повернуть вправо", command=one(lambda: self.rotate_pages(90)))
        m.add_command(label="Дублировать", command=one(self.duplicate_pages))
        m.add_command(label="Вставить пустую после", command=self.insert_blank)
        m.add_command(label="Переместить в начало", command=lambda: self.move_page(i, 0))
        m.add_command(label="Переместить в конец", command=lambda: self.move_page(i, len(self.doc)))
        m.add_command(label="Сохранить лист как картинку…", command=lambda: self.export_page_png(i))
        m.add_separator()
        m.add_command(label="Удалить лист", command=one(self.delete_pages))
        m.tk_popup(e.x_root, e.y_root)

    def _on_page(self, i, fn):
        old_s, old_r = self.scope.get(), self.range_var.get()
        self.scope.set("range")
        self.range_var.set(str(i + 1))
        try:
            fn()
        finally:
            self.scope.set(old_s)
            if self.doc:
                self.range_var.set(old_r if old_s == "range" else f"1-{len(self.doc)}")

    # ------------------------------------------------------------------ мышь
    def _cxy(self, e):
        return self.cv.canvasx(e.x), self.cv.canvasy(e.y)

    def spans(self):
        if self._spans is None:
            self._spans = []
            for b in self.doc[self.page_no].get_text("dict", flags=fitz.TEXTFLAGS_TEXT)["blocks"]:
                for line in b.get("lines", []):
                    for s in line["spans"]:
                        if s["text"].strip():
                            self._spans.append((fitz.Rect(s["bbox"]), s, line["dir"]))
        return self._spans

    def span_at(self, p):
        best = None
        for r, s, d in self.spans():
            if fitz.Rect(r.x0 - 1, r.y0 - 1, r.x1 + 1, r.y1 + 1).contains(p):
                if best is None or r.get_area() < best[0].get_area():
                    best = (r, s, d)
        return best

    def on_hover(self, e):
        if not self.doc or self.tool != "edit":
            return
        hit = self.span_at(self.cv2pdf(*self._cxy(e)))
        self.cv.delete("hover")
        if hit:
            x0, y0, x1, y1 = self.pdf2cv(hit[0])
            self.cv.create_rectangle(x0 - 2, y0 - 2, x1 + 2, y1 + 2, outline="#10b981", width=2, tags="hover")

    def on_press(self, e):
        if not self.doc:
            return
        self.cv.focus_set()
        x, y = self._cxy(e)
        if self.tool in ("erase", "image"):
            color = "#ef4444" if self.tool == "erase" else "#10b981"
            self._drag = (x, y, self.cv.create_rectangle(x, y, x, y, outline=color, width=2, dash=(4, 2)))
        elif self.tool == "edit":
            hit = self.span_at(self.cv2pdf(x, y))
            if hit:
                self.edit_span(*hit)
        elif self.tool == "add":
            self.add_text_at(self.cv2pdf(x, y))

    def on_motion(self, e):
        if self._drag:
            x0, y0, item = self._drag
            self.cv.coords(item, x0, y0, *self._cxy(e))

    def on_release(self, e):
        if not self._drag:
            return
        x0, y0, item = self._drag
        self._drag = None
        self.cv.delete(item)
        x1, y1 = self._cxy(e)
        if abs(x1 - x0) < 4 or abs(y1 - y0) < 4:
            return
        r = fitz.Rect(self.cv2pdf(x0, y0), self.cv2pdf(x1, y1))
        r.normalize()
        if self.tool == "erase":
            self.areas.append(r)
            self.draw_overlays()
            self.set_status(f"Область {len(self.areas)}: x {r.x0:.0f}–{r.x1:.0f}, y {r.y0:.0f}–{r.y1:.0f} pt — "
                            "добавьте ещё или нажмите «Стереть»")
        else:
            self.place_image(r)

    def on_right(self, e):
        if not self.doc:
            return
        p = self.cv2pdf(*self._cxy(e))
        if self.tool == "erase":
            for i in range(len(self.areas) - 1, -1, -1):
                if p in self.areas[i]:
                    del self.areas[i]
                    self.draw_overlays()
                    return
        elif self.tool == "edit":
            hit = self.span_at(p)
            if hit and messagebox.askyesno(APP, f"Удалить надпись «{hit[1]['text'].strip()}»?", parent=self):
                page = self.doc[self.page_no]

                def do():
                    page.add_redact_annot(self._shrink(hit[0]), fill=False, cross_out=False)
                    page.apply_redactions(images=0, graphics=0, text=0)
                    return True
                self._undoable(do, "Надпись удалена · Ctrl+Z — вернуть", [self.page_no])

    def on_wheel(self, e):
        if not self.doc:
            return
        if e.state & 0x4:
            self.set_zoom(self.zoom * (1.15 if e.delta > 0 else 1 / 1.15))
            return
        first, last = self.cv.yview()
        if (e.delta < 0 and last >= 0.999) or (e.delta > 0 and first <= 0.001):
            n = self.page_no + (1 if e.delta < 0 else -1)
            if 0 <= n < len(self.doc):
                self.goto(n)
                if e.delta > 0:
                    self.cv.yview_moveto(1)
        else:
            self.cv.yview_scroll(-2 if e.delta > 0 else 2, "units")

    def clear_areas(self):
        self.areas.clear()
        self.hits.clear()
        self.hit_i = -1
        if self.doc:
            self.draw_overlays()

    # ------------------------------------------------------------------ правки: общее
    def target_pages(self):
        s = self.scope.get()
        if s == "cur":
            return [self.page_no]
        if s == "all":
            return list(range(len(self.doc)))
        return parse_pages(self.range_var.get(), len(self.doc))

    def _pages_or_error(self, text=None):
        try:
            if text is not None:
                return parse_pages(text, len(self.doc)) if text.strip() else list(range(len(self.doc)))
            return self.target_pages()
        except ValueError as e:
            messagebox.showerror(APP, str(e), parent=self)
            return None

    def _need_doc(self):
        if not self.doc:
            self.set_status("Сначала откройте PDF", P["warn"])
            return False
        return True

    def push_undo(self):
        self.undo.append((self.doc.tobytes(), self.page_no))
        del self.undo[:-UNDO_LIMIT]
        self.redo.clear()

    def _restore(self, snap):
        data, pn = snap
        self.doc = fitz.open("pdf", data)
        self.page_no = min(pn, len(self.doc) - 1)
        self.hits.clear()
        self.render()
        self.build_thumbs()

    def do_undo(self):
        if not self.doc or not self.undo:
            return self.set_status("Отменять нечего")
        self.redo.append((self.doc.tobytes(), self.page_no))
        self._restore(self.undo.pop())
        self.dirty = True
        self.update_title()
        self.set_status("Отменено · Ctrl+Y — вернуть")

    def do_redo(self):
        if not self.doc or not self.redo:
            return self.set_status("Повторять нечего")
        self.undo.append((self.doc.tobytes(), self.page_no))
        self._restore(self.redo.pop())
        self.dirty = True
        self.update_title()
        self.set_status("Возвращено")

    def _undoable(self, fn, ok_msg, pages=None):
        """Правка с точкой отмены; при ошибке документ откатывается. pages=None — менялась структура."""
        self.push_undo()
        try:
            res = fn()
        except Exception as e:
            self._restore(self.undo.pop())
            messagebox.showerror(APP, f"Не получилось:\n{e}", parent=self)
            return None
        self.dirty = True
        self.update_title()
        if pages is None:
            self.hits.clear()
            self.page_no = min(self.page_no, len(self.doc) - 1)
            if self.scope.get() != "range":
                self.range_var.set(f"1-{len(self.doc)}")
            self.render()
            self.build_thumbs()
        else:
            self.render()
            self.refresh_thumbs(pages)
        self.set_status(ok_msg, P["ok"])
        return True if res is None else res

    @staticmethod
    def _shrink(r):
        h = r.height
        return fitz.Rect(r.x0 + 0.2, r.y0 + h * 0.2, r.x1 - 0.2, r.y1 - h * 0.2)

    # ---------- стирание
    def apply_areas(self):
        if not self._need_doc():
            return
        if not self.areas:
            messagebox.showinfo(APP, "Сначала обведите мышкой область на странице.", parent=self)
            return
        pages = self._pages_or_error()
        if pages is None:
            return
        self.busy(True, "Стираю…")
        try:
            def prog(k, n, pn):
                self.set_status(f"Стираю… страница {pn + 1} ({k + 1} из {n})")
                self.update_idletasks()
            box = {}

            def do():
                box["n"] = erase_areas(self.doc, pages, self.areas, self.vars["mode"].get(),
                                       self.vars["keep"].get(), prog)
            if self._undoable(do, "", pages):
                self.areas.clear()
                self.draw_overlays()
                msg = f"Стёрто на страницах: {len(pages)}"
                if box.get("n"):
                    msg += f" · сбережено линий рамки: {box['n']}"
                self.set_status(msg + " · Ctrl+Z — отменить", P["ok"])
        finally:
            self.busy(False)

    # ---------- текст
    def _with_fonts(self, fn):
        if self.fonts._installed is None:
            self.busy(True, "Собираю список шрифтов (один раз)…")
            try:
                self.fonts.installed()
            finally:
                self.busy(False)
        return fn()

    def _auto(self):
        return bool(self.cfg.get("auto_fonts", True))

    def _resolve(self, page, pdf_font, bold, text):
        auto = self._auto()
        if auto and not self.fonts.find_installed(pdf_font, bold):
            self.busy(True, f"Ищу шрифт «{_family(pdf_font) or pdf_font}»…")
            try:
                return self.fonts.resolve(self.doc, page, pdf_font, bold, text, auto)
            finally:
                self.busy(False)
        return self.fonts.resolve(self.doc, page, pdf_font, bold, text, auto)

    def edit_span(self, rect, span, direction):
        page = self.doc[self.page_no]
        bold = bool(span["flags"] & 16)
        spec = self._with_fonts(lambda: self._resolve(page, span["font"], bold, span["text"]))
        color = fitz.sRGB_to_pdf(span["color"])
        extra = [spec.label] if spec and spec.buffer else []
        r = TextDialog(self, "Исправить текст", self.fonts.names(), text=span["text"],
                       font=spec.label if spec else "", size=round(span["size"], 1), color=color,
                       ok_text="Заменить", note=(spec.note if spec else ""), extra_fonts=extra).run()
        if not r:
            return
        if r["text"] == span["text"] and r["font"] == (spec.label if spec else "") \
                and abs(r["size"] - span["size"]) < 0.06 and r["color"] == color:
            return
        use = spec if (spec and r["font"] == spec.label) else (self.fonts.spec(r["font"]) or spec)
        if use and use.buffer:  # шрифт из PDF — проверим, есть ли в нём все новые буквы
            use = self.fonts.embedded(self.doc, page, span["font"], r["text"]) or self.fonts.spec(
                self.fonts.find_installed(span["font"], bold) or
                (self._auto() and self.fonts.download(span["font"], bold)) or self.fonts.fallback(span["font"], bold))

        def do():
            page.add_redact_annot(self._shrink(rect), fill=False, cross_out=False)
            page.apply_redactions(images=0, graphics=0, text=0)
            if r["text"].strip():
                insert_text(page, fitz.Point(span["origin"]), r["text"], use, r["size"], r["color"],
                            text_angle(direction))
        self._undoable(do, "Текст исправлен" + (f" · {use.note}" if use and use.note else "") +
                       " · Ctrl+Z — отменить", [self.page_no])

    def add_text_at(self, point):
        names = self._with_fonts(self.fonts.names)
        font = self.cfg.get("font") if self.cfg.get("font") in names else self.fonts.fallback("Arial")
        r = TextDialog(self, "Добавить текст", names, font=font, size=float(self.cfg.get("size") or 11),
                       color=tuple(self.cfg.get("color") or (0, 0, 0)), ok_text="Добавить").run()
        if not r or not r["text"].strip():
            return
        spec = self.fonts.spec(r["font"]) or self.fonts.spec(self.fonts.fallback(r["font"]))
        page = self.doc[self.page_no]
        if self._undoable(lambda: insert_text(page, point, r["text"], spec, r["size"], r["color"]),
                          "Текст добавлен · Ctrl+Z — отменить", [self.page_no]):
            self.cfg.update(font=spec.label, size=r["size"], color=list(r["color"]))
            self.cfg.save()

    # ---------- найти / заменить
    def find_text(self):
        if not self._need_doc():
            return
        q = self.find_var.get()
        if not q.strip():
            self.find_lbl.config(text="Введите, что искать")
            return
        pages = self._pages_or_error()
        if pages is None:
            return
        self.hits = [(pn, r) for pn in pages for r in self.doc[pn].search_for(q)]
        self.hit_i = -1
        on = sorted({pn + 1 for pn, _ in self.hits})
        if self.hits:
            short = ", ".join(map(str, on[:25])) + ("…" if len(on) > 25 else "")
            txt = f"Найдено: {len(self.hits)} · стр. {short}"
            self.next_hit(1)
        else:
            txt = "Ничего не найдено" + (" на этой странице" if self.scope.get() == "cur" else "")
            self.render()
        self.find_lbl.config(text=txt, fg=P["text"] if self.hits else P["muted"])
        if not self.hits:
            self.set_status(txt)

    def next_hit(self, d):
        if not self.hits:
            return self.find_text()
        self.hit_i = (self.hit_i + d) % len(self.hits)
        pn, r = self.hits[self.hit_i]
        self.page_no = pn
        self.render()
        x0, y0, x1, y1 = self.pdf2cv(r)
        sr = self.cv.bbox("all")
        if sr and sr[3] > self.cv.winfo_height():
            self.cv.yview_moveto(max(0, (y0 - self.cv.winfo_height() / 2) / sr[3]))
        self.set_status(f"Совпадение {self.hit_i + 1} из {len(self.hits)} (стр. {pn + 1})")

    def _hits_by_page(self):
        by = {}
        for pn, r in self.hits:
            by.setdefault(pn, []).append(r)
        return by

    def delete_hits(self):
        if not self._need_doc():
            return
        if not self.hits:
            self.find_text()
            if not self.hits:
                return
        if not messagebox.askyesno(APP, f"Удалить найденный текст ({len(self.hits)} шт.)?", parent=self):
            return
        by = self._hits_by_page()
        n = len(self.hits)

        def do():
            for pn, rs in by.items():
                page = self.doc[pn]
                for r in rs:
                    page.add_redact_annot(r, fill=False, cross_out=False)
                page.apply_redactions(images=0, graphics=0, text=0)
        if self._undoable(do, f"Удалено: {n} · Ctrl+Z — вернуть", list(by)):
            self.hits.clear()
            self.hit_i = -1
            self.find_lbl.config(text=f"Удалено: {n}")
            self.draw_overlays()

    def replace_hits(self):
        if not self._need_doc():
            return
        if not self.hits:
            self.find_text()
            if not self.hits:
                return
        new = self.repl_var.get()
        if not messagebox.askyesno(APP, f"Заменить «{self.find_var.get()}» → «{new}» ({len(self.hits)} шт.)?",
                                   parent=self):
            return
        self._with_fonts(lambda: None)
        by = self._hits_by_page()
        n = len(self.hits)
        notes = set()

        def do():
            for pn, rs in by.items():
                page = self.doc[pn]
                spans = [(fitz.Rect(s["bbox"]), s, l["dir"])
                         for b in page.get_text("dict", flags=fitz.TEXTFLAGS_TEXT)["blocks"]
                         for l in b.get("lines", []) for s in l["spans"]]
                todo = []
                for r in rs:
                    best = max(spans, key=lambda t: (t[0] & r).get_area() if t[0].intersects(r) else -1, default=None)
                    if new and best and best[0].intersects(r):
                        sp, d = best[1], best[2]
                        ang = text_angle(d)
                        org = fitz.Point(r.x0, sp["origin"][1]) if ang == 0 else fitz.Point(sp["origin"])
                        spec = self._resolve(page, sp["font"], bool(sp["flags"] & 16), new)
                        if spec and spec.note:
                            notes.add(spec.note)
                        todo.append((org, spec, sp["size"], fitz.sRGB_to_pdf(sp["color"]), ang))
                    page.add_redact_annot(r, fill=False, cross_out=False)
                page.apply_redactions(images=0, graphics=0, text=0)
                for org, spec, size, color, ang in todo:
                    insert_text(page, org, new, spec, size, color, ang)
        if self._undoable(do, f"Заменено: {n} · Ctrl+Z — отменить", list(by)):
            self.hits.clear()
            self.hit_i = -1
            self.find_lbl.config(text=f"Заменено: {n}" + ("\n" + "\n".join(sorted(notes)) if notes else ""))
            self.draw_overlays()

    # ---------- картинки
    def pick_image(self):
        p = filedialog.askopenfilename(title="Картинка", parent=self, filetypes=[
            ("Картинки", "*.png *.jpg *.jpeg *.bmp *.gif *.tif *.tiff *.webp"), ("Все файлы", "*.*")])
        if p:
            self.image_path = p
            self.img_lbl.config(text=os.path.basename(p), fg=P["text"])
            self.set_status("Теперь обведите на листе место для картинки")

    def place_image(self, rect):
        if not self.image_path:
            self.pick_image()
            if not self.image_path:
                return
        pages = self._pages_or_error()
        if pages is None:
            return
        keep = self.vars["keep_prop"].get()

        def do():
            xref = 0
            for pn in pages:
                if xref:
                    self.doc[pn].insert_image(rect, xref=xref, keep_proportion=keep)
                else:
                    xref = self.doc[pn].insert_image(rect, filename=self.image_path, keep_proportion=keep)
        self.busy(True, "Вставляю картинку…")
        try:
            self._undoable(do, f"Картинка вставлена на страниц: {len(pages)} · Ctrl+Z — отменить", pages)
        finally:
            self.busy(False)

    # ---------- страницы
    def rotate_pages(self, deg):
        if not self._need_doc():
            return
        pages = self._pages_or_error()
        if pages is None:
            return

        def do():
            for pn in pages:
                p = self.doc[pn]
                p.set_rotation((p.rotation + deg) % 360)
            self.areas.clear()
        self._undoable(do, f"Повёрнуто страниц: {len(pages)}")

    def delete_pages(self):
        if not self._need_doc():
            return
        pages = self._pages_or_error()
        if pages is None:
            return
        if len(pages) >= len(self.doc):
            messagebox.showerror(APP, "Нельзя удалить все страницы.", parent=self)
            return
        lst = ", ".join(str(p + 1) for p in pages[:30]) + ("…" if len(pages) > 30 else "")
        if not messagebox.askyesno(APP, f"Удалить страниц: {len(pages)}?\n({lst})", parent=self):
            return
        self._undoable(lambda: self.doc.delete_pages(sorted(pages)),
                       f"Удалено страниц: {len(pages)} · Ctrl+Z — вернуть")

    def duplicate_pages(self):
        if not self._need_doc():
            return
        pages = self._pages_or_error()
        if pages is None:
            return

        def do():
            for pn in sorted(pages, reverse=True):
                self.doc.fullcopy_page(pn, pn + 1)
        self._undoable(do, f"Продублировано страниц: {len(pages)}")

    def insert_blank(self):
        if not self._need_doc():
            return
        r = self.doc[self.page_no].rect
        at = self.page_no + 1
        if self._undoable(lambda: self.doc.new_page(at, width=r.width, height=r.height) and None,
                          "Добавлена пустая страница · Ctrl+Z — отменить"):
            self.goto(at)

    def extract_pages(self):
        if not self._need_doc():
            return
        pages = self._pages_or_error()
        if pages is None:
            return
        base = os.path.splitext(os.path.basename(self.path))[0]
        p = filedialog.asksaveasfilename(title="Сохранить страницы", defaultextension=".pdf", parent=self,
                                         filetypes=[("PDF", "*.pdf")], initialdir=os.path.dirname(self.path),
                                         initialfile=f"{base}_стр.pdf")
        if not p:
            return
        out = fitz.open()
        for pn in pages:
            out.insert_pdf(self.doc, from_page=pn, to_page=pn)
        out.save(p, garbage=3, deflate=True)
        self.set_status(f"Сохранено страниц: {len(pages)} → {p}", P["ok"])

    def export_page_png(self, i):
        base = os.path.splitext(os.path.basename(self.path))[0]
        p = filedialog.asksaveasfilename(title="Сохранить лист как картинку", defaultextension=".png", parent=self,
                                         filetypes=[("PNG", "*.png"), ("JPEG", "*.jpg")],
                                         initialfile=f"{base}_стр{i + 1}.png")
        if p:
            self.doc[i].get_pixmap(dpi=200, alpha=False).save(p)
            self.set_status(f"Сохранено: {p}", P["ok"])

    # ---------- документ
    def _font_choice(self, default="Arial"):
        names = self._with_fonts(self.fonts.names)
        return names, (default if default in names else self.fonts.fallback(default))

    def numbering_dialog(self):
        if not self._need_doc():
            return
        names, font = self._font_choice(self.cfg.get("font") or "Arial")
        r = FormDialog(self, "Нумерация страниц", [
            ("fmt", "Формат", "combo_edit", "{n}", ["{n}", "{n} / {total}", "Стр. {n}", "Лист {n}",
                                                    "Лист {n} из {total}", "- {n} -"]),
            ("", "{n} — номер, {total} — всего", "label", None, None),
            ("pos", "Где", "combo", "снизу справа", list(POSITIONS)),
            ("pages", "Страницы", "pages", "", None),
            ("start", "Начать с номера", "spin", 1, (0, 9999, 1)),
            ("font", "Шрифт", "font", font, None),
            ("size", "Размер", "spin", 10, (4, 72, 0.5)),
            ("margin", "Отступ от края, pt", "spin", 20, (0, 200, 1)),
            ("color", "Цвет", "color", (0, 0, 0), None),
        ], ok_text="Пронумеровать", fonts=names,
            validate=lambda v: None if "{n}" in v["fmt"] else "В формате должно быть {n}").run()
        if not r:
            return
        pages = self._pages_or_error(r["pages"])
        if pages is None:
            return
        spec = self.fonts.spec(r["font"]) or self.fonts.spec(self.fonts.fallback("Arial"))
        self._undoable(lambda: add_page_numbers(self.doc, pages, r["fmt"], spec, r["size"], r["color"],
                                                POSITIONS[r["pos"]], r["margin"], int(r["start"])),
                       f"Пронумеровано страниц: {len(pages)} · Ctrl+Z — отменить", pages)

    def watermark_dialog(self):
        if not self._need_doc():
            return
        names, font = self._font_choice("Arial Bold")
        r = FormDialog(self, "Водяной знак", [
            ("text", "Текст", "text", "ОБРАЗЕЦ", 2),
            ("pages", "Страницы", "pages", "", None),
            ("font", "Шрифт", "font", font, None),
            ("size", "Размер", "spin", 72, (8, 400, 2)),
            ("angle", "Наклон, °", "spin", 45, (-90, 90, 5)),
            ("opacity", "Прозрачность, %", "scale", 82, (0, 95)),
            ("color", "Цвет", "color", (0.85, 0.1, 0.1), None),
        ], ok_text="Добавить знак", fonts=names,
            validate=lambda v: None if v["text"].strip() else "Введите текст знака").run()
        if not r:
            return
        pages = self._pages_or_error(r["pages"])
        if pages is None:
            return
        spec = self.fonts.spec(r["font"]) or self.fonts.spec(self.fonts.fallback("Arial"))
        self.busy(True, "Ставлю водяной знак…")
        try:
            self._undoable(lambda: add_watermark(self.doc, pages, r["text"].strip(), spec, r["size"], r["color"],
                                                 max(0.03, 1 - r["opacity"] / 100), r["angle"]),
                           f"Водяной знак на страницах: {len(pages)} · Ctrl+Z — отменить", pages)
        finally:
            self.busy(False)

    def properties_dialog(self):
        if not self._need_doc():
            return
        md = self.doc.metadata or {}
        r = FormDialog(self, "Свойства документа", [
            ("title", "Название", "entry", md.get("title") or "", None),
            ("author", "Автор", "entry", md.get("author") or "", None),
            ("subject", "Тема", "entry", md.get("subject") or "", None),
            ("keywords", "Ключевые слова", "entry", md.get("keywords") or "", None),
            ("creator", "Создан в программе", "entry", md.get("creator") or "", None),
            ("producer", "PDF-библиотека", "entry", md.get("producer") or "", None),
            ("", f"Создан: {md.get('creationDate') or '—'}\nИзменён: {md.get('modDate') or '—'}", "label", None, None),
        ], ok_text="Сохранить свойства").run()
        if r:
            new = {k: v for k, v in md.items() if k in ("creationDate", "modDate", "trapped")}
            new.update(r)
            self._undoable(lambda: self.doc.set_metadata(new), "Свойства документа обновлены", [])

    def clear_metadata(self):
        if self._need_doc() and messagebox.askyesno(APP, "Удалить из документа автора, программу, даты и прочие "
                                                         "скрытые сведения?", parent=self):
            def do():
                self.doc.set_metadata({})
                try:
                    self.doc.del_xml_metadata()
                except Exception:
                    pass
            self._undoable(do, "Метаданные очищены", [])

    def insert_pdf(self):
        if not self._need_doc():
            return
        p = filedialog.askopenfilename(title="Какой PDF вставить?", parent=self, filetypes=[("PDF", "*.pdf")])
        if not p:
            return
        try:
            other = self._open_doc(p)
        except Exception as e:
            return messagebox.showerror(APP, f"Не удалось открыть:\n{e}", parent=self)
        where = messagebox.askyesnocancel(APP, f"«{os.path.basename(p)}» — {len(other)} стр.\n\n"
                                               f"Да — вставить после текущей страницы ({self.page_no + 1})\n"
                                               f"Нет — добавить в конец", parent=self)
        if where is None:
            return
        at = self.page_no + 1 if where else len(self.doc)
        if self._undoable(lambda: self.doc.insert_pdf(other, start_at=at) and None,
                          f"Вставлено страниц: {len(other)} · Ctrl+Z — отменить"):
            self.goto(at)

    def compress_dialog(self):
        if not self._need_doc():
            return
        levels = ["Без потерь — только чистка", "Среднее — картинки 150 dpi", "Сильное — картинки 96 dpi"]
        r = FormDialog(self, "Сжать PDF", [
            ("level", "Сжатие", "combo", levels[1], levels),
            ("", "Векторные чертежи и текст не страдают — пережимаются только растровые картинки. "
                 "Открытый документ не меняется, сохраняется новый файл.", "label", None, None),
        ], ok_text="Сжать…").run()
        if not r:
            return
        level = levels.index(r["level"])
        base = os.path.splitext(self.path)[0]
        p = filedialog.asksaveasfilename(title="Сохранить сжатый PDF", defaultextension=".pdf", parent=self,
                                         filetypes=[("PDF", "*.pdf")], initialdir=os.path.dirname(self.path),
                                         initialfile=os.path.basename(base) + "_сжатый.pdf")
        if not p:
            return
        self.busy(True, "Сжимаю…")
        try:
            before = len(self.doc.tobytes(garbage=1))
            data = compress(fitz.open("pdf", self.doc.tobytes()), level)
            with open(p, "wb") as f:
                f.write(data)
            self.set_status(f"Сжато: {human_size(before)} → {human_size(len(data))} "
                            f"(−{max(0, 100 - len(data) * 100 // max(1, before))}%) → {p}", P["ok"])
        except Exception as e:
            messagebox.showerror(APP, f"Не удалось сжать:\n{e}", parent=self)
        finally:
            self.busy(False)

    def password_dialog(self):
        if not self._need_doc():
            return
        r = FormDialog(self, "Сохранить с паролем", [
            ("pw", "Пароль на открытие", "password", "", None),
            ("pw2", "Ещё раз", "password", "", None),
            ("noprint", "Запретить печать", "check", False, None),
            ("nocopy", "Запретить копирование текста", "check", False, None),
            ("", "Шифрование AES-256. Пароль не восстановить — запишите его.", "label", None, None),
        ], ok_text="Сохранить…", validate=lambda v: "Пароль пустой" if not v["pw"] else
            ("Пароли не совпадают" if v["pw"] != v["pw2"] else None)).run()
        if not r:
            return
        base = os.path.splitext(self.path)[0]
        p = filedialog.asksaveasfilename(title="Сохранить защищённый PDF", defaultextension=".pdf", parent=self,
                                         filetypes=[("PDF", "*.pdf")], initialdir=os.path.dirname(self.path),
                                         initialfile=os.path.basename(base) + "_защищён.pdf")
        if not p:
            return
        perm = fitz.PDF_PERM_ACCESSIBILITY | fitz.PDF_PERM_ANNOTATE | fitz.PDF_PERM_FORM
        if not r["noprint"]:
            perm |= fitz.PDF_PERM_PRINT | fitz.PDF_PERM_PRINT_HQ
        if not r["nocopy"]:
            perm |= fitz.PDF_PERM_COPY
        self.save_to(p, encryption=fitz.PDF_ENCRYPT_AES_256, user_pw=r["pw"],
                     owner_pw=secrets.token_urlsafe(18), permissions=perm)

    def export_dialog(self):
        if not self._need_doc():
            return
        r = FormDialog(self, "Страницы → картинки", [
            ("pages", "Страницы", "pages", "", None),
            ("fmt", "Формат", "combo", "png", ["png", "jpg"]),
            ("dpi", "Качество, dpi", "combo", "150", ["96", "150", "200", "300", "600"]),
        ], ok_text="Выбрать папку…").run()
        if not r:
            return
        pages = self._pages_or_error(r["pages"])
        if pages is None:
            return
        folder = filedialog.askdirectory(title="Куда сохранить картинки", parent=self,
                                         initialdir=os.path.dirname(self.path))
        if not folder:
            return
        self.busy(True, "Сохраняю картинки…")
        try:
            out = export_images(self.doc, pages, folder, os.path.splitext(os.path.basename(self.path))[0],
                                int(r["dpi"]), r["fmt"])
            self.set_status(f"Сохранено картинок: {len(out)} → {folder}", P["ok"])
            os.startfile(folder)
        finally:
            self.busy(False)

    def print_doc(self):
        if not self._need_doc():
            return
        tmp = os.path.join(tempfile.gettempdir(), "PdfLastik_print.pdf")
        try:
            self.doc.save(tmp, garbage=1, deflate=True)
            os.startfile(tmp, "print")
            self.set_status("Отправлено на печать через программу просмотра PDF по умолчанию", P["ok"])
        except Exception as e:
            messagebox.showerror(APP, f"Не удалось напечатать:\n{e}\n\nСохраните файл и напечатайте из просмотрщика.",
                                 parent=self)

    def batch_dialog(self):
        files = filedialog.askopenfilenames(title="Какие PDF обработать?", parent=self, filetypes=[("PDF", "*.pdf")])
        if not files:
            return
        names, font = self._font_choice("Arial")
        r = FormDialog(self, f"Пакетная обработка — файлов: {len(files)}", [
            ("erase", f"Стереть выделенные области ({len(self.areas)} шт.)", "check", bool(self.areas), None),
            ("pages", "На страницах", "pages", "", None),
            ("delete", "Удалить текст (пусто — не надо)", "entry", self.find_var.get() if self.hits else "", None),
            ("number", "Пронумеровать страницы", "check", False, None),
            ("fmt", "Формат номера", "combo_edit", "{n}", ["{n}", "{n} / {total}", "Лист {n}"]),
            ("clean", "Очистить метаданные", "check", False, None),
            ("compress", "Сжать (среднее)", "check", False, None),
            ("suffix", "Добавить к имени", "entry", "_правка", None),
            ("", "Области берутся с текущего документа (инструмент «Стереть»). Оригиналы не меняются — "
                 "копии сохраняются в выбранную папку (Отмена — рядом с оригиналами).", "label", None, None),
        ], ok_text="Выбрать папку и начать…", fonts=names).run()
        if not r:
            return
        if not (r["erase"] and self.areas) and not r["delete"].strip() and not r["number"] and not r["clean"] \
                and not r["compress"]:
            return messagebox.showinfo(APP, "Не выбрано ни одного действия.", parent=self)
        folder = filedialog.askdirectory(title="Куда сохранить (Отмена — рядом с оригиналами)", parent=self,
                                         initialdir=os.path.dirname(files[0]))
        spec = self.fonts.spec(self.fonts.fallback("Arial"))
        mode, keep = self._var("mode", tk.StringVar, "all").get(), self._var("keep", tk.BooleanVar, True).get()
        ok, errors = 0, []
        self.busy(True, "Пакетная обработка…")
        try:
            for i, f in enumerate(files):
                self.set_status(f"Обрабатываю {i + 1} из {len(files)}: {os.path.basename(f)}")
                self.update_idletasks()
                try:
                    d = fitz.open(f)
                    if d.needs_pass:
                        raise ValueError("файл под паролем")
                    pages = parse_pages(r["pages"], len(d)) if r["pages"].strip() else list(range(len(d)))
                    if r["erase"] and self.areas:
                        erase_areas(d, pages, self.areas, mode, keep)
                    if r["delete"].strip():
                        for pn in pages:
                            pg = d[pn]
                            for rr in pg.search_for(r["delete"]):
                                pg.add_redact_annot(rr, fill=False, cross_out=False)
                            pg.apply_redactions(images=0, graphics=0, text=0)
                    if r["number"]:
                        add_page_numbers(d, pages, r["fmt"], spec)
                    if r["clean"]:
                        d.set_metadata({})
                    out = os.path.join(folder or os.path.dirname(f),
                                       os.path.splitext(os.path.basename(f))[0] + r["suffix"] + ".pdf")
                    if os.path.abspath(out) == os.path.abspath(f):
                        raise ValueError("копия легла бы поверх оригинала — задайте суффикс или другую папку")
                    data = compress(d, 1) if r["compress"] else d.tobytes(garbage=3, deflate=True)
                    with open(out, "wb") as fh:
                        fh.write(data)
                    ok += 1
                except Exception as e:
                    errors.append(f"{os.path.basename(f)}: {e}")
        finally:
            self.busy(False)
        msg = f"Готово: {ok} из {len(files)}"
        self.set_status(msg, P["ok"] if not errors else P["warn"])
        messagebox.showinfo(APP, msg + ("\n\nОшибки:\n" + "\n".join(errors[:15]) if errors else ""), parent=self)

    # ------------------------------------------------------------------ дата файла
    def file_date_dialog(self, path=None):
        path = path or filedialog.askopenfilename(title="Какому файлу поставить дату?", parent=self)
        if not path:
            return
        res = DateDialog(self, path).run()
        if not res:
            return
        t, inner = res
        try:
            if inner:
                reopen = bool(self.doc and self.path and os.path.exists(path) and os.path.exists(self.path)
                              and os.path.samefile(path, self.path))
                if reopen:
                    self.doc.close()
                d = fitz.open(path)
                md = d.metadata or {}
                md["modDate"] = pdf_date(t)
                d.set_metadata(md)
                d.saveIncr()
                d.close()
                if reopen:
                    self.doc = fitz.open(path)
                    self.render()
            set_file_times(path, t)
            self.set_status(f"Дата «{os.path.basename(path)}»: {t:%d.%m.%Y %H:%M}" +
                            (" (и в свойствах PDF)" if inner else ""), P["ok"])
        except Exception as e:
            messagebox.showerror(APP, f"Не получилось:\n{e}", parent=self)

    # ------------------------------------------------------------------ настройки и обновления
    def settings_dialog(self):
        themes = {"Как в Windows": "system", "Светлая": "light", "Тёмная": "dark"}
        cur = next(k for k, v in themes.items() if v == self.cfg.get("theme", "system"))
        r = FormDialog(self, "Настройки", [
            ("theme", "Тема", "combo", cur, list(themes)),
            ("auto_fonts", "Догружать недостающие шрифты из интернета", "check", self._auto(), None),
            ("update_check", "Проверять обновления при запуске", "check", bool(self.cfg.get("update_check")), None),
            ("update_source", "Источник обновлений", "entry", self.update_source, None),
            ("", "GitHub «владелец/репозиторий», ссылка на manifest.json или сетевая папка (\\\\server\\share). "
                 f"Пусто — {DEFAULT_UPDATE_SOURCE}. Выключить проверку — галочкой выше.", "label", None, None),
            ("", f"Версия {VERSION} · данные: {DATA_DIR}", "label", None, None),
        ], ok_text="Сохранить").run()
        if not r:
            return
        theme = themes[r["theme"]]
        changed_theme = theme != self.cfg.get("theme")
        self.cfg.update(theme=theme, auto_fonts=bool(r["auto_fonts"]), update_check=bool(r["update_check"]),
                        update_source=r["update_source"].strip())
        self.cfg.save()
        if "auto_fonts" in self.vars:
            self.vars["auto_fonts"].set(bool(r["auto_fonts"]))
        if changed_theme:
            apply_palette(theme)
            self.rebuild_ui()
        self.set_status("Настройки сохранены", P["ok"])
        if r["update_source"].strip():
            self.check_updates(silent=False)

    @property
    def update_source(self):
        return (self.cfg.get("update_source") or "").strip() or DEFAULT_UPDATE_SOURCE

    def check_updates(self, silent=True):
        src = self.update_source
        if not src:
            if not silent:
                messagebox.showinfo(APP, "Источник обновлений не задан — укажите его в Настройках.", parent=self)
            return

        def work():
            try:
                info = upd.check(src, VERSION)
                self.after(0, lambda: self._update_result(info, None, silent))
            except Exception as e:
                self.after(0, lambda e=e: self._update_result(None, e, silent))
        if not silent:
            self.set_status("Проверяю обновления…")
        threading.Thread(target=work, daemon=True).start()

    def _update_result(self, info, err, silent):
        if err:
            if not silent:
                messagebox.showerror(APP, f"Не удалось проверить обновления:\n{err}", parent=self)
            return
        if not info:
            if not silent:
                self.set_status(f"У вас последняя версия ({VERSION})", P["ok"])
            return
        if silent and info["version"] == self.cfg.get("skip_version"):
            return
        self.update_info = info
        self.show_update_banner(info)

    def show_update_banner(self, info):
        b = self.banner
        for w in b.winfo_children():
            w.destroy()
        row = tk.Frame(b, bg=P["accent_soft"], padx=12, pady=6)
        row.pack(fill="x")
        tk.Label(row, text=icon("update"), bg=P["accent_soft"], fg=P["accent"], font=ifont(12)).pack(side="left")
        tk.Label(row, text=f"  Доступна версия {info['version']}", bg=P["accent_soft"], fg=P["text"],
                 font=("Segoe UI Semibold", 10)).pack(side="left")
        notes = (info.get("notes") or "").strip().splitlines()
        if notes:
            tk.Label(row, text="  ·  " + notes[0][:90], bg=P["accent_soft"], fg=P["muted"],
                     font=("Segoe UI", 9)).pack(side="left")
        Btn(row, "Позже", None, self.hide_banner, kind="ghost", bg=P["accent_soft"]).pack(side="right")
        Btn(row, "Пропустить версию", None, lambda: (self.cfg.update(skip_version=info["version"]), self.cfg.save(),
                                                     self.hide_banner()), kind="ghost", bg=P["accent_soft"]).pack(side="right")
        Btn(row, "Обновить", "update", lambda: self.install_update(info), kind="primary").pack(side="right", padx=6)
        b.pack(fill="x", after=self.topbar)

    def hide_banner(self):
        self.update_info = None
        self.banner.pack_forget()

    def install_update(self, info):
        if not getattr(sys, "frozen", False):
            return messagebox.showinfo(APP, "Обновление ставится в собранную программу (exe). "
                                            "Сейчас запущены исходники.", parent=self)
        if self.dirty and not messagebox.askyesno(APP, "Есть несохранённые правки — программа перезапустится и "
                                                        "они пропадут. Продолжить?", parent=self):
            return
        self.busy(True, "Скачиваю обновление…")
        try:
            def prog(done, total):
                if total:
                    self.set_status(f"Скачиваю обновление… {done * 100 // total}%")
                self.update_idletasks()
            upd.install_and_restart(upd.download(info, prog))
        except Exception as e:
            self.busy(False)
            return messagebox.showerror(APP, f"Не удалось обновиться:\n{e}", parent=self)
        self.dirty = False
        self.clear_recovery()
        self.destroy()

    # ------------------------------------------------------------------ прочее
    def show_help(self):
        messagebox.showinfo(f"{APP} {VERSION}", (
            "Ctrl+K — палитра: любая команда по названию\n\n"
            "Инструменты (работают в любой раскладке):\n"
            "  E — стереть область      T — править текст\n"
            "  A — добавить текст       I — картинка\n"
            "  F — найти и заменить     P — страницы\n"
            "  D — документ: нумерация, знак, сжатие, пароль, пакетно\n\n"
            "Ctrl+Z / Ctrl+Y — отменить / вернуть · Ctrl+S — сохранить · Ctrl+P — печать\n"
            "Ctrl+колесо, Ctrl +/− — масштаб · Ctrl+0 — лист · Ctrl+9 — по ширине\n"
            "PageUp / PageDown — листать · средняя кнопка — двигать лист\n"
            "Миниатюры: перетаскивайте листы мышкой, правый клик — меню\n"
            "Esc — сбросить выделения\n\n"
            "Черновик автосохраняется раз в минуту — после сбоя предложим восстановить.\n"
            f"Данные и шрифты: {DATA_DIR}"), parent=self)

    def set_status(self, s, color=None):
        self.status.set(s)
        if self.status_lbl.winfo_exists():
            self.status_lbl.config(fg=color or P["muted"])

    def busy(self, on, text=None):
        self.config(cursor="watch" if on else "")
        if on:
            self.cv.config(cursor="watch")
        else:
            self._cursor()
        if text:
            self.set_status(text)
        self.update_idletasks()


def main():
    if len(sys.argv) >= 3 and sys.argv[1] == "--apply-update":  # режим установщика обновления
        try:
            upd.apply_update(sys.argv[2], sys.argv[3:])
        except Exception as e:
            try:
                ctypes.windll.user32.MessageBoxW(None, f"Не удалось установить обновление:\n{e}", APP, 0x10)
            except Exception:
                pass
        return
    upd.cleanup()
    if os.name == "nt":
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("PdfLastik.App")
        except Exception:
            pass
    App(sys.argv[1] if len(sys.argv) > 1 else None).mainloop()


if __name__ == "__main__":
    main()
