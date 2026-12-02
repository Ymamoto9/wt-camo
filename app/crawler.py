"""Background crawler: pulls WT Live feeds per vehicle into the local DB.

Two lanes share one rate-limited client:
* background queue — full/incremental indexing of many vehicles (priority = group order);
* fast lane — the vehicle the user has just opened.  It is served by a dedicated worker, and
  background workers pause between pages while the fast lane is busy, so the first results for a
  freshly opened vehicle appear within a couple of seconds even during a full index run.
"""
from __future__ import annotations

import asyncio
import itertools
import logging
import time
from collections import deque
from typing import Any

from .classify import parse_post
from .db import DB
from .wtlive import WTLive, WTLiveError

log = logging.getLogger("wtlive.crawler")

GROUP_ORDER = {"ground": 100_000, "aviation": 200_000, "helicopters": 300_000, "ships": 400_000, "other": 500_000}


class Crawler:
    def __init__(self, db: DB, wtl: WTLive, cfg: dict[str, Any]) -> None:
        self.db = db
        self.wtl = wtl
        self.cfg = cfg
        self.queue: asyncio.PriorityQueue = asyncio.PriorityQueue()
        self.fast_queue: asyncio.Queue = asyncio.Queue()
        self.seq = itertools.count()
        self.in_queue: set[str] = set()
        self.workers: list[asyncio.Task] = []
        self.fast_worker: asyncio.Task | None = None
        self.fast_active = 0          # interactive crawls in flight (>0 → background workers pause)
        self.fast_vids: set[str] = set()   # vehicles claimed by the fast lane (background skips them)
        self.fast_done: set[str] = set()   # vehicles finished by the fast lane in the current batch
        self.stop_flag = False
        self.status: dict[str, Any] = {
            "running": False, "mode": "idle", "current": None, "current_name": None,
            "batch_total": 0, "batch_done": 0, "queue_size": 0,
            "pages": 0, "new_posts": 0, "new_links": 0, "errors": 0,
            "started_at": 0, "finished_at": 0, "last_error": "", "log": [],
        }
        self._log: deque[str] = deque(maxlen=40)

    # ------------------------------------------------------------------ api
    def start(self) -> None:
        if self.workers:
            return
        for i in range(max(1, int(self.cfg.get("workers", 3)))):
            self.workers.append(asyncio.create_task(self._worker(i), name=f"wtcrawl-{i}"))
        self.fast_worker = asyncio.create_task(self._fast_worker(), name="wtcrawl-fast")

    async def shutdown(self) -> None:
        self.stop_flag = True
        self._drain()
        for w in self.workers:
            w.cancel()
        if self.fast_worker:
            self.fast_worker.cancel()
        self.workers = []
        self.fast_worker = None

    def note(self, msg: str) -> None:
        line = time.strftime("%H:%M:%S") + "  " + msg
        self._log.append(line)
        self.status["log"] = list(self._log)
        log.info(msg)

    def _total_queued(self) -> int:
        return self.queue.qsize() + self.fast_queue.qsize()


    def enqueue(self, vid: str, *, priority: int = 0, pages: int | None = None, deep: bool = False) -> bool:
        if vid in self.in_queue:
            return False
        self.in_queue.add(vid)
        self.queue.put_nowait((priority, next(self.seq), {"vid": vid, "pages": pages, "deep": deep, "fast": False}))
        self.status["queue_size"] = self._total_queued()
        return True

    def _drain(self) -> None:
        for q in (self.queue, self.fast_queue):
            while not q.empty():
                try:
                    item = q.get_nowait()
                    item = item[2] if isinstance(item, tuple) else item
                    self.in_queue.discard(item["vid"])
                    self.fast_vids.discard(item["vid"])
                except asyncio.QueueEmpty:
                    break
        self.status["queue_size"] = 0

    async def crawl_all(self, groups: list[str] | None = None) -> int:
        """Queue every vehicle (optionally only some groups) for an incremental crawl."""
        self.stop_flag = False
        self.fast_done.clear()
        with self.db.lock:
            rows = self.db.conn.execute("SELECT id, grp, name FROM vehicles ORDER BY name").fetchall()
        n = 0
        for r in rows:
            grp = r["grp"] or "other"
            if groups and grp not in groups:
                continue
            base = GROUP_ORDER.get(grp, 500_000)
            if self.enqueue(r["id"], priority=base + n, pages=None, deep=False):
                n += 1
        if n:
            self.status.update({"running": True, "mode": "all", "batch_total": self.status["batch_total"] + n,
                                "started_at": int(time.time()), "finished_at": 0})
            self.note(f"Поставлено в очередь машин: {n}")
        return n

    async def crawl_vehicle(self, vid: str, deep: bool = False, pages: int | None = None) -> bool:
        """Put one vehicle into the fast lane (served immediately, background indexing pauses)."""
        self.stop_flag = False
        if vid not in self.fast_vids:
            self.in_queue.add(vid)
            self.fast_vids.add(vid)
            self.fast_queue.put_nowait({"vid": vid, "pages": pages, "deep": deep, "fast": True})
            self.status["queue_size"] = self._total_queued()
        if not self.status["running"]:
            self.status.update({"running": True, "mode": "vehicle", "started_at": int(time.time()), "finished_at": 0})
        return True

    async def update_latest(self, pages: int = 8) -> dict[str, Any]:
        """Pull the global 'latest camouflages' feed (no vehicle filter)."""
        new = 0
        fetched = 0
        for p in range(max(1, pages)):
            try:
                raw = await self.wtl.feed(vehicle=None, sort="date", page=p)
            except WTLiveError as e:
                self.status["last_error"] = str(e)
                self.status["errors"] += 1
                self.note(f"Лента: ошибка {e}")
                break
            if not raw:
                break
            parsed = [parse_post(x) for x in raw]
            res = self.db.upsert_posts(parsed, None)
            new += res["new_posts"]
            fetched += len(parsed)
            if p >= 1 and res["new_posts"] == 0:
                break
        self.db.meta_set("latest_updated", str(int(time.time())))
        self.status["latest_updated"] = int(time.time())
        return {"fetched": fetched, "new": new}

    # -------------------------------------------------------------- workers
    async def _fast_worker(self) -> None:
        while True:
            item = None
            try:
                item = await self.fast_queue.get()
            except asyncio.CancelledError:
                return
            if item is None:
                return
            try:
                if self.stop_flag:
                    self.db.set_queued(item["vid"], False)
                    continue
                self.fast_active += 1
                try:
                    await self._crawl(item)
                finally:
                    self.fast_vids.discard(item["vid"])
                    self.fast_done.add(item["vid"])
            except asyncio.CancelledError:
                self.in_queue.discard(item["vid"])
                return
            except Exception as e:  # noqa: BLE001
                log.exception("fast crawl failed for %s", item["vid"])
                self.status["errors"] += 1
                self.status["last_error"] = f"{item['vid']}: {e}"
                self.note(f"Ошибка {item['vid']}: {e}")
                self.db.set_queued(item["vid"], False)
            finally:
                self.fast_active = max(0, self.fast_active - 1)
                self.fast_queue.task_done()
                self._maybe_finished()

    async def _worker(self, idx: int) -> None:
        while True:
            item = None
            try:
                _, _, item = await self.queue.get()
            except asyncio.CancelledError:
                return
            if item is None:
                return
            try:
                if self.stop_flag:
                    continue
                if item["vid"] in self.fast_vids or item["vid"] in self.fast_done:
                    self._finish_one()
                    continue   # handled (or being handled) by the fast lane — skip the background copy
                await self._crawl(item)
            except asyncio.CancelledError:
                self.in_queue.discard(item["vid"])
                return
            except Exception as e:  # noqa: BLE001
                log.exception("crawl failed for %s", item["vid"])
                self.status["errors"] += 1
                self.status["last_error"] = f"{item['vid']}: {e}"
                self.note(f"Ошибка {item['vid']}: {e}")
                self.db.set_queued(item["vid"], False)
                self._finish_one()
            finally:
                self.queue.task_done()

    def _finish_one(self) -> None:
        self.status["batch_done"] += 1
        self._maybe_finished()

    def _maybe_finished(self) -> None:
        self.status["queue_size"] = self._total_queued()
        if self._total_queued() == 0 and self.fast_active == 0 and self.status["running"]:
            self.status["running"] = False
            self.status["finished_at"] = int(time.time())
            self.status["current"] = None
            if self.status["mode"] == "all":
                self.note("Очередь пуста — индексация завершена")

    async def _wait_for_fast_lane(self) -> None:
        """Background workers idle while the user's vehicle is being fetched."""
        while self.fast_active and not self.stop_flag:
            await asyncio.sleep(0.25)

    async def _crawl(self, item: dict[str, Any]) -> None:
        vid = item["vid"]
        deep = bool(item.get("deep"))
        fast = bool(item.get("fast"))
        max_pages = int(item.get("pages") or self.cfg.get("max_pages_per_vehicle", 80))
        self.db.set_queued(vid, True)
        v = self.db.vehicle(vid)
        wt_vid = (v or {}).get("wt_id") or vid   # WT Live's vehicle filter is case-sensitive (tools/fix_wt_ids.py)
        self.status["current"] = vid
        self.status["current_name"] = (v or {}).get("name_ru") or (v or {}).get("name") or vid
        pages = 0
        total_new = total_links = 0
        last_err = None
        try:
            for p in range(max_pages):
                if self.stop_flag:
                    break
                if not fast:
                    await self._wait_for_fast_lane()
                    if self.stop_flag:
                        break
                try:
                    raw = await self.wtl.feed(vehicle=wt_vid, sort="date", page=p)
                except WTLiveError as e:
                    last_err = str(e)
                    self.status["errors"] += 1
                    self.note(f"{vid}: {e}")
                    if p == 0:
                        raise
                    break
                if not raw:
                    break
                parsed = [parse_post(x) for x in raw]
                res = self.db.upsert_posts(parsed, vid)
                pages += 1
                total_new += res["new_posts"]
                total_links += res["new_links"]
                self.status["pages"] += 1
                self.status["new_posts"] += res["new_posts"]
                self.status["new_links"] += res["new_links"]
                if not deep and p >= 1 and res["new_posts"] == 0 and res["new_links"] == 0:
                    break
        finally:
            # a vehicle with zero camos is marked as crawled too — otherwise it is re-fetched on every open
            self.db.mark_vehicle(vid, pages, deep)
            self.in_queue.discard(vid)
            if fast:
                self._maybe_finished()
            else:
                self._finish_one()
        if last_err and pages == 0:
            self.status["last_error"] = f"{vid}: {last_err}"
        elif pages:
            self.note(f"{vid}: {pages} стр., новых постов {total_new}, привязок {total_links}")
        else:
            self.note(f"{vid}: камуфляжей нет")

    def stop(self) -> None:
        self.stop_flag = True
        self._drain()
        for vid in list(self.in_queue):
            if vid != self.status.get("current"):
                self.db.set_queued(vid, False)
        self.note("Остановлено пользователем")

    def public_status(self) -> dict[str, Any]:
        s = dict(self.status)
        s["queue_size"] = self._total_queued()
        s["fast_active"] = self.fast_active
        s["requests"] = self.wtl.requests
        s["client_errors"] = self.wtl.errors
        s["latest_updated"] = int(self.db.meta_get("latest_updated", "0") or 0)
        return s
