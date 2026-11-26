# -*- coding: utf-8 -*-
"""Скачивает набор популярных бесплатных шрифтов с кириллицей в папку fonts/ (вшивается в exe).

Источник — репозиторий Google Fonts (лицензии OFL / Apache) и osifont (ГОСТ-шрифт, LGPL+FE).
Запуск: python fetch_fonts.py   (по желанию GITHUB_TOKEN в окружении — меньше упрётся в лимиты API)
"""
import json
import os
import sys
import urllib.request

import pymupdf as fitz

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "fonts")

# семейство Google Fonts -> что это и зачем
FAMILIES = {
    # без засечек — документы, интерфейсы
    "Roboto": "универсальный", "Open Sans": "универсальный", "Montserrat": "заголовки",
    "PT Sans": "российский стандарт", "PT Sans Narrow": "узкий", "Noto Sans": "универсальный",
    "Fira Sans": "техдоки", "IBM Plex Sans": "техдоки", "Source Sans 3": "документы", "Inter": "интерфейсы",
    "Rubik": "мягкий", "Ubuntu": "Ubuntu", "Exo 2": "техно", "Manrope": "современный",
    "Golos Text": "Госуслуги", "Roboto Condensed": "узкий", "Oswald": "плакатный", "Raleway": "элегантный",
    "Comfortaa": "округлый", "Arimo": "замена Arial 1:1",
    # с засечками — книги, официальные бумаги
    "PT Serif": "официальный", "Noto Serif": "официальный", "Tinos": "замена Times New Roman 1:1",
    "Lora": "книжный", "Merriweather": "книжный", "Playfair Display": "заголовки", "Roboto Slab": "брусковый",
    "Source Serif 4": "документы", "IBM Plex Serif": "техдоки",
    # моноширинные
    "PT Mono": "код/таблицы", "Roboto Mono": "код", "JetBrains Mono": "код", "Cousine": "замена Courier New 1:1",
    "IBM Plex Mono": "код",
    # рукописные — подписи, пометки
    "Caveat": "рукописный", "Marck Script": "рукописный", "Bad Script": "рукописный",
}
LICENSE_DIRS = ("ofl", "apache", "ufl")


def get(url, timeout=40):
    h = {"User-Agent": "PdfLastik-fetch"}
    if os.environ.get("GITHUB_TOKEN") and "api.github.com" in url:
        h["Authorization"] = "Bearer " + os.environ["GITHUB_TOKEN"]
    with urllib.request.urlopen(urllib.request.Request(url, headers=h), timeout=timeout) as r:
        return r.read()


def listing(path, repo="google/fonts"):
    return [x for x in json.loads(get(f"https://api.github.com/repos/{repo}/contents/{path}")) if x["type"] == "file"]


def pick(files):
    """Regular + Bold (статические) или один вариативный файл; без курсива."""
    ttf = [f for f in files if f["name"].lower().endswith(".ttf") and "italic" not in f["name"].lower()]
    static = {s: [f for f in ttf if f["name"].lower().endswith(f"-{s}.ttf")] for s in ("regular", "bold")}
    if static["regular"]:
        return static["regular"][:1] + static["bold"][:1]
    var = [f for f in ttf if "[" in f["name"]]
    return var[:1] or ttf[:1]


def instantiate(path, family):
    """Вариативный шрифт → статические Regular и Bold (иначе PDF получит «Thin» по умолчанию)."""
    from fontTools.ttLib import TTFont
    from fontTools.varLib.instancer import instantiateVariableFont
    out = []
    axes = {a.axisTag: a for a in TTFont(path)["fvar"].axes}
    base = "".join(c for c in family if c.isalnum())
    for style, wght in (("Regular", 400), ("Bold", 700)):
        if "wght" in axes and not (axes["wght"].minValue <= wght <= axes["wght"].maxValue):
            continue
        if "wght" not in axes and style == "Bold":
            continue
        loc = {t: (wght if t == "wght" else a.defaultValue if t != "wdth" else 100 if a.minValue <= 100 <= a.maxValue
                   else a.defaultValue) for t, a in axes.items()}
        loc["opsz"] = axes["opsz"].defaultValue if "opsz" in axes else None
        loc = {k: v for k, v in loc.items() if v is not None}
        f = instantiateVariableFont(TTFont(path), loc)
        name = f["name"]
        for rec in list(name.names):
            if rec.nameID in (16, 17, 21, 22, 25):
                name.removeNames(nameID=rec.nameID)
        full, ps = f"{family} {style}", f"{base}-{style}"
        for nid, val in ((1, family), (2, style), (3, ps), (4, full), (6, ps)):
            name.setName(val, nid, 3, 1, 0x409)
            name.setName(val, nid, 1, 0, 0)
        f["OS/2"].usWeightClass = wght
        f["OS/2"].fsSelection = (f["OS/2"].fsSelection & ~0b1100001) | (0b100000 if style == "Bold" else 0b1000000)
        f["head"].macStyle = 1 if style == "Bold" else 0
        target = os.path.join(OUT, f"{ps}.ttf")
        f.save(target)
        out.append(target)
    return out


def save(f, licence, family=None):
    target = os.path.join(OUT, f["name"])
    if not os.path.exists(target):
        data = get(f["download_url"])
        with open(target, "wb") as fh:
            fh.write(data)
    targets = [target]
    if "[" in f["name"] and family:
        targets = instantiate(target, family)
        os.remove(target)
    res = []
    for t in targets:
        font = fitz.Font(fontfile=t)
        if not font.has_glyph(0x416):
            os.remove(t)
            continue
        res.append(f"{os.path.basename(t)}\t{font.name}\t{licence}")
    return "\n".join(res) or None


def main():
    os.makedirs(OUT, exist_ok=True)
    lines, failed = [], []
    for fam, why in FAMILIES.items():
        slug = "".join(c for c in fam.lower() if c.isalnum())
        for lic in LICENSE_DIRS:
            try:
                files = listing(f"{lic}/{slug}")
            except Exception:
                continue
            got = [save(f, lic.upper(), fam) for f in pick(files)]
            got = [line for g in got if g for line in g.split("\n")]
            if got:
                lines += [g + f"\t{why}\thttps://github.com/google/fonts/tree/main/{lic}/{slug}" for g in got]
                print("ok ", fam, len(got))
            else:
                failed.append(fam + " (нет кириллицы)")
            break
        else:
            failed.append(fam + " (не найден)")
    # ГОСТ-шрифт для чертежей
    try:
        f = next(x for x in listing("", "hikikomori82/osifont") if x["name"] == "osifont-lgpl3fe.ttf")
        f = dict(f, name="osifont.ttf")
        lines.append(save(f, "LGPL3+FE") + "\tГОСТ, замена ISOCPEUR\thttps://github.com/hikikomori82/osifont")
        print("ok  osifont")
    except Exception as e:
        failed.append(f"osifont ({e})")
    with open(os.path.join(OUT, "FONTS.txt"), "w", encoding="utf-8") as fh:
        fh.write("Файл\tИмя\tЛицензия\tДля чего\tИсточник\n" + "\n".join(lines) + "\n")
    size = sum(os.path.getsize(os.path.join(OUT, n)) for n in os.listdir(OUT)) / 1e6
    print(f"\nвсего файлов: {len(lines)}, {size:.1f} МБ; не получилось: {failed or 'нет'}")


if __name__ == "__main__":
    sys.exit(main())
