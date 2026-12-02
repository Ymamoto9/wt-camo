"""FastAPI application: local UI + JSON API over the crawler/DB."""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import time
import webbrowser
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from . import backup as backup_mod
from .backup import RestoreJob

from . import installer
from .classify import parse_post
from .config import (CATALOG_PATH, DATA_DIR, DB_PATH, ROOT, STATIC_DIR, find_steam_wt_skins_dir,
                     load_config, resolve_downloads_dir, resolve_skins_dir, save_config, DEFAULTS)
from .crawler import Crawler
from .db import DB
from .wtlive import WTLive, WTLiveError

log = logging.getLogger("wtlive")
state: dict[str, Any] = {}


@asynccontextmanager
async def lifespan(app: FastAPI):
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    cfg = load_config()
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    db = DB(DB_PATH)
    wtl = WTLive(cfg["request_interval"])
    if CATALOG_PATH.exists():
        try:
            vehicles = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))
            r = db.sync_catalog(vehicles)
            db.meta_set("catalog_updated", str(int(time.time())))
            log.info("catalog: %s vehicles", r["vehicles"])
        except Exception as e:  # noqa: BLE001
            log.exception("catalog load failed: %s", e)
    crawler = Crawler(db, wtl, cfg)
    crawler.start()
    state.update(cfg=cfg, db=db, wtl=wtl, crawler=crawler)
    if cfg.get("open_browser"):
        url = f"http://{cfg['host']}:{cfg['port']}/"
        loop = asyncio.get_running_loop()
        # webbrowser.open() is ShellExecute on Windows: it can block for a long time while the
        # browser is cold-starting. Run it off the event loop so the server keeps serving.
        loop.call_later(1.2, lambda: loop.run_in_executor(None, webbrowser.open, url))
    yield
    await crawler.shutdown()
    await wtl.close()
    db.close()


app = FastAPI(title="WT Camo — local camo browser", lifespan=lifespan, docs_url=None, redoc_url=None)


def db() -> DB:
    return state["db"]


def cfg() -> dict:
    return state["cfg"]


def crawler() -> Crawler:
    return state["crawler"]


def wtl() -> WTLive:
    return state["wtl"]


run_db = asyncio.to_thread  # the event loop must never wait on SQLite: while it does, every other
                             # request (even static files) is frozen.


def _crawl_status_snapshot() -> dict[str, Any]:
    s = crawler().public_status()
    s["stats"] = db().stats()
    return s


def is_fresh(v: dict[str, Any]) -> bool:
    """A vehicle is fresh when it was crawled recently (a vehicle with zero camos counts too)."""
    crawled = int(v.get("crawled_at") or 0)
    if not crawled:
        return False
    return (time.time() - crawled) < int(cfg()["vehicle_refresh_hours"]) * 3600


def with_cover(p: dict[str, Any]) -> dict[str, Any]:
    imgs = p.get("images") or []
    p["cover"] = imgs[0] if imgs else None
    return p


# ------------------------------------------------------------------- pages
@app.get("/")
async def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html", headers={"Cache-Control": "no-cache"})


@app.get("/favicon.ico")
async def favicon() -> FileResponse:
    return FileResponse(STATIC_DIR / "wt.svg")


# ---------------------------------------------------------------- vehicles
@app.get("/api/vehicles")
def api_vehicles(q: str = "", group: str = "", nation: str = "", limit: int = 30, with_posts: int = 0):
    return {"list": db().search_vehicles(q, group, nation, limit=int(limit), only_with_posts=bool(with_posts))}


GROUP_LABELS = {"ground": "Танки", "aviation": "Самолёты", "helicopters": "Вертолёты", "ships": "Корабли", "other": "Другое"}


@app.get("/api/vehicles/facets")
def api_vehicle_facets(nation: str = "", group: str = "", role: str = ""):
    f = db().vehicle_facets(nation=nation, group=group, role=role)
    for g in f["groups"]:
        g["label"] = GROUP_LABELS.get(g["k"], g["k"] or "Другое")
    return f


@app.get("/api/vehicles/catalog")
def api_vehicle_catalog():
    return db().catalog_groups()


