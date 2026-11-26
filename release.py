# -*- coding: utf-8 -*-
"""Сборка и выпуск PDF-ластика.

  python release.py                 — собрать dist\\PDF-Lastik.exe и release\\manifest.json
  python release.py --copy DIR      — + положить exe и manifest.json в папку обновлений (сетевую шару)
  python release.py --github REPO   — + опубликовать релиз vX.Y.Z на GitHub (нужен gh, вход в аккаунт)

Версия берётся из VERSION в pdf_lastik.pyw — поднимите её перед выпуском.
"""
import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
EXE = os.path.join(HERE, "dist", "PDF-Lastik.exe")


def version():
    src = open(os.path.join(HERE, "pdf_lastik.pyw"), encoding="utf-8").read()
    return re.search(r'^VERSION = "([^"]+)"', src, re.M).group(1)


def build():
    if not os.path.isdir(os.path.join(HERE, "fonts")):
        subprocess.check_call([sys.executable, "fetch_fonts.py"], cwd=HERE)
    subprocess.check_call([
        sys.executable, "-m", "PyInstaller", "--noconfirm", "--onefile", "--windowed", "--name", "PDF-Lastik",
        "--icon", "icon.ico", "--add-data", "icon.png;.", "--add-data", "fonts;fonts",
        "--collect-all", "tkinterdnd2", "--exclude-module", "numpy", "--exclude-module", "PIL",
        "--exclude-module", "matplotlib", "--exclude-module", "fontTools", "pdf_lastik.pyw"], cwd=HERE)


def manifest(notes):
    sha = hashlib.sha256(open(EXE, "rb").read()).hexdigest()
    man = {"version": version(), "url": "PDF-Lastik.exe", "sha256": sha, "notes": notes,
           "size": os.path.getsize(EXE)}
    os.makedirs(os.path.join(HERE, "release"), exist_ok=True)
    with open(os.path.join(HERE, "release", "manifest.json"), "w", encoding="utf-8") as f:
        json.dump(man, f, ensure_ascii=False, indent=1)
    shutil.copy2(EXE, os.path.join(HERE, "release", "PDF-Lastik.exe"))
    return man


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--notes", default="", help="что нового (первая строка видна в плашке обновления)")
    ap.add_argument("--copy", metavar="DIR", help="папка обновлений, куда положить exe + manifest.json")
    ap.add_argument("--github", metavar="OWNER/REPO", help="опубликовать релиз на GitHub")
    ap.add_argument("--no-build", action="store_true")
    a = ap.parse_args()
    if not a.no_build:
        build()
    man = manifest(a.notes)
    print(f"Версия {man['version']}, sha256 {man['sha256'][:16]}…, {man['size'] / 1e6:.1f} МБ")
    if a.copy:
        os.makedirs(a.copy, exist_ok=True)
        shutil.copy2(EXE, os.path.join(a.copy, "PDF-Lastik.exe.new"))
        os.replace(os.path.join(a.copy, "PDF-Lastik.exe.new"), os.path.join(a.copy, "PDF-Lastik.exe"))
        shutil.copy2(os.path.join(HERE, "release", "manifest.json"), os.path.join(a.copy, "manifest.json"))
        print("Скопировано в", a.copy)
    if a.github:
        subprocess.check_call(["gh", "release", "create", "v" + man["version"], EXE, "--repo", a.github,
                               "--title", f"PDF-ластик {man['version']}", "--notes", a.notes or "Обновление"])
        print("Опубликовано на GitHub:", a.github)


if __name__ == "__main__":
    main()
