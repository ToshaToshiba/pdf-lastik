# -*- coding: utf-8 -*-
"""Ядро PDF-ластика: операции над PDF без интерфейса (можно вызывать из скриптов и тестов)."""
import ctypes
import datetime as dt
import hashlib
import json
import math
import os
import re
import sys
import urllib.request

import pymupdf as fitz

DATA_DIR = os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~"), "PdfLastik")
USER_FONTS = os.path.join(DATA_DIR, "fonts")
SYS_FONT_DIRS = [
    os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts"),
    os.path.join(os.environ.get("LOCALAPPDATA", ""), "Microsoft", "Windows", "Fonts"),
]


def resource(name):
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, name)


BUNDLED_FONTS = resource("fonts")


# ====================================================================== мелочи
def parse_pages(text, count):
    """'3-33, 40, 45-' -> индексы страниц с нуля."""
    pages = []
    for part in re.split(r"[,\s;]+", (text or "").strip()):
        if not part:
            continue
        m = re.fullmatch(r"(\d*)\s*-\s*(\d*)", part)
        if m:
            a, b = int(m.group(1) or 1), int(m.group(2) or count)
        elif part.isdigit():
            a = b = int(part)
        else:
            raise ValueError(f"Не понял «{part}». Пример: 3-33, 40")
        if a > b:
            a, b = b, a
        for n in range(a, b + 1):
            if 1 <= n <= count and n - 1 not in pages:
                pages.append(n - 1)
    if not pages:
        raise ValueError("Не указано ни одной страницы")
    return pages


def set_file_times(path, when):
    """Дата создания, изменения и доступа файла."""
    ts = when.timestamp()
    os.utime(path, (ts, ts))
    if os.name != "nt":
        return
    ft = int((ts + 11644473600) * 10_000_000)
    k32 = ctypes.windll.kernel32

    class FILETIME(ctypes.Structure):
        _fields_ = [("lo", ctypes.c_uint32), ("hi", ctypes.c_uint32)]

    f = FILETIME(ft & 0xFFFFFFFF, ft >> 32)
    k32.CreateFileW.restype = ctypes.c_void_p
    k32.CreateFileW.argtypes = [ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p,
                                ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p]
    h = k32.CreateFileW(str(path), 0x100, 7, None, 3, 0x02000000, None)
    if h in (None, ctypes.c_void_p(-1).value):
        raise OSError("Не удалось открыть файл для смены даты")
    try:
        if not k32.SetFileTime(ctypes.c_void_p(h), ctypes.byref(f), ctypes.byref(f), ctypes.byref(f)):
            raise OSError("SetFileTime не сработал")
    finally:
        k32.CloseHandle(ctypes.c_void_p(h))


def pdf_date(when):
    off = when.astimezone().utcoffset() or dt.timedelta(0)
    m = int(off.total_seconds() // 60)
    return when.strftime("D:%Y%m%d%H%M%S") + f"{'+' if m >= 0 else '-'}{abs(m) // 60:02d}'{abs(m) % 60:02d}'"


def hex2rgb(h):
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) / 255 for i in (0, 2, 4))


def rgb2hex(c):
    return "#%02x%02x%02x" % tuple(int(round(v * 255)) for v in c[:3])


def text_angle(direction):
    return round(math.degrees(math.atan2(-direction[1], direction[0])) / 90) * 90 % 360


def human_size(n):
    for unit in ("Б", "КБ", "МБ", "ГБ"):
        if n < 1024 or unit == "ГБ":
            return f"{n:.0f} {unit}" if unit == "Б" else f"{n:.1f} {unit}"
        n /= 1024


# ====================================================================== стирание
def item_rect(it):
    op = it[0]
    if op == "re":
        return fitz.Rect(it[1])
    if op == "qu":
        return fitz.Quad(it[1]).rect
    pts = [fitz.Point(p) for p in it[1:] if isinstance(p, (fitz.Point, tuple, list))]
    r = fitz.Rect(pts[0], pts[0])
    for p in pts[1:]:
        r |= p
    return r