@app.get("/api/vehicles/{vid}")
def api_vehicle(vid: str):
    v = db().vehicle(vid)
    if not v:
        raise HTTPException(404, "vehicle not found")
    c = crawler()
    v["queued"] = bool(vid in c.in_queue)
    v["fresh"] = is_fresh(v)
    return v


@app.post("/api/vehicles/{vid}/refresh")
async def api_vehicle_refresh(vid: str, deep: int = 0, pages: int | None = None):
    if not await run_db(db().vehicle, vid):
        raise HTTPException(404, "vehicle not found")
    ok = await crawler().crawl_vehicle(vid, deep=bool(deep), pages=pages)
    return {"queued": ok, "status": crawler().public_status()}


# ------------------------------------------------------------------- posts
@app.get("/api/posts")
async def api_posts(
    vehicle: str | None = None, q: str = "", category: str = "", resolution: str = "", pbr: int = 0,
    hide_universal: int = 1, sort: str = "date", author_id: int | None = None, min_likes: int = 0,
    min_downloads: int = 0, favorites: int = 0, installed: int = 0, period_days: int | None = None,
    page: int = 0, page_size: int = 60, unassigned: int = 0, packs: str = "include",
):
    if page_size > 200:
        page_size = 200
    rows, total = await run_db(db().list_posts,
        vehicle=vehicle, q=q, category=category, resolution=resolution, pbr=bool(pbr),
        hide_universal=bool(hide_universal), universal_threshold=int(cfg()["universal_threshold"]), sort=sort,
        author_id=author_id, min_likes=min_likes, min_downloads=min_downloads, favorites=bool(favorites),
        installed=bool(installed), period_days=period_days, page=page, page_size=page_size, unassigned=bool(unassigned),
        packs=packs,
    )
    rows = [with_cover(r) for r in rows]
    extra: dict[str, Any] = {}
    if vehicle and packs == "exclude":
        extra["packs_total"] = (await run_db(db().list_posts,
            vehicle=vehicle, q=q, category=category, resolution=resolution, pbr=bool(pbr),
            hide_universal=bool(hide_universal), universal_threshold=int(cfg()["universal_threshold"]), sort=sort,
            author_id=author_id, min_likes=min_likes, min_downloads=min_downloads, period_days=period_days,
            page=0, page_size=1, packs="only"))[1]
    if vehicle:
        v = await run_db(db().vehicle, vehicle)
        if v:
            stale = not is_fresh(v)
            if stale:
                # fast lane: served right away even while a full index run is in progress
                await crawler().crawl_vehicle(vehicle, deep=False, pages=8)
            extra["vehicle"] = {k: v[k] for k in ("id", "name", "name_ru", "grp", "nation", "nation_ru", "rank", "role",
                                                 "role_ru", "icon", "crawled_at", "pages_done", "post_count")}
            extra["vehicle"]["queued"] = vehicle in crawler().in_queue
    return {"list": rows, "total": total, "page": page, "page_size": page_size, **extra}


@app.get("/api/posts/{lang_group}")
async def api_post(lang_group: int, refresh: int = 0):
    p = await run_db(db().get_post, lang_group)
    if p is None or refresh:
        try:
            raw = await wtl().post(lang_group)
            rec = parse_post(raw)
            await run_db(db().upsert_posts, [rec], None)
            p = await run_db(db().get_post, lang_group) or rec
        except WTLiveError as e:
            if p is None:
                raise HTTPException(502, f"WT Live: {e}") from e
    p["wt_url"] = f"https://live.warthunder.com/post/{lang_group}/en/"
    p["download_url"] = f"/api/posts/{lang_group}/download"
    p["install_url"] = f"/api/posts/{lang_group}/install"
    p["installed"] = bool(p.get("installed_path"))
    skins_dir = resolve_skins_dir(cfg())
    p["skins_dir"] = str(skins_dir) if skins_dir else None
    return with_cover(p)


@app.post("/api/posts/{lang_group}/hide")
def api_hide_post(lang_group: int, value: int):
    db().set_hidden(lang_group, bool(value))
    return {"ok": True, "lang_group": lang_group, "hidden": bool(value)}


