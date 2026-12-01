"""Build data/vehicles.json from the War Thunder wiki "game roles" collection pages.

Source pages (EN + RU) list every vehicle with its in-game unit id, display name,
role, country and rank.  The unit id is exactly what WT Live expects in the
`vehicle=` filter of its feed API.
"""
import html
import json
import re
import sys
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "data" / "vehicles.json"

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")

ROLE_GROUPS = {
    # ground
    "light_tank": "ground", "medium_tank": "ground", "heavy_tank": "ground",
    "tank_destroyer": "ground", "missile_tank": "ground", "spaa": "ground",
    # aviation
    "fighter": "aviation", "jet_fighter": "aviation", "naval_aircraft": "aviation",
    "torpedo": "aviation", "assault": "aviation", "bomber": "aviation",
    "dive_bomber": "aviation", "frontline_bomber": "aviation", "light_bomber": "aviation",
    "aa_fighter": "aviation", "longrange_bomber": "aviation", "hydroplane": "aviation",
    "jet_bomber": "aviation", "interceptor": "aviation", "strike_ucav": "aviation",
    # helicopters
    "utility_helicopter": "helicopter", "attack_helicopter": "helicopter",
    # naval
    "boat": "naval", "torpedo_boat": "naval", "gun_boat": "naval", "frigate": "naval",
    "heavy_boat": "naval", "submarine_chaser": "naval", "heavy_gun_boat": "naval",
    "destroyer": "naval", "light_cruiser": "naval", "battleship": "naval",
    "heavy_cruiser": "naval", "battlecruiser": "naval", "torpedo_gun_boat": "naval",
    "barge": "naval", "naval_aa_ferry": "naval", "naval_ferry_barge": "naval",
    "minelayer": "naval", "armored_boat": "naval",
    "squadron": "other",
}

NATIONS = {
    "ussr": {"en": "USSR", "ru": "СССР"},
    "germany": {"en": "Germany", "ru": "Германия"},
    "usa": {"en": "USA", "ru": "США"},
    "britain": {"en": "Britain", "ru": "Великобритания"},
    "japan": {"en": "Japan", "ru": "Япония"},
    "china": {"en": "China", "ru": "Китай"},
    "italy": {"en": "Italy", "ru": "Италия"},
    "france": {"en": "France", "ru": "Франция"},
    "sweden": {"en": "Sweden", "ru": "Швеция"},
    "israel": {"en": "Israel", "ru": "Израиль"},
}

ROW_RE = re.compile(
    r'<tr class="wt-ulist_unit[^"]*" data-ulist-id="(?P<id>[^"]+)">(.*?)</tr>', re.S)


def parse_rows(page_html: str):
    rows = {}
    for m in ROW_RE.finditer(page_html):
        uid, body = m.group("id"), m.group(2)
        name_m = re.search(r'<td class="wt-ulist_unit-name">.*?<a href="[^"]+">(.*?)</a>', body, re.S)
        name = html.unescape(re.sub(r"<[^>]+>", "", name_m.group(1))).strip() if name_m else ""
        role_m = re.search(r'<span class="ms-1">(.*?)</span>', body, re.S)
        role = html.unescape(role_m.group(1)).strip() if role_m else ""
        country_m = re.search(r'wt-ulist_unit-country" data-value="([^"]+)"', body)
        country = country_m.group(1) if country_m else ""
        rank_m = re.findall(r'data-value="([^"]*)"', body)
        rank = rank_m[-1] if len(rank_m) >= 2 else ""
        rows[uid] = {"name": name, "role": role, "country": country, "rank": rank}
    return rows


def role_slugs(client: httpx.Client) -> list[str]:
    x = client.get("https://wiki.warthunder.com/sitemap-collections.xml").text
    slugs = re.findall(r"<loc>https://wiki\.warthunder\.com/collections/(game_roles/[^<]+)</loc>", x)
    slugs = [s for s in slugs if s != "game_roles"]
    return sorted(slugs)


def fetch_lang(client: httpx.Client, host: str, slugs: list[str]) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for s in slugs:
        role = s.split("/", 1)[1]
        url = f"https://{host}/collections/{s}"
        for attempt in range(3):
            try:
                r = client.get(url)
                r.raise_for_status()
                break
            except Exception as e:  # noqa: BLE001
                print(f"  retry {url}: {e}", file=sys.stderr)
                time.sleep(2)
        else:
            continue
        rows = parse_rows(r.text)
        if not rows:
            print(f"  WARN no rows parsed on {url}", file=sys.stderr)
        for uid, info in rows.items():
            rec = out.setdefault(uid, {"id": uid, "group": ROLE_GROUPS.get(role, "other"),
                                       "role_slug": role})
            rec.update(info)
        print(f"{host} {role}: {len(rows)}")
        time.sleep(0.3)
    return out


def main() -> None:
    with httpx.Client(headers={"User-Agent": UA}, timeout=40, follow_redirects=True) as client:
        slugs = role_slugs(client)
        print("role pages:", len(slugs))
        en = fetch_lang(client, "wiki.warthunder.com", slugs)
        ru = fetch_lang(client, "wiki-ru.warthunder.com", slugs)

    vehicles = []
    for uid, e in en.items():
        r = ru.get(uid, {})
        country = e.get("country") or r.get("country") or ""
        nat = NATIONS.get(country, {"en": country or "?", "ru": country or "?"})
        vehicles.append({
            "id": uid,
            "name": e.get("name") or r.get("name") or uid,
            "name_ru": r.get("name") or e.get("name") or uid,
            "group": e["group"],
            "role": e.get("role") or r.get("role"),
            "role_ru": r.get("role") or e.get("role"),
            "nation": nat["en"],
            "nation_ru": nat["ru"],
            "rank": e.get("rank") or r.get("rank"),
            "icon": f"https://static.encyclopedia.warthunder.com/icons/{uid}_ico.svg",
        })
    vehicles.sort(key=lambda v: (v["group"], v["nation"], v["name"].lower()))
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(vehicles, ensure_ascii=False, indent=1), encoding="utf-8")
    groups = {g: sum(1 for v in vehicles if v["group"] == g) for g in {v["group"] for v in vehicles}}
    nations = {}
    for v in vehicles:
        nations[v["nation"]] = nations.get(v["nation"], 0) + 1
    print(f"saved {len(vehicles)} vehicles -> {OUT}")
    print("groups:", groups)
    print("nations:", nations)
    missing_ru = sum(1 for v in vehicles if v["name_ru"] == v["name"])
    print("without ru name:", missing_ru)


if __name__ == "__main__":
    main()
