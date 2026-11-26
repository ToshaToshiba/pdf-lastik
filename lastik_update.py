# -*- coding: utf-8 -*-
"""Автообновление PDF-ластика.

Источник обновлений (настройка «update_source»):
  • "owner/repo"                       — последний релиз GitHub (asset PDF-Lastik.exe);
  • "https://…/manifest.json"          — свой сервер;
  • "\\\\server\\share\\pdf-lastik" или "D:\\…" — сетевая/локальная папка с manifest.json.

manifest.json: {"version": "2.1.0", "url": "PDF-Lastik.exe", "sha256": "…", "notes": "что нового"}
(url может быть относительным — тогда берётся рядом с manifest.json).
"""
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import urllib.parse
import urllib.request

EXE_NAME = "PDF-Lastik.exe"


def vtuple(v):
    return tuple(int(x) for x in re.findall(r"\d+", str(v))[:4]) or (0,)


def _read(src, timeout=20):
    if re.match(r"https?://", src):
        req = urllib.request.Request(src, headers={"User-Agent": "PdfLastik-updater",
                                                   "Accept": "application/vnd.github+json"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.read()
    with open(src, "rb") as f:
        return f.read()


def _join(base, rel):
    if re.match(r"https?://", rel) or os.path.isabs(rel) or rel.startswith("\\\\"):
        return rel
    if re.match(r"https?://", base):
        return urllib.parse.urljoin(base, rel)
    return os.path.join(os.path.dirname(base), rel)


def check(source, current):
    """Новая версия или None. Исключения пробрасываются (покажем пользователю при ручной проверке)."""
    source = (source or "").strip()
    if not source:
        return None
    if re.fullmatch(r"[\w.-]+/[\w.-]+", source):  # GitHub owner/repo
        rel = json.loads(_read(f"https://api.github.com/repos/{source}/releases/latest"))
        asset = next((a for a in rel.get("assets", []) if a["name"].lower() == EXE_NAME.lower()), None)
        if not asset:
            return None
        sha = (asset.get("digest") or "").replace("sha256:", "")
        if not sha:
            sa = next((a for a in rel["assets"] if a["name"].lower() == EXE_NAME.lower() + ".sha256"), None)
            sha = _read(sa["browser_download_url"]).decode().split()[0] if sa else ""
        info = {"version": rel.get("tag_name", "").lstrip("v"), "url": asset["browser_download_url"],
                "sha256": sha, "notes": rel.get("body") or "", "size": asset.get("size")}
    else:
        man = source
        if not re.search(r"\.json$", source, re.I):
            man = source.rstrip("/\\") + ("/manifest.json" if re.match(r"https?://", source) else os.sep + "manifest.json")
        info = json.loads(_read(man))
        info["url"] = _join(man, info["url"])
    if vtuple(info.get("version")) > vtuple(current):
        return info
    return None


def download(info, progress=None):
    """Качает новый exe во временную папку и сверяет sha256. Возвращает путь."""
    tmp = os.path.join(tempfile.gettempdir(), "PdfLastik_update")
    os.makedirs(tmp, exist_ok=True)
    target = os.path.join(tmp, EXE_NAME)
    h = hashlib.sha256()
    url = info["url"]
    if re.match(r"https?://", url):
        req = urllib.request.Request(url, headers={"User-Agent": "PdfLastik-updater"})
        src = urllib.request.urlopen(req, timeout=60)
        total = int(src.headers.get("Content-Length") or info.get("size") or 0)
    else:
        src = open(url, "rb")
        total = os.path.getsize(url)
    done = 0
    with src, open(target + ".part", "wb") as f:
        while True:
            chunk = src.read(1 << 16)
            if not chunk:
                break
            f.write(chunk)
            h.update(chunk)
            done += len(chunk)
            if progress:
                progress(done, total)
    if info.get("sha256") and h.hexdigest().lower() != info["sha256"].lower():
        os.remove(target + ".part")
        raise ValueError("Контрольная сумма не совпала — файл обновления повреждён, установка отменена")
    os.replace(target + ".part", target)
    return target


DETACHED, NO_WINDOW, NEW_GROUP, BREAKAWAY = 0x00000008, 0x08000000, 0x00000200, 0x01000000


def _spawn(args):
    for flags in (DETACHED | NEW_GROUP | BREAKAWAY, DETACHED | NEW_GROUP):
        try:  # отвязываемся от задания (job) родителя, чтобы процесс пережил закрытие программы
            return subprocess.Popen(args, creationflags=flags, close_fds=True, stdin=subprocess.DEVNULL,
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError:
            continue
    raise RuntimeError("Не удалось запустить установщик обновления")


def install_and_restart(new_exe):
    """Запускает скачанную версию в режиме установки: она дождётся выхода текущей,
    встанет на её место и запустит программу заново. Текущей программе остаётся закрыться."""
    if not getattr(sys, "frozen", False):
        raise RuntimeError("Обновление ставится только в собранную программу (exe)")
    # onefile-exe = загрузчик (родитель) + дочерний процесс — ждём оба
    _spawn([new_exe, "--apply-update", sys.executable, str(os.getpid()), str(os.getppid())])


def _wait_pid(pid, timeout_ms=120_000):
    import ctypes
    k32 = ctypes.windll.kernel32
    k32.OpenProcess.restype = ctypes.c_void_p
    h = k32.OpenProcess(0x00100000, False, int(pid))  # SYNCHRONIZE
    if h:
        k32.WaitForSingleObject(ctypes.c_void_p(h), timeout_ms)
        k32.CloseHandle(ctypes.c_void_p(h))


def apply_update(target, pids, src=None, restart=True):
    """Выполняется НОВОЙ версией: ждёт выхода старой, копирует себя поверх неё и запускает."""
    import shutil
    import time
    src = src or sys.executable
    for p in pids:
        _wait_pid(p)
    err = None
    for _ in range(60):  # файл может быть ещё занят антивирусом/загрузчиком
        try:
            shutil.copy2(src, target + ".new")
            os.replace(target + ".new", target)
            err = None
            break
        except OSError as e:
            err = e
            time.sleep(0.5)
    if restart:
        _spawn([target])
    if err:
        raise err


def cleanup():
    """Удаляет скачанный установщик после успешного обновления (вызывается при старте)."""
    try:
        d = os.path.join(tempfile.gettempdir(), "PdfLastik_update")
        if os.path.isdir(d) and os.path.normcase(os.path.dirname(sys.executable)) != os.path.normcase(d):
            for n in os.listdir(d):
                try:
                    os.remove(os.path.join(d, n))
                except OSError:
                    pass
    except Exception:
        pass