@app.post("/api/authors/block")
def api_block_author(body: dict[str, Any]):
    author = str(body.get("author") or "").strip()
    if not author:
        raise HTTPException(400, "author is required")
    value = bool(body.get("value", 1))
    db().set_blocked(author, body.get("author_id"), value)
    return {"ok": True, "author": author, "blocked": value}


@app.get("/api/hidden")
def api_hidden():
    h = db().list_hidden()
    return {"posts": [with_cover(r) for r in h["posts"]], "authors": h["authors"]}


@app.post("/api/posts/{lang_group}/favorite")
def api_favorite(lang_group: int, value: int):
    db().set_favorite(lang_group, bool(value))
    _sync_backup()
    return {"ok": True, "favorite": bool(value)}


@app.get("/api/posts/{lang_group}/download")
async def api_download(lang_group: int):
    p = await run_db(db().get_post, lang_group)
    if not p or not p.get("file_link"):
        raise HTTPException(404, "no file")
    dest = resolve_downloads_dir(cfg()) / f"{lang_group}_{installer.safe_name(p.get('file_name') or 'camo.zip', 80)}"
    if not (dest.exists() and dest.stat().st_size > 0):
        try:
            await installer.download(wtl(), p["file_link"], dest)
        except Exception as e:  # noqa: BLE001
            raise HTTPException(502, f"Скачивание не удалось: {e}") from e
    return FileResponse(dest, filename=dest.name, media_type="application/octet-stream")


@app.post("/api/posts/{lang_group}/download")
async def api_download_to_dir(lang_group: int):
    """Save the archive into the downloads folder (no browser stream)."""
    p = await run_db(db().get_post, lang_group)
    if not p or not p.get("file_link"):
        raise HTTPException(404, "no file")
    dest = resolve_downloads_dir(cfg()) / f"{lang_group}_{installer.safe_name(p.get('file_name') or 'camo.zip', 80)}"
    try:
        if not (dest.exists() and dest.stat().st_size > 0):
            await installer.download(wtl(), p["file_link"], dest)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(502, f"Скачивание не удалось: {e}") from e
    return {"ok": True, "path": str(dest), "size": dest.stat().st_size}


@app.post("/api/posts/{lang_group}/install")
async def api_install(lang_group: int):
    p = await run_db(db().get_post, lang_group)
    if not p:
        raise HTTPException(404, "post not found")
    try:
        res = await installer.install_post(p, cfg(), wtl())
    except Exception as e:  # noqa: BLE001
        raise HTTPException(500, f"Установка не удалась: {e}") from e
    if res.get("ok"):
        await run_db(db().set_installed, lang_group, ";".join(res["folders"]))
        await run_db(_sync_backup)
    return res


@app.post("/api/posts/{lang_group}/uninstall")
async def api_uninstall(lang_group: int):
    p = await run_db(db().get_post, lang_group)
    if not p:
        raise HTTPException(404, "post not found")
    n = await asyncio.to_thread(installer.uninstall, p)
    await run_db(db().set_installed, lang_group, None)
    await run_db(_sync_backup)
    return {"ok": True, "removed": n}


@app.post("/api/install/scan")
def api_install_scan():
    """Forget install records whose folders disappeared from UserSkins."""
    with db().lock:
        rows = db().conn.execute("SELECT lang_group, installed_path FROM posts WHERE installed_path IS NOT NULL").fetchall()
    forgotten = 0
    for r in rows:
        parts = [x for x in str(r["installed_path"]).split(";") if x.strip()]
        if parts and not any(Path(x).exists() for x in parts):
            db().set_installed(int(r["lang_group"]), None)
            forgotten += 1
    if forgotten:
        _sync_backup()
    return {"ok": True, "forgotten": forgotten}


# ------------------------------------------------------------------ backup
_restore = RestoreJob()


def _backup_path() -> Path:
    return backup_mod.resolve_backup_file(cfg())


def _sync_backup() -> None:
    """Keep the Documents text file in sync after every install/uninstall/favorite change."""
    try:
        db_ = db()
        with db_.lock:   # now called from worker threads too
            backup_mod.write_backup(db_.conn, _backup_path())
    except Exception as e:  # noqa: BLE001
        log.warning("backup file not written: %s", e)


