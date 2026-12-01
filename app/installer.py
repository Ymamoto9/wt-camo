"""Download a camo archive and put it into War Thunder's UserSkins folder.

WT Live archives are normal zips holding `<unit_id>.blk` + textures.  Authors pack them three
ways: bare files in the archive root, everything inside one wrapper folder, or several variant
folders (Clean / Weathered / …).  War Thunder needs UserSkins/<folder>/<unit_id>.blk, so we always
create the folder ourselves (named after the post, with its WT Live id) and strip any wrapper —
no manual folder juggling after download.
"""
from __future__ import annotations

import asyncio
import logging
import re
import shutil
import zipfile
from pathlib import Path
from typing import Any, Callable

import httpx

from .config import resolve_downloads_dir, resolve_skins_dir
from .wtlive import WTLive

log = logging.getLogger("wtlive.install")

SKIP_DIRS = {"__macosx"}
SKIP_EXT = {".url", ".lnk", ".exe", ".dll", ".scr", ".com", ".bat", ".cmd", ".msi", ".jar", ".ps1", ".vbs", ".js"}


def safe_name(s: str, maxlen: int = 90) -> str:
    s = re.sub(r"[<>:\"/\\|?*\x00-\x1f]", " ", s)
    s = re.sub(r"\s+", " ", s).strip(" .")
    return s[:maxlen].rstrip(" .") or "camo"


def _parts_ok(name: str) -> bool:
    parts = re.split(r"[\\/]+", name)
    if any(p in ("..", "") for p in parts) or name.startswith(("/", "\\")) or re.match(r"^[A-Za-z]:", name):
        return False
    if parts and parts[0].lower() in SKIP_DIRS:
        return False
    return True


async def download(wtl: WTLive, url: str, dest: Path, on_progress: Callable[[int, int], None] | None = None) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    client = await wtl.client()
    total = 0
    done = 0
    async with client.stream("GET", url, headers={"Referer": "https://live.warthunder.com/"}) as r:
        if r.status_code >= 400:
            raise RuntimeError(f"WT Live отдал HTTP {r.status_code} на скачивание")
        total = int(r.headers.get("content-length") or 0)
        with open(tmp, "wb") as f:
            async for chunk in r.aiter_bytes(1 << 20):
                f.write(chunk)
                done += len(chunk)
                if on_progress:
                    on_progress(done, total)
    if total and done != total:
        tmp.unlink(missing_ok=True)
        raise RuntimeError(f"Скачивание оборвалось ({done // 1024} КБ из {total // 1024} КБ)")
    tmp.replace(dest)
    return dest


def inspect_zip(path: Path) -> dict[str, Any]:
    """Return entries of interest and how they're laid out."""
    with zipfile.ZipFile(path) as z:
        infos = [i for i in z.infolist() if not i.is_dir() and _parts_ok(i.filename)
                 and Path(i.filename).suffix.lower() not in SKIP_EXT
                 and not Path(i.filename).name.startswith(".")]
    blk = [i for i in infos if i.filename.lower().endswith(".blk")]
    tops = sorted({i.filename.split("/")[0] for i in blk if "/" in i.filename})
    root_blk = [i for i in blk if "/" not in i.filename]
    return {"entries": len(infos), "blk": len(blk), "tops": tops, "root_blk": len(root_blk),
            "units": sorted({Path(i.filename).stem for i in blk})}


def _extract(z: zipfile.ZipFile, items: list[tuple[zipfile.ZipInfo, str]], dest: Path) -> int:
    """Write (entry, relative name) pairs under dest."""
    dest.mkdir(parents=True, exist_ok=True)
    n = 0
    root = str(dest.resolve())
    for i, rel in items:
        target = (dest / rel).resolve()
        if not str(target).startswith(root):
            continue
        if rel.endswith("/"):
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        with z.open(i) as src, open(target, "wb") as out:
            shutil.copyfileobj(src, out)
        n += 1
    return n


def plan_layout(infos: list[zipfile.ZipInfo]) -> dict[str, Any]:
    """Work out how the archive is organised.

    WT Live authors pack skins three ways: bare files in the archive root, everything inside one
    wrapper folder, or several variant folders (Clean / Weathered / …) inside a wrapper.  We always
    create one UserSkins folder per skin variant and strip the wrapper, so the result is the same
    in all three cases: UserSkins/<skin name>/...blk (+ textures).
    """
    blk = [i for i in infos if i.filename.lower().endswith(".blk")]
    if not blk:
        return {"kind": "none", "prefix": "", "variants": []}
    prefix = ""
    paths = [i.filename for i in blk]
    # strip wrapper folders while every .blk lives under the same single top folder
    while True:
        firsts = {p.split("/")[0] for p in paths}
        if len(firsts) == 1 and all("/" in p for p in paths):
            w = firsts.pop()
            prefix = f"{prefix}/{w}" if prefix else w
            paths = [p[len(w) + 1:] for p in paths]
        else:
            break
    tops = sorted({p.split("/")[0] for p in paths if "/" in p})
    root_blk = any("/" not in p for p in paths)
    if not tops or root_blk:
        # all .blk (or most of them) at the stripped root → one folder
        return {"kind": "single", "prefix": prefix, "variants": []}
    return {"kind": "variants", "prefix": prefix, "variants": tops}


