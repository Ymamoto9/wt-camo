"""SQLite storage: vehicle catalog, posts, post<->vehicle links, FTS."""
from __future__ import annotations

import json
import logging
import re
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

log = logging.getLogger("wtlive.db")

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS vehicles(
  id TEXT PRIMARY KEY, name TEXT, name_ru TEXT, search TEXT, grp TEXT, nation TEXT, nation_ru TEXT,
  rank TEXT, role TEXT, role_ru TEXT, icon TEXT,
  crawled_at INTEGER DEFAULT 0, pages_done INTEGER DEFAULT 0, queued INTEGER DEFAULT 0, wt_id TEXT);
CREATE TABLE IF NOT EXISTS posts(
  lang_group INTEGER PRIMARY KEY, post_id INTEGER, language TEXT, type TEXT, created INTEGER,
  author_id INTEGER, author TEXT, avatar TEXT,
  likes INTEGER DEFAULT 0, downloads INTEGER DEFAULT 0, comments INTEGER DEFAULT 0, views INTEGER DEFAULT 0,
  title TEXT, description_html TEXT, description_text TEXT, tags TEXT,
  images TEXT, file_name TEXT, file_link TEXT, file_size INTEGER DEFAULT 0, file_type TEXT,
  pbr_ready INTEGER DEFAULT 0, market_suitable INTEGER DEFAULT 0, category TEXT DEFAULT '', franchise TEXT DEFAULT '',
  resolution TEXT DEFAULT '', features TEXT, n_vehicles INTEGER DEFAULT 0,
  favorite INTEGER DEFAULT 0, installed_path TEXT, installed_at INTEGER DEFAULT 0,
  hidden INTEGER DEFAULT 0,
  fetched_at INTEGER, first_seen INTEGER);
CREATE TABLE IF NOT EXISTS blocked_authors(author TEXT PRIMARY KEY, author_id INTEGER, created INTEGER);
CREATE TABLE IF NOT EXISTS post_vehicles(
  lang_group INTEGER NOT NULL, vehicle_id TEXT NOT NULL, explicit INTEGER DEFAULT 0,
  PRIMARY KEY(lang_group, vehicle_id)) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS idx_post_vehicles_v ON post_vehicles(vehicle_id);
CREATE INDEX IF NOT EXISTS idx_posts_created ON posts(created);
CREATE INDEX IF NOT EXISTS idx_posts_cat ON posts(category);
-- Hot paths (feed COUNT / ORDER BY, status counters, archive-size sum) must be index-only:
-- a table scan of `posts` walks the whole 370 MB file page by page (minutes on a cold HDD).
CREATE INDEX IF NOT EXISTS idx_posts_feed ON posts(hidden, created, author);
CREATE INDEX IF NOT EXISTS idx_posts_fav ON posts(favorite);
CREATE INDEX IF NOT EXISTS idx_posts_installed ON posts(installed_path);
CREATE INDEX IF NOT EXISTS idx_posts_size ON posts(file_size);
CREATE VIRTUAL TABLE IF NOT EXISTS posts_fts USING fts5(
  title, description_text, author, tags, content='posts', content_rowid='lang_group',
  tokenize='unicode61 remove_diacritics 2');
CREATE TRIGGER IF NOT EXISTS posts_ai AFTER INSERT ON posts BEGIN
  INSERT INTO posts_fts(rowid, title, description_text, author, tags)
  VALUES (new.lang_group, new.title, new.description_text, new.author, new.tags); END;
CREATE TRIGGER IF NOT EXISTS posts_ad AFTER DELETE ON posts BEGIN
  INSERT INTO posts_fts(posts_fts, rowid, title, description_text, author, tags)
  VALUES ('delete', old.lang_group, old.title, old.description_text, old.author, old.tags); END;
CREATE TRIGGER IF NOT EXISTS posts_au AFTER UPDATE ON posts BEGIN
  INSERT INTO posts_fts(posts_fts, rowid, title, description_text, author, tags)
  VALUES ('delete', old.lang_group, old.title, old.description_text, old.author, old.tags);
  INSERT INTO posts_fts(rowid, title, description_text, author, tags)
  VALUES (new.lang_group, new.title, new.description_text, new.author, new.tags); END;