def outside_items(dr, areas, tol=0.5):
    """Куски пути, которые НЕ лежат целиком внутри какой-либо области."""
    big = [fitz.Rect(a.x0 - tol, a.y0 - tol, a.x1 + tol, a.y1 + tol) for a in areas]
    return [it for it in dr["items"] if not any(b.contains(item_rect(it)) for b in big)]


def frame_lines(page, drawings, tol=1.0):
    """Рамка листа = самые крайние длинные горизонтальные/вертикальные линии."""
    W, H = page.rect.width, page.rect.height
    hs, vs = [], []
    for dr in drawings:
        if "s" not in dr["type"]:
            continue
        for it in dr["items"]:
            if it[0] != "l":
                continue
            p, q = it[1], it[2]
            if abs(p.y - q.y) < 0.2 and abs(p.x - q.x) >= 0.6 * W:
                hs.append(p.y)
            elif abs(p.x - q.x) < 0.2 and abs(p.y - q.y) >= 0.6 * H:
                vs.append(p.x)
    keep = ([("h", min(hs)), ("h", max(hs))] if hs else []) + ([("v", min(vs)), ("v", max(vs))] if vs else [])

    def is_frame(it):
        if it[0] != "l":
            return False
        p, q = it[1], it[2]
        for kind, c in keep:
            if kind == "h" and abs(p.y - q.y) < 0.2 and abs(p.y - c) <= tol and abs(p.x - q.x) >= 0.6 * W:
                return True
            if kind == "v" and abs(p.x - q.x) < 0.2 and abs(p.x - c) <= tol and abs(p.y - q.y) >= 0.6 * H:
                return True
        return False

    return is_frame


def redraw_path(page, dr, items):
    if not items:
        return
    sh = page.new_shape()
    for it in items:
        op = it[0]
        if op == "l":
            sh.draw_line(it[1], it[2])
        elif op == "re":
            sh.draw_rect(it[1])
        elif op == "qu":
            sh.draw_quad(it[1])
        elif op == "c":
            sh.draw_bezier(it[1], it[2], it[3], it[4])
    cap = dr.get("lineCap") or 0
    if isinstance(cap, (list, tuple)):
        cap = max(cap) if cap else 0
    sh.finish(color=dr.get("color") or (0, 0, 0), fill=None, width=dr.get("width") or 0,
              dashes=dr.get("dashes") or None, lineCap=int(cap), lineJoin=int(dr.get("lineJoin") or 0),
              closePath=bool(dr.get("closePath")),
              stroke_opacity=dr.get("stroke_opacity") if dr.get("stroke_opacity") is not None else 1)
    sh.commit()


def erase_areas(doc, pages, areas, mode="all", keep_lines=True, progress=None):
    """Стирает области на страницах. mode: all | text | white. Возвращает число сбережённых линий."""
    restored = 0
    for k, pn in enumerate(pages):
        page = doc[pn]
        loc = [a & page.rect for a in areas if a.intersects(page.rect)]
        if not loc:
            continue
        if progress:
            progress(k, len(pages), pn)
        keepers = []
        if keep_lines and mode == "all":
            drawings = page.get_drawings()
            is_frame = frame_lines(page, drawings)
            for dr in drawings:
                if "s" not in dr["type"]:
                    continue
                r = dr["rect"]
                if any(fitz.Rect(r.x0 - .05, r.y0 - .05, r.x1 + .05, r.y1 + .05).intersects(a) for a in loc):
                    out = outside_items(dr, loc)
                    items = [it for it in dr["items"] if it in out or is_frame(it)]
                    if items:
                        keepers.append((dr, items))
        for a in loc:
            page.add_redact_annot(a, fill=(1, 1, 1) if mode == "white" else False, cross_out=False)
        if mode == "all":
            page.apply_redactions(images=fitz.PDF_REDACT_IMAGE_PIXELS,
                                  graphics=fitz.PDF_REDACT_LINE_ART_REMOVE_IF_TOUCHED,
                                  text=fitz.PDF_REDACT_TEXT_REMOVE)
        else:
            page.apply_redactions(images=fitz.PDF_REDACT_IMAGE_NONE, graphics=fitz.PDF_REDACT_LINE_ART_NONE,
                                  text=fitz.PDF_REDACT_TEXT_REMOVE)
        for dr, items in keepers:
            try:
                redraw_path(page, dr, items)
                restored += len(items)
            except Exception:
                pass
    return restored