def _folders_exist(p: dict[str, Any]) -> bool:
    parts = [x for x in str(p.get("installed_path") or "").split(";") if x.strip()]
    return bool(parts) and any(Path(x).exists() for x in parts)


async def _fetch_post(lg: int) -> dict[str, Any]:
    raw = await wtl().post(lg)
    rec = parse_post(raw)
    await run_db(db().upsert_posts, [rec], None)
    return await run_db(db().get_post, lg) or rec


@app.get("/api/backup")
def api_backup_info():
    path = _backup_path()
    d = backup_mod.describe(path)
    with db().lock:
        d["db_installed"] = db().conn.execute("SELECT COUNT(*) FROM posts WHERE installed_path IS NOT NULL").fetchone()[0]
        d["db_favorites"] = db().conn.execute("SELECT COUNT(*) FROM posts WHERE favorite=1").fetchone()[0]
    d["restore"] = _restore.status
    return d


@app.post("/api/backup/write")
def api_backup_write():
    _sync_backup()
    return api_backup_info()


@app.post("/api/backup/open")
def api_backup_open(folder: int = 0):
    path = _backup_path()
    if folder:
        path.parent.mkdir(parents=True, exist_ok=True)
        os.startfile(str(path.parent))  # noqa: S606
    else:
        if not path.exists():
            _sync_backup()
        os.startfile(str(path))  # noqa: S606
    return {"ok": True, "path": str(path)}


@app.post("/api/backup/import-skins")
async def api_backup_import():
    """UserSkins folders made by WT Camo ('... [WT<id>]') -> mark as installed (DB lost/recreated)."""
    skins_dir = resolve_skins_dir(cfg())
    if not skins_dir:
        raise HTTPException(400, "Папка UserSkins не найдена — укажите её в настройках")
    found = recorded = failed = 0
    for folder in sorted(Path(skins_dir).iterdir()):
        m = re.search(r"\[WT(\d+)\]", folder.name)  # "... [WT123]" or "... [WT123] (variant)"
        if not m or not folder.is_dir():
            continue
        found += 1
        lg = int(m.group(1))
        try:
            p = await run_db(db().get_post, lg)
            if not p:
                p = await _fetch_post(lg)
            parts = [x for x in str(p.get("installed_path") or "").split(";") if x.strip()]
            if str(folder) not in parts:
                parts.append(str(folder))
                await run_db(db().set_installed, lg, ";".join(parts))
                recorded += 1
        except Exception as e:  # noqa: BLE001
            log.warning("import %s: %s", folder.name, e)
            failed += 1
    await run_db(_sync_backup)
    return {"ok": True, "found": found, "recorded": recorded, "failed": failed}


async def _restore_run(installed: list[dict[str, Any]], favorites: list[dict[str, Any]]) -> None:
    job = _restore
    ids = {e["lang_group"] for e in installed}
    fav_only = [e for e in favorites if e["lang_group"] not in ids]
    job.reset(len(installed) + len(fav_only))
    st = job.status
    skins_dir = resolve_skins_dir(cfg())
    for e in installed:
        if st["stop"]:
            break
        lg = int(e["lang_group"])
        job.current(e["title"] or str(lg))
        try:
            p = await run_db(db().get_post, lg)
            if p and _folders_exist(p):
                job.add("skipped", lg, p.get("title") or e["title"], "уже стоит в игре")
                continue
            if not skins_dir:
                job.add("failed", lg, e["title"], "папка UserSkins не найдена — укажите её в настройках")
                continue
            if not p or not p.get("file_link"):
                p = await _fetch_post(lg)
            res = await installer.install_post(p, cfg(), wtl())
            if res.get("ok"):
                await run_db(db().set_installed, lg, ";".join(res["folders"]))
                job.add("installed", lg, p.get("title") or e["title"], f"{res.get('blk', '?')} blk")
            else:
                job.add("failed", lg, e["title"], str(res.get("message") or res.get("error") or "не удалось"))
        except Exception as ex:  # noqa: BLE001
            job.add("failed", lg, e["title"], str(ex)[:140])
    for e in fav_only:
        if st["stop"]:
            break
        lg = int(e["lang_group"])
        job.current(e["title"] or str(lg))
        try:
            if not await run_db(db().get_post, lg):
                await _fetch_post(lg)
            await run_db(db().set_favorite, lg, True)
            job.add("favorite", lg, e["title"] or str(lg))
        except Exception as ex:  # noqa: BLE001
            job.add("failed", lg, e["title"], str(ex)[:140])
    st["running"] = False
    st["finished_at"] = int(time.time())
    st["current"] = None
    await run_db(_sync_backup)