CREATE TRIGGER IF NOT EXISTS pv_ai AFTER INSERT ON post_vehicles BEGIN
  UPDATE posts SET n_vehicles = n_vehicles + 1 WHERE lang_group = NEW.lang_group; END;
"""

POST_COLS = """p.lang_group, p.post_id, p.language, p.type, p.created, p.author_id, p.author, p.avatar,
p.likes, p.downloads, p.comments, p.views, p.title, p.description_html, p.description_text, p.tags,
p.images, p.file_name, p.file_link, p.file_size, p.file_type, p.pbr_ready, p.market_suitable,
p.category, p.franchise, p.resolution, p.features, p.n_vehicles, p.favorite, p.installed_path,
p.installed_at, p.fetched_at, p.first_seen, p.hidden"""

SORTS = {
    "date": "p.created DESC, p.lang_group DESC",
    "likes": "p.likes DESC, p.created DESC",
    "downloads": "p.downloads DESC, p.created DESC",
    "comments": "p.comments DESC, p.created DESC",
    "views": "p.views DESC, p.created DESC",
    "title": "p.title COLLATE NOCASE ASC",
}
JSON_COLS = ("tags", "images", "features")


def fts_query(q: str) -> str:
    """Sanitize user input into an FTS5 MATCH expression."""
    tokens = [t for t in re_split(q) if t]
    if not tokens:
        return '""'
    return " ".join(f'"{t}"*' for t in tokens[:8])


MARK_RE = re.compile(r"^([^\w(\[]+)")


def re_split(q: str) -> list[str]:
    return re.findall(r"[\w\u00c0-\uffff]+", q, flags=re.UNICODE)


class DB:
    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self._stats_cache: tuple[float, dict[str, Any]] | None = None
        self.conn = sqlite3.connect(str(path), check_same_thread=False, timeout=30)
        self.conn.row_factory = sqlite3.Row
        with self.lock:
            self.conn.execute("PRAGMA journal_mode=WAL")
            self.conn.execute("PRAGMA synchronous=NORMAL")
            self.conn.execute("PRAGMA cache_size=-65536")   # 64 MB instead of the 2 MB default
            self.conn.executescript(SCHEMA)
            self.conn.commit()
            try:
                self.conn.execute("ALTER TABLE vehicles ADD COLUMN mark TEXT")
            except sqlite3.OperationalError:
                pass
            try:
                self.conn.execute("ALTER TABLE vehicles ADD COLUMN wt_id TEXT")
            except sqlite3.OperationalError:
                pass
            try:
                self.conn.execute("ALTER TABLE posts ADD COLUMN hidden INTEGER DEFAULT 0")
            except sqlite3.OperationalError:
                pass
            self.conn.commit()

    def close(self) -> None:
        with self.lock:
            self.conn.close()

    # ------------------------------------------------------------------ meta
    def meta_get(self, key: str, default: str | None = None) -> str | None:
        with self.lock:
            row = self.conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return row["value"] if row else default

    def meta_set(self, key: str, value: str) -> None:
        with self.lock:
            self.conn.execute("INSERT INTO meta(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                              (key, value))
            self.conn.commit()

    # -------------------------------------------------------------- catalog
    def sync_catalog(self, vehicles: list[dict[str, Any]]) -> dict[str, int]:
        """Insert/update vehicles from vehicles.json; keeps crawl counters."""
        n = 0
        with self.lock:
            cur = self.conn.cursor()
            grp_fix = {"naval": "ships", "helicopter": "helicopters", "air": "aviation"}
            for v in vehicles:
                v["group"] = grp_fix.get(v.get("group") or "", v.get("group") or "")
                for k in ("name", "name_ru", "role", "role_ru", "nation_ru"):
                    if v.get(k):
                        v[k] = str(v[k]).replace(" ", " ").replace("​", "").strip()
                m = MARK_RE.match(v.get("name") or "")
                mark = m.group(1).strip() if m else ""
                if m:
                    v["name"] = (v["name"] or "")[m.end():].strip()
                    v["name_ru"] = MARK_RE.sub("", v.get("name_ru") or "").strip()
                v["mark"] = mark
                search = " ".join([
                    v.get("name") or "", v.get("name_ru") or "", v.get("id") or "",
                    (v.get("id") or "").split("_", 1)[-1].replace("_", " "),
                ]).lower()
                cur.execute(
                    """INSERT INTO vehicles(id, name, name_ru, search, grp, nation, nation_ru, rank, role, role_ru, icon, mark, wt_id)
                       VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)
                       ON CONFLICT(id) DO UPDATE SET
                         name=excluded.name, name_ru=excluded.name_ru, search=excluded.search, grp=excluded.grp,
                         nation=excluded.nation, nation_ru=excluded.nation_ru, rank=excluded.rank,
                         role=excluded.role, role_ru=excluded.role_ru, icon=excluded.icon, mark=excluded.mark,
                         wt_id=COALESCE(NULLIF(excluded.wt_id, excluded.id), vehicles.wt_id, excluded.id)""",
                    (v["id"], v.get("name") or v["id"], v.get("name_ru") or "", search, v.get("group") or "",
                     v.get("nation") or "", v.get("nation_ru") or "", v.get("rank") or "", v.get("role") or "",
                     v.get("role_ru") or "", v.get("icon") or "", mark, v.get("wt_id") or v["id"]))
                n += 1
            self.conn.commit()
        return {"vehicles": n}

    def search_vehicles(self, q: str = "", group: str = "", nation: str = "", limit: int = 30,
                        only_with_posts: bool = False) -> list[dict[str, Any]]:
        q = q.strip().lower()
        where, params = [], []
        if q:
            toks = re_split(q)
            for t in toks[:6]:
                where.append("(v.search LIKE ? OR v.name_ru LIKE ?)")
                params += [f"%{t}%", f"%{t}%"]
        if group:
            where.append("v.grp = ?")
            params.append(group)
        if nation:
            where.append("v.nation = ?")
            params.append(nation)
        if only_with_posts:
            where.append("EXISTS(SELECT 1 FROM post_vehicles pv WHERE pv.vehicle_id = v.id)")
        sql = """SELECT v.*, (SELECT COUNT(*) FROM post_vehicles pv WHERE pv.vehicle_id = v.id) AS post_count
                 FROM vehicles v"""
        if where:
            sql += " WHERE " + " AND ".join(where)
        if q:
            # exact-ish matches first (shorter names first), then by post count
            sql += " ORDER BY (CASE WHEN v.search LIKE ? THEN 0 ELSE 1 END), LENGTH(v.name), post_count DESC"
            params.append(f"%{toks[0]}%")
        else:
            sql += " ORDER BY post_count DESC, v.name"
        sql += f" LIMIT {int(limit)}"
        with self.lock:
            rows = self.conn.execute(sql, params).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["post_count"] = int(d.get("post_count") or 0)
            out.append(d)
        return self.dedupe_names(out)

    def vehicle_facets(self, nation: str = "", group: str = "", role: str = "") -> dict[str, Any]:
        """Counts for the cascade: nation -> type -> class -> vehicle, each list
        filtered by the selections above it."""
        base = ("FROM vehicles v LEFT JOIN (SELECT vehicle_id, COUNT(*) n FROM post_vehicles GROUP BY vehicle_id) pc "
                "ON pc.vehicle_id = v.id")

        def where(**skip) -> tuple[str, list]:
            w, p = [], []
            if nation and not skip.get("nation"):
                w.append("v.nation = ?"); p.append(nation)
            if group and not skip.get("group"):
                w.append("v.grp = ?"); p.append(group)
            if role and not skip.get("role"):
                w.append("v.role = ?"); p.append(role)
            return (" WHERE " + " AND ".join(w)) if w else "", p

        with self.lock:
            c = self.conn
            w, p = where(nation=True)
            nations = [dict(r) for r in c.execute(
                f"SELECT v.nation AS k, MIN(v.nation_ru) AS label, COUNT(*) AS vehicles, COALESCE(SUM(pc.n),0) AS posts {base}{w} "
                "GROUP BY v.nation ORDER BY posts DESC, vehicles DESC", p)]
            w, p = where(group=True)
            groups = [dict(r) for r in c.execute(
                f"SELECT v.grp AS k, COUNT(*) AS vehicles, COALESCE(SUM(pc.n),0) AS posts {base}{w} "
                "GROUP BY v.grp ORDER BY posts DESC, vehicles DESC", p)]
            w, p = where(role=True)
            roles = [dict(r) for r in c.execute(
                f"SELECT v.role AS k, MIN(v.role_ru) AS label, COUNT(*) AS vehicles, COALESCE(SUM(pc.n),0) AS posts {base}{w} "
                "GROUP BY v.role ORDER BY posts DESC, vehicles DESC", p)]
            w, p = where()
            vehicles = [dict(r) for r in c.execute(
                f"SELECT v.id, v.name, v.name_ru, v.rank, v.role_ru, v.nation_ru, v.nation, v.mark, COALESCE(pc.n,0) AS post_count {base}{w} "
                "ORDER BY CAST(v.rank AS INTEGER) DESC, (v.name_ru COLLATE NOCASE) LIMIT 500", p)]
        for lst in (nations, roles):
            for d in lst:
                if d["label"] is None:
                    d["label"] = d["k"]
        return {"nations": nations, "groups": groups, "roles": roles, "vehicles": self.dedupe_names(vehicles)}

    @staticmethod
    def dedupe_names(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Same nation + same clean name -> keep the wiki icon as a suffix: 'Leopard 2A5 [␙]'."""
        seen: dict[tuple, int] = {}
        for r in rows:
            key = (r.get("nation"), (r.get("name_ru") or r.get("name") or "").lower())
            seen[key] = seen.get(key, 0) + 1
        for r in rows:
            key = (r.get("nation"), (r.get("name_ru") or r.get("name") or "").lower())
            if r.get("mark") and seen.get(key, 0) > 1:
                suf = f" [{r['mark']}]"
                if r.get("name_ru"):
                    r["name_ru"] += suf
                else:
                    r["name"] = (r.get("name") or "") + suf
        return rows

    def vehicle(self, vid: str) -> dict[str, Any] | None:
        with self.lock:
            row = self.conn.execute(
                "SELECT v.*, (SELECT COUNT(*) FROM post_vehicles pv WHERE pv.vehicle_id = v.id) AS post_count "
                "FROM vehicles v WHERE v.id=?", (vid,)).fetchone()
        return dict(row) if row else None

    def mark_vehicle(self, vid: str, pages: int, deep: bool) -> None:
        with self.lock:
            self.conn.execute(
                "UPDATE vehicles SET crawled_at=?, pages_done=?, queued=0 WHERE id=?",
                (int(time.time()), pages, vid))
            self.conn.commit()

    def set_queued(self, vid: str, on: bool) -> None:
        with self.lock:
            self.conn.execute("UPDATE vehicles SET queued=? WHERE id=?", (1 if on else 0, vid))
            self.conn.commit()

    def catalog_groups(self) -> dict[str, Any]:
        with self.lock:
            rows = self.conn.execute(
                "SELECT grp, nation, nation_ru, COUNT(*) AS n FROM vehicles GROUP BY grp, nation ORDER BY n DESC").fetchall()
        groups: dict[str, int] = {}
        nations: dict[str, dict[str, int]] = {}
        for r in rows:
            g = r["grp"] or "other"
            groups[g] = groups.get(g, 0) + int(r["n"])
            nations.setdefault(g, {})
            key = r["nation"] or "?"
            ent = nations[g].setdefault(key, {"n": 0, "nation_ru": r["nation_ru"] or key})
            ent["n"] += int(r["n"])
        return {"groups": groups, "nations": nations}

    # ---------------------------------------------------------------- posts
    def upsert_posts(self, posts: list[dict[str, Any]], vehicle_id: str | None) -> dict[str, int]:
        now = int(time.time())
        new_posts = new_links = 0
        with self.lock:
            cur = self.conn.cursor()
            for p in posts:
                lg = p["lang_group"]
                cur.execute("SELECT 1 FROM posts WHERE lang_group=?", (lg,))
                exists = cur.fetchone() is not None
                cur.execute(
                    """INSERT INTO posts(lang_group, post_id, language, type, created, author_id, author, avatar,
                        likes, downloads, comments, views, title, description_html, description_text, tags, images,
                        file_name, file_link, file_size, file_type, pbr_ready, market_suitable, category, franchise,
                        resolution, features, n_vehicles, favorite, installed_path, installed_at, fetched_at, first_seen)
                       VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,0,0,NULL,0,?,?)
                       ON CONFLICT(lang_group) DO UPDATE SET
                        post_id=excluded.post_id, language=excluded.language, type=excluded.type, created=excluded.created,
                        author_id=excluded.author_id, author=excluded.author, avatar=excluded.avatar,
                        likes=excluded.likes, downloads=excluded.downloads, comments=excluded.comments, views=excluded.views,
                        title=excluded.title, description_html=excluded.description_html, description_text=excluded.description_text,
                        tags=excluded.tags, images=excluded.images, file_name=excluded.file_name, file_link=excluded.file_link,
                        file_size=excluded.file_size, file_type=excluded.file_type, pbr_ready=excluded.pbr_ready,
                        market_suitable=excluded.market_suitable, category=excluded.category, franchise=excluded.franchise,
                        resolution=excluded.resolution, features=excluded.features, fetched_at=excluded.fetched_at""",
                    (lg, p["post_id"], p["language"], p["type"], p["created"], p["author_id"], p["author"], p["avatar"],
                     p["likes"], p["downloads"], p["comments"], p["views"], p["title"], p["description_html"],
                     p["description_text"], json.dumps(p["tags"], ensure_ascii=False),
                     json.dumps(p["images"], ensure_ascii=False), p["file_name"], p["file_link"], p["file_size"],
                     p["file_type"], p["pbr_ready"], p["market_suitable"], p["category"], p["franchise"],
                     p["resolution"], json.dumps(p["features"]), now, now))
                if not exists:
                    new_posts += 1
                if vehicle_id:
                    cur.execute(
                        "INSERT OR IGNORE INTO post_vehicles(lang_group, vehicle_id, explicit) VALUES(?,?,?)",
                        (lg, vehicle_id, 1 if is_explicit(p["tags"], vehicle_id) else 0))
                    if cur.rowcount > 0:
                        new_links += 1
            self.conn.commit()
        return {"new_posts": new_posts, "new_links": new_links}

    def list_posts(self, *, vehicle: str | None = None, q: str = "", category: str = "", resolution: str = "",
                   pbr: bool = False, hide_universal: bool = True, universal_threshold: int = 4, sort: str = "date",
                   author_id: int | None = None, min_likes: int = 0, min_downloads: int = 0, favorites: bool = False,
                   installed: bool = False, period_days: int | None = None, page: int = 0, page_size: int = 60,
                   unassigned: bool = False, packs: str = "include", show_hidden: bool = False,
                   hidden_only: bool = False) -> tuple[list[dict[str, Any]], int]:
        where, params = ["1=1"], []
        joins = ""
        if vehicle:
            joins = " JOIN post_vehicles pv ON pv.lang_group = p.lang_group AND pv.vehicle_id = ?"
            params.append(vehicle)
        if q:
            where.append("p.lang_group IN (SELECT rowid FROM posts_fts WHERE posts_fts MATCH ?)")
            params.append(fts_query(q))
        if category == "historical_any":
            where.append("p.category IN ('historical','semi_historical')")
        elif category == "crossover_any":
            where.append("p.category IN ('crossover','fictional')")
        elif category:
            where.append("p.category = ?")
            params.append(category)
        if resolution:
            where.append("CAST(REPLACE(p.resolution,'K','') AS INTEGER) >= ?")
            params.append(int(resolution))
        if pbr:
            where.append("(p.pbr_ready = 1 OR p.features LIKE '%\"pbr\"%')")
        if hide_universal:
            if vehicle:
                where.append("(p.n_vehicles < ? OR pv.explicit = 1)")
            else:
                where.append("(p.n_vehicles < ? OR p.n_vehicles = 0)")
            params.append(int(universal_threshold))
        if unassigned:
            where.append("p.n_vehicles = 0")
        if hidden_only:
            where.append("p.hidden = 1")
        elif not show_hidden:
            where.append("(p.hidden = 0 AND (p.author IS NULL OR p.author = '' OR "
                         "p.author NOT IN (SELECT author FROM blocked_authors)))")
        if packs == "exclude":
            where.append("(p.n_vehicles <= 1 AND COALESCE(p.features,'') NOT LIKE '%\"pack\"%' "
                         "AND COALESCE(p.features,'') NOT LIKE '%\"template\"%')")
        elif packs == "only":
            where.append("(p.n_vehicles >= 2 OR COALESCE(p.features,'') LIKE '%\"pack\"%' "
                         "OR COALESCE(p.features,'') LIKE '%\"template\"%')")
        if author_id:
            where.append("p.author_id = ?")
            params.append(int(author_id))
        if min_likes:
            where.append("p.likes >= ?")
            params.append(int(min_likes))
        if min_downloads:
            where.append("p.downloads >= ?")
            params.append(int(min_downloads))
        if favorites:
            where.append("p.favorite = 1")
        if installed:
            where.append("p.installed_path IS NOT NULL")
        if period_days:
            where.append("p.created >= ?")
            params.append(int(time.time()) - int(period_days) * 86400)
        order = SORTS.get(sort, SORTS["date"])
        wsql = " AND ".join(where)
        with self.lock:
            total = self.conn.execute(f"SELECT COUNT(*) FROM posts p{joins} WHERE {wsql}", params).fetchone()[0]
            explicit_col = ", pv.explicit AS explicit" if vehicle else ""
            rows = self.conn.execute(
                f"SELECT {POST_COLS}{explicit_col} FROM posts p{joins} WHERE {wsql} ORDER BY {order} LIMIT ? OFFSET ?",
                params + [int(page_size), int(page) * int(page_size)]).fetchall()
        return [row_to_dict(r) for r in rows], int(total)

    def get_post(self, lang_group: int) -> dict[str, Any] | None:
        with self.lock:
            row = self.conn.execute(f"SELECT {POST_COLS} FROM posts p WHERE p.lang_group=?", (lang_group,)).fetchone()
            if not row:
                return None
            vehicles = self.conn.execute(
                "SELECT v.id, v.name, v.name_ru, v.grp, pv.explicit FROM post_vehicles pv JOIN vehicles v ON v.id = pv.vehicle_id "
                "WHERE pv.lang_group=? ORDER BY v.name", (lang_group,)).fetchall()
        d = row_to_dict(row)
        d["vehicles"] = [dict(v) for v in vehicles]
        return d

    def set_hidden(self, lang_group: int, value: bool) -> None:
        with self.lock:
            self.conn.execute("UPDATE posts SET hidden=? WHERE lang_group=?", (1 if value else 0, lang_group))
            self.conn.commit()

    def set_blocked(self, author: str, author_id: int | None, value: bool) -> None:
        with self.lock:
            if value:
                self.conn.execute("INSERT OR REPLACE INTO blocked_authors(author, author_id, created) VALUES(?,?,?)",
                                  (author, author_id, int(time.time())))
            else:
                self.conn.execute("DELETE FROM blocked_authors WHERE author=?", (author,))
            self.conn.commit()

    def list_hidden(self) -> dict[str, Any]:
        with self.lock:
            posts = self.conn.execute(
                f"SELECT {POST_COLS} FROM posts p WHERE p.hidden = 1 ORDER BY p.created DESC LIMIT 300").fetchall()
            authors = [dict(r) for r in self.conn.execute(
                "SELECT author, author_id, created FROM blocked_authors ORDER BY created DESC").fetchall()]
        return {"posts": [row_to_dict(r) for r in posts], "authors": authors}

    def recompute_features(self) -> int:
        """Re-run detect_features() for every stored post (after classifier changes)."""
        from .classify import detect_features
        n = 0
        with self.lock:
            rows = self.conn.execute("SELECT lang_group, description_text, tags, pbr_ready, file_name FROM posts").fetchall()
            for r in rows:
                try:
                    tags = json.loads(r["tags"] or "[]")
                except Exception:
                    tags = []
                feats = detect_features(r["description_text"] or "", tags, bool(r["pbr_ready"]), r["file_name"] or "")
                self.conn.execute("UPDATE posts SET features=? WHERE lang_group=?",
                                  (json.dumps(feats, ensure_ascii=False), r["lang_group"]))
                n += 1
            self.conn.commit()
        return n

    def set_favorite(self, lang_group: int, value: bool) -> None:
        with self.lock:
            self.conn.execute("UPDATE posts SET favorite=? WHERE lang_group=?", (1 if value else 0, lang_group))
            self.conn.commit()

    def set_installed(self, lang_group: int, path: str | None) -> None:
        with self.lock:
            self.conn.execute("UPDATE posts SET installed_path=?, installed_at=? WHERE lang_group=?",
                              (path, int(time.time()) if path else 0, lang_group))
            self.conn.commit()

    def installed_by_path(self, path: str) -> dict[str, Any] | None:
        with self.lock:
            row = self.conn.execute(f"SELECT {POST_COLS} FROM posts p WHERE p.installed_path=?", (path,)).fetchone()
        return row_to_dict(row) if row else None

    STATS_TTL = 3.0   # every open tab polls /api/crawl/status every 4 s; share one computation

    def stats(self) -> dict[str, Any]:
        cached = self._stats_cache
        if cached and time.monotonic() - cached[0] < self.STATS_TTL:
            return dict(cached[1])
        with self.lock:
            c = self.conn
            posts = c.execute("SELECT COUNT(*) FROM posts").fetchone()[0]
            linked = c.execute("SELECT COUNT(DISTINCT lang_group) FROM post_vehicles").fetchone()[0]
            vehicles = c.execute("SELECT COUNT(*) FROM vehicles").fetchone()[0]
            vehicles_with = c.execute("SELECT COUNT(DISTINCT vehicle_id) FROM post_vehicles").fetchone()[0]
            crawled = c.execute("SELECT COUNT(*) FROM vehicles WHERE crawled_at > 0").fetchone()[0]
            favorites = c.execute("SELECT COUNT(*) FROM posts WHERE favorite=1").fetchone()[0]
            installed = c.execute("SELECT COUNT(*) FROM posts WHERE installed_path IS NOT NULL").fetchone()[0]
            latest = c.execute("SELECT MAX(created) FROM posts").fetchone()[0] or 0
            cats = c.execute("SELECT category, COUNT(*) FROM posts GROUP BY category").fetchall()
            totalsize = c.execute("SELECT COALESCE(SUM(file_size),0) FROM posts").fetchone()[0]
        out = {"posts": posts, "linked_posts": linked, "vehicles": vehicles, "vehicles_with_posts": vehicles_with,
               "vehicles_crawled": crawled, "favorites": favorites, "installed": installed, "latest_post": latest,
               "categories": {k or "none": n for k, n in cats}, "archives_bytes": totalsize}
        self._stats_cache = (time.monotonic(), out)
        return dict(out)


def is_explicit(tags: list[str], vehicle_id: str) -> bool:
    """True when a hashtag names this exact vehicle model (not just a generic tag)."""
    model = vehicle_id.split("_", 1)[-1].replace("_", "").lower()
    if len(model) < 3:
        return False
    for t in tags:
        tt = t.replace("_", "").lower()
        if len(tt) < 3:
            continue
        if tt in model or model in tt:
            return True
    return False


def row_to_dict(r: sqlite3.Row) -> dict[str, Any]:
    d = dict(r)
    for c in JSON_COLS:
        try:
            d[c] = json.loads(d[c]) if d.get(c) else []
        except Exception:  # noqa: BLE001
            d[c] = []
    d["explicit"] = int(d.get("explicit") or 0)
    d["installed"] = bool(d.get("installed_path"))
    return d