# ====================================================================== шрифты
def _norm(s):
    s = re.sub(r"^[A-Z]{6}\+", "", s or "")
    return re.sub(r"[\s\-_,]|(ps)?mt$", "", s.lower())


def _family(pdf_font):
    """'ABCDEF+TimesNewRomanPS-BoldMT' -> 'TimesNewRoman'."""
    n = re.sub(r"^[A-Z]{6}\+", "", pdf_font or "")
    n = re.split(r"[-,]", n)[0]
    n = re.sub(r"(PSMT|PS|MT)$", "", n)
    n = re.sub(r"(Bold|Italic|Oblique|Regular|Light|Medium)+$", "", n, flags=re.I)
    return n


def clean_font_name(name):
    return re.sub(r"\s+(Regular|Medium|Book|Normal)$", "", name or "").strip()


class FontSpec:
    """Шрифт для вставки: путь к файлу или байты (шрифт, вытащенный из PDF)."""

    def __init__(self, label, path=None, buffer=None, note=""):
        self.label, self.path, self.buffer, self.note = label, path, buffer, note

    @property
    def alias(self):
        key = (self.path or "") + str(len(self.buffer or b"")) + self.label
        return "LK" + hashlib.md5(key.encode("utf-8")).hexdigest()[:10]

    def font(self):
        return fitz.Font(fontbuffer=self.buffer) if self.buffer else fitz.Font(fontfile=self.path)


