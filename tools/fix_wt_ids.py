"""Fill `wt_id` in data/vehicles.json for vehicles WT Live's feed filter does not resolve.

Why: the wiki collection pages expose unit ids lower-cased (data-ulist-id), but WT Live's
`vehicle=` filter is a case-sensitive exact match against its own vehicle table
(`germ_flakpz_i_gepard` -> 0 posts, `germ_flakpz_I_Gepard` -> 25).  WT Live's spelling is
mostly the in-game unit id (Roman numerals / letter-digits upper-cased), but it was typed by
humans over the years, so it is found by probing case variants against WT Live itself.
Aviation ids are wiki slugs; WT Live knows some of them without the trailing `_<qualifier>`.
The icon CDN is case-sensitive the other way round, so the catalog `id` stays lower-case and
the WT Live spelling lives in a separate `wt_id` field (sync_catalog() stores it, the crawler
uses it).

Run after tools/build_catalog.py (needs the DB: a vehicle is "unresolved" when it has no
linked posts).  Probes only unresolved vehicles, writes `wt_id` back into vehicles.json after
every hit.  Safe to re-run; 5 workers, ~1-3 s per candidate.

    .venv\\Scripts\\python.exe tools\\fix_wt_ids.py
"""
from __future__ import annotations

import itertools
import json
import re
import sqlite3
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
CATALOG = ROOT / "data" / "vehicles.json"
DB = ROOT / "data" / "wtlive.db"
WORKERS = 5

BASE = "https://live.warthunder.com"
HEADERS = {
    "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                   "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"),
    "X-Requested-With": "XMLHttpRequest",
    "Referer": BASE + "/feed/camouflages/",
    "Origin": BASE,
    "Accept": "application/json, text/javascript, */*; q=0.01",
    "Accept-Language": "en",
}
ROMAN = {"i", "ii", "iii", "iv", "v", "vi", "vii", "viii", "ix", "x"}


def feed_count(client: httpx.Client, vehicle: str) -> int:
    data = {"content": "camouflage", "sort": "date", "user": "", "period": "", "searchString": "",
            "page": 0, "featured": "false", "subtype": "all", "vehicle": vehicle}
    for _ in range(3):
        try:
            lst = (client.post(BASE + "/api/feed/get_regular/", data=data).json().get("data") or {}).get("list") or []
            return len(lst)
        except Exception as e:  # noqa: BLE001
            print(f"   retry ({e})", flush=True)
            time.sleep(2)
    return -1


def candidates(vid: str, group: str, budget: int = 40) -> list[str]:
    """Candidate WT Live spellings, fewest changed tokens first."""
    tail = vid.split("_", 1)[-1]
    if group == "aviation" or "-" in tail:
        outs: list[str] = []
        if "_" in vid:
            outs.append(vid.split("_")[0])        # bf-109e-3_tl          -> bf-109e-3
            outs.append(vid.rsplit("_", 1)[0])    # mig-15bis_nr23_china   -> mig-15bis_nr23
        outs.append(vid.replace("-", "_"))
        return [s for s in dict.fromkeys(outs) if s != vid]
    toks = vid.split("_")
    nation, tail = toks[0], toks[1:]
    if len(tail) > 7:
        return []
    options = []
    for t in tail:
        if t in ROMAN:
            options.append([t.upper()])
        elif re.fullmatch(r"[a-z]", t) or re.fullmatch(r"[a-z]\d+", t):
            options.append([t.upper(), t])
        else:
            options.append([t, t[:1].upper() + t[1:]])
    scored = []
    for combo in itertools.product(*options):
        s = "_".join([nation] + list(combo))
        if s != vid:
            scored.append((sum(1 for a, b in zip(combo, tail) if a != b), s))
    scored.sort()
    return [s for _, s in scored[:budget]]


def main() -> int:
    vehicles = json.loads(CATALOG.read_text(encoding="utf-8"))
    by_id = {v["id"]: v for v in vehicles}
    conn = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
    unresolved = {r[0]: r[1] for r in conn.execute(
        "SELECT v.id, v.grp FROM vehicles v WHERE NOT EXISTS(SELECT 1 FROM post_vehicles pv WHERE pv.vehicle_id=v.id)")}
    todo = [v for v in vehicles if v["id"] in unresolved and not v.get("wt_id")]
    print(f"catalog: {len(vehicles)} vehicles, unresolved in DB: {len(unresolved)}, to probe: {len(todo)}")
    lock = threading.Lock()
    hits = [0]
    t0 = time.time()

    def probe(v: dict) -> tuple[str, str | None]:
        with httpx.Client(headers=HEADERS, timeout=60, follow_redirects=True) as client:
            for cand in candidates(v["id"], unresolved[v["id"]]):
                if feed_count(client, cand) > 0:
                    return v["id"], cand
                time.sleep(0.2)
        return v["id"], None

    with ThreadPoolExecutor(max_workers=WORKERS) as ex:
        for i, fut in enumerate(as_completed([ex.submit(probe, v) for v in todo]), 1):
            vid, wt_id = fut.result()
            if wt_id:
                with lock:
                    hits[0] += 1
                    by_id[vid]["wt_id"] = wt_id
                    CATALOG.write_text(json.dumps(vehicles, ensure_ascii=False, indent=1), encoding="utf-8")
            print(f"[{i}/{len(todo)}] {vid:44s} -> {wt_id or '(still 0)'}   ({time.time() - t0:.0f}s)", flush=True)
    print(f"done: wt_id set for {hits[0]} vehicles; restart WT Camo to apply, then re-crawl them "
          f"(Индексация -> «Все страницы», or simply open each vehicle)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