def _rel(name: str, prefix: str) -> str | None:
    """Path relative to the stripped wrapper; None for entries outside it (root readme, etc.)."""
    if not prefix:
        return name
    if name.startswith(prefix + "/"):
        return name[len(prefix) + 1:]
    return None


async def install_post(post: dict[str, Any], cfg: dict[str, Any], wtl: WTLive,
                      on_progress: Callable[[int, int], None] | None = None) -> dict[str, Any]:
    skins_dir = resolve_skins_dir(cfg)
    if skins_dir is None:
        return {"ok": False, "error": "no_skins_dir",
                "message": "Папка UserSkins не найдена — укажите её в настройках"}
    url = post.get("file_link") or ""
    if not url:
        return {"ok": False, "error": "no_file", "message": "У поста нет файла для скачивания"}
    dl_dir = resolve_downloads_dir(cfg)
    fname = safe_name(post.get("file_name") or f"camo_{post['lang_group']}.zip", 80)
    dest = dl_dir / f"{post['lang_group']}_{fname}"
    if not (dest.exists() and dest.stat().st_size > 0):
        await download(wtl, url, dest, on_progress)
    return await asyncio.to_thread(install_from_file, dest, post, skins_dir)


def install_from_file(dest: Path, post: dict[str, Any], skins_dir: Path) -> dict[str, Any]:
    fname = safe_name(post.get("file_name") or f"camo_{post['lang_group']}.zip", 80)
    base = safe_name(post.get("title") or fname, 70) + f" [WT{post['lang_group']}]"
    try:
        z = zipfile.ZipFile(dest)
    except zipfile.BadZipFile:
        # not a zip (rar/7z) — War Thunder can't load it; keep the download only
        return {"ok": False, "error": "not_zip", "path": str(dest),
                "message": "Архив не ZIP — игра его не прочитает. Файл сохранён: " + str(dest)}
    with z:
        infos = [i for i in z.infolist() if not i.is_dir() and _parts_ok(i.filename)
                 and Path(i.filename).suffix.lower() not in SKIP_EXT
                 and not Path(i.filename).name.startswith(".")]
        blk = [i for i in infos if i.filename.lower().endswith(".blk")]
        if not blk:
            return {"ok": False, "error": "no_blk", "path": str(dest),
                    "message": "В архиве нет .blk — это не пользовательский камуфляж (возможно, исторический для маркета)"}
        plan = plan_layout(infos)
        prefix = plan["prefix"]
        # (entry, path relative to the stripped wrapper); entries outside the wrapper are dropped
        items: list[tuple[zipfile.ZipInfo, str]] = []
        for i in infos:
            rel = _rel(i.filename.replace("\\", "/"), prefix)
            if rel:
                items.append((i, rel))
        shared = [(i, rel) for i, rel in items if "/" not in rel]
        folders: list[Path] = []
        if plan["kind"] != "variants":
            target = skins_dir / base
            if target.exists():
                shutil.rmtree(target)
            n = _extract(z, items, target)
            folders.append(target)
            layout = "single"
        else:
            # several variants (e.g. "Clean/" and "Weathered/"): one folder each
            for top in plan["variants"]:
                target = skins_dir / f"{base} ({safe_name(top, 40)})"
                if target.exists():
                    shutil.rmtree(target)
                own = [(i, rel[len(top) + 1:]) for i, rel in items if rel.startswith(top + "/")]
                n = _extract(z, own + shared, target)
                folders.append(target)
            layout = "variants"
    units = sorted({Path(i.filename).stem for i in blk})
    return {"ok": True, "folders": [str(f) for f in folders], "vehicles": units, "blk": len(blk),
            "layout": layout, "path": str(dest), "skins_dir": str(skins_dir)}


def uninstall(post: dict[str, Any]) -> int:
    p = post.get("installed_path")
    if not p:
        return 0
    n = 0
    # installed_path may hold several folders separated by ';'
    for part in str(p).split(";"):
        pp = Path(part.strip())
        if pp.exists() and pp.is_dir() and pp.parent.name == "UserSkins":
            shutil.rmtree(pp, ignore_errors=True)
            n += 1
    return n