@app.post("/api/backup/restore")
async def api_backup_restore():
    if _restore.status["running"]:
        return {"ok": True, "started": False, "status": _restore.status}
    path = _backup_path()
    d = backup_mod.read_backup(path)
    if not d["exists"]:
        raise HTTPException(404, f"Файл не найден: {path}")
    if not d["installed"] and not d["favorites"]:
        raise HTTPException(400, "В файле нет ни одного скина")
    asyncio.get_running_loop().create_task(_restore_run(d["installed"], d["favorites"]))
    return {"ok": True, "started": True, "total": len(d["installed"]) + len(d["favorites"])}


@app.get("/api/backup/restore/status")
async def api_backup_restore_status():
    return _restore.status


@app.post("/api/backup/restore/stop")
async def api_backup_restore_stop():
    _restore.status["stop"] = True
    return {"ok": True, "status": _restore.status}


# ----------------------------------------------------------------- crawling
@app.get("/api/crawl/status")
async def api_crawl_status():
    return await run_db(_crawl_status_snapshot)


@app.post("/api/crawl/stop")
async def api_crawl_stop():
    crawler().stop()
    return {"ok": True}


@app.post("/api/crawl/all")
async def api_crawl_all(groups: str | None = None):
    g = [x for x in (groups or "").split(",") if x]
    n = await crawler().crawl_all(g or None)
    return {"queued": n, "status": crawler().public_status()}


@app.post("/api/crawl/latest")
async def api_crawl_latest(pages: int = 8):
    res = await crawler().update_latest(pages=min(max(1, pages), 20))
    return {"ok": True, **res}


@app.get("/api/stats")
def api_stats():
    s = db().stats()
    s["catalog_updated"] = int(db().meta_get("catalog_updated", "0") or 0)
    s["latest_updated"] = int(db().meta_get("latest_updated", "0") or 0)
    s["threshold"] = cfg()["universal_threshold"]
    s["refresh_hours"] = cfg()["vehicle_refresh_hours"]
    s["skins_dir"] = str(resolve_skins_dir(cfg()) or "") or None
    s["skins_dir_auto"] = str(find_steam_wt_skins_dir() or "") or None
    s["downloads_dir"] = str(resolve_downloads_dir(cfg()))
    return s


# ------------------------------------------------------------------ config
@app.get("/api/config")
def api_config():
    c = cfg()
    return {k: v for k, v in c.items()} | {
        "skins_dir_detected": str(find_steam_wt_skins_dir() or "") or None,
        "skins_dir_effective": str(resolve_skins_dir(c) or "") or None,
    }


@app.post("/api/config")
async def api_config_set(request: Request):
    body = await request.json()
    c = cfg()
    for k, v in body.items():
        if k in DEFAULTS and v != c.get(k):
            if k in ("port", "workers", "universal_threshold", "max_pages_per_vehicle", "vehicle_refresh_hours",
                     "request_interval"):
                try:
                    v = float(v) if k == "request_interval" else int(v)
                except (TypeError, ValueError):
                    continue
            c[k] = v
    save_config(c)
    crawler().cfg = c
    wtl().request_interval = float(c["request_interval"])
    return api_config()


# ------------------------------------------------------------------ static
class NoCacheStatic(StaticFiles):
    """Always revalidate (ETag/304) so UI edits show up without a hard reload."""

    def file_response(self, *args, **kwargs):  # type: ignore[override]
        resp = super().file_response(*args, **kwargs)
        resp.headers["Cache-Control"] = "no-cache"
        return resp


if STATIC_DIR.exists():
    app.mount("/static", NoCacheStatic(directory=str(STATIC_DIR)), name="static")