class FontManager:
    GOST = re.compile(r"iso\s*cp|isocp|isoct|isocpeur|isocteur|gost|гост|osifont|simplex|romans", re.I)
    ALIASES = {"helvetica": "Arial", "helv": "Arial", "arialunicodems": "Arial", "times": "Times New Roman",
               "timesroman": "Times New Roman", "tiro": "Times New Roman", "courier": "Courier New",
               "cour": "Courier New", "symbol": "Segoe UI Symbol", "zapfdingbats": "Segoe UI Symbol"}

    def __init__(self):
        self._installed = None
        self._origin = {}
        self._failed = set()

    def installed(self):
        """{имя: путь}: встроенные в программу → скачанные → системные. Только с кириллицей."""
        if self._installed is None:
            res, origin = {}, {}
            for d, tag in [(BUNDLED_FONTS, "в комплекте"), (USER_FONTS, "скачан"),
                           *[(d, "Windows") for d in SYS_FONT_DIRS]]:
                if not os.path.isdir(d):
                    continue
                for fn in sorted(os.listdir(d)):
                    if not fn.lower().endswith((".ttf", ".otf")):
                        continue
                    p = os.path.join(d, fn)
                    try:
                        f = fitz.Font(fontfile=p)
                        name = clean_font_name(f.name)
                        if name and name not in res and f.has_glyph(0x416):
                            res[name], origin[name] = p, tag
                    except Exception:
                        pass
            self._installed = dict(sorted(res.items(), key=lambda kv: kv[0].lower()))
            self._origin = origin
        return self._installed

    def origin(self, name):
        self.installed()
        return self._origin.get(name, "")

    def names(self):
        return list(self.installed())

    def spec(self, name):
        p = self.installed().get(name)
        return FontSpec(name, path=p) if p else None

    def find_installed(self, pdf_font, bold=False):
        fonts = self.installed()
        bold = bold or bool(re.search(r"bold", pdf_font or "", re.I))
        fam = _family(pdf_font)
        want = ([_norm(fam + " Bold")] if bold else []) + [_norm(fam)]
        by = {_norm(k): k for k in fonts}
        for w in want:
            if w in by:
                return by[w]
        alias = self.ALIASES.get(_norm(fam))
        if alias:
            for a in ([alias + " Bold"] if bold else []) + [alias]:
                if a in fonts:
                    return a
        for w in want:
            cands = [k for k in by if len(w) >= 4 and (k.startswith(w) or w.startswith(k))]
            if cands:
                return by[min(cands, key=lambda k: (abs(len(k) - len(w)), k))]
        if self.GOST.search(pdf_font or "") and "osifont" in by:
            return by["osifont"]
        return None

    def fallback(self, pdf_font, bold=False):
        n = (pdf_font or "").lower()
        fonts = self.installed()
        if any(k in n for k in ("times", "serif", "roman", "georgia", "garamond", "cambria")) and "sans" not in n:
            order = ["Times New Roman", "Tinos", "PT Serif"]
        elif any(k in n for k in ("courier", "mono", "consol")):
            order = ["Courier New", "Cousine", "PT Mono"]
        else:
            order = ["Arial", "Arimo", "Segoe UI", "PT Sans"]
        if bold:
            order = [o + " Bold" for o in order] + order
        for o in order:
            if o in fonts:
                return o
        return next(iter(fonts), None)

    @staticmethod
    def embedded(doc, page, pdf_font, text):
        """Шрифт, встроенный в сам PDF целиком (подмножества без таблицы символов не годятся)."""
        want = _norm(pdf_font)
        chars = {ord(c) for c in text if not c.isspace()}
        for f in page.get_fonts(full=True):
            if _norm(f[3]) != want:
                continue
            try:
                name, ext, ftype, buf = doc.extract_font(f[0])
                if not buf or ext in ("n/a", "pfa", "pfb"):
                    continue
                font = fitz.Font(fontbuffer=buf)
                if all(font.has_glyph(c) for c in chars):
                    return FontSpec(f"(из документа) {_family(f[3]) or f[3]}", buffer=buf, note="взят из самого PDF")
            except Exception:
                continue
        return None

    @staticmethod
    def _get(url, timeout=20):
        req = urllib.request.Request(url, headers={"User-Agent": "PdfLastik", "Accept": "application/vnd.github+json"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.read()

    def _github_dir(self, repo, path=""):
        data = json.loads(self._get(f"https://api.github.com/repos/{repo}/contents/{path}"))
        return [(x["name"], x["download_url"]) for x in data if x.get("type") == "file"]

    def download(self, pdf_font, bold=False):
        """Скачивает шрифт в %APPDATA%\\PdfLastik\\fonts. Возвращает имя или None."""
        fam = _family(pdf_font)
        key = (_norm(fam), bold)
        if not fam or key in self._failed:
            return None
        os.makedirs(USER_FONTS, exist_ok=True)
        try:
            if self.GOST.search(pdf_font or ""):
                files = dict(self._github_dir("hikikomori82/osifont"))
                url = files.get("osifont-lgpl3fe.ttf") or files.get("osifont.ttf")
                target = os.path.join(USER_FONTS, "osifont.ttf")
            else:
                slug = re.sub(r"[^a-z0-9]", "", fam.lower())
                files = []
                for lic in ("ofl", "apache", "ufl"):
                    try:
                        files = self._github_dir("google/fonts", f"{lic}/{slug}")
                        break
                    except Exception:
                        continue
                ttf = [(n, u) for n, u in files if n.lower().endswith(".ttf") and "italic" not in n.lower()]
                if not ttf:
                    raise LookupError("нет в Google Fonts")
                style = "bold" if bold else "regular"
                pick = ([x for x in ttf if x[0].lower().endswith(f"-{style}.ttf")]
                        or [x for x in ttf if "[" in x[0]] or ttf)[0]
                url, target = pick[1], os.path.join(USER_FONTS, pick[0])
            if not os.path.exists(target):
                data = self._get(url, timeout=40)
                with open(target + ".part", "wb") as f:
                    f.write(data)
                os.replace(target + ".part", target)
            font = fitz.Font(fontfile=target)
            if not font.has_glyph(0x416):
                os.remove(target)
                raise LookupError("в шрифте нет кириллицы")
            self._installed = None
            name = clean_font_name(font.name)
            return name if name in self.installed() else None
        except Exception:
            self._failed.add(key)
            return None

    def resolve(self, doc, page, pdf_font, bold, text, auto=True):
        """Лучший шрифт: установленный/в комплекте → из PDF → скачанный → похожий."""
        name = self.find_installed(pdf_font, bold)
        if name:
            return self.spec(name)
        emb = self.embedded(doc, page, pdf_font, text)
        if emb:
            return emb
        fam = _family(pdf_font) or pdf_font
        if auto:
            name = self.download(pdf_font, bold)
            if name:
                s = self.spec(name)
                s.note = f"«{fam}» не был установлен — скачан {name}"
                return s
        name = self.fallback(pdf_font, bold)
        s = self.spec(name) if name else None
        if s:
            s.note = f"шрифта «{fam}» нет — заменён на {name}"
        return s


def insert_text(page, point, text, spec, size, color, rotate=0, opacity=1.0, morph=None):
    if spec is None:
        raise RuntimeError("Не найден ни один шрифт с кириллицей")
    if spec.buffer:
        page.insert_font(fontname=spec.alias, fontbuffer=spec.buffer)
    else:
        page.insert_font(fontname=spec.alias, fontfile=spec.path)
    page.insert_text(point, text, fontsize=size, fontname=spec.alias, color=color, rotate=rotate,
                     fill_opacity=opacity, stroke_opacity=opacity, morph=morph)


# ====================================================================== операции над документом
def add_watermark(doc, pages, text, spec, size=60, color=(0.8, 0.1, 0.1), opacity=0.18, angle=45):
    """Диагональный полупрозрачный текст по центру страницы."""
    font = spec.font()
    lines = text.split("\n")
    for pn in pages:
        page = doc[pn]
        r = page.rect
        c = fitz.Point(r.width / 2, r.height / 2)
        lh = size * 1.25
        y0 = c.y - lh * (len(lines) - 1) / 2 + size * 0.35
        for i, line in enumerate(lines):
            w = font.text_length(line, fontsize=size)
            insert_text(page, fitz.Point(c.x - w / 2, y0 + i * lh), line, spec, size, color,
                        opacity=opacity, morph=(c, fitz.Matrix(-angle)))


POSITIONS = {"снизу справа": ("br"), "снизу по центру": ("bc"), "снизу слева": ("bl"),
             "сверху справа": ("tr"), "сверху по центру": ("tc"), "сверху слева": ("tl")}


def add_page_numbers(doc, pages, fmt, spec, size=10, color=(0, 0, 0), position="br", margin=20, start=1):
    """fmt: '{n}', '{n} / {total}', 'Лист {n}' … {total} — число нумеруемых страниц (+start-1)."""
    font = spec.font()
    total = len(pages) + start - 1
    for k, pn in enumerate(pages):
        page = doc[pn]
        r = page.rect  # с учётом поворота
        text = fmt.format(n=k + start, total=total)
        w = font.text_length(text, fontsize=size)
        x = {"l": margin, "c": (r.width - w) / 2, "r": r.width - margin - w}[position[1]]
        y = margin + size if position[0] == "t" else r.height - margin
        p = fitz.Point(x, y) * page.derotation_matrix
        insert_text(page, p, text, spec, size, color, rotate=page.rotation)


def compress(doc, level):
    """level: 0 — без потерь, 1 — 150 dpi, 2 — 96 dpi (картинки пережимаются в JPEG)."""
    if level >= 1:
        dpi = 150 if level == 1 else 96
        q = 80 if level == 1 else 65
        try:
            doc.rewrite_images(dpi_threshold=dpi + 30, dpi_target=dpi, quality=q, lossy=True, lossless=True)
        except TypeError:
            doc.rewrite_images(dpi_threshold=dpi + 30, dpi_target=dpi, quality=q)
    try:
        doc.subset_fonts()
    except Exception:
        pass
    return doc.tobytes(garbage=4, deflate=True, deflate_images=True, deflate_fonts=True, clean=True, use_objstms=1)


def export_images(doc, pages, folder, base, dpi=150, fmt="png"):
    out = []
    for pn in pages:
        pix = doc[pn].get_pixmap(dpi=dpi, alpha=False)
        p = os.path.join(folder, f"{base}_стр{pn + 1:03d}.{fmt}")
        if fmt == "jpg":
            pix.save(p, jpg_quality=90)
        else:
            pix.save(p)
        out.append(p)
    return out
