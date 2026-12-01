"""Runtime configuration + auto-detection of the War Thunder UserSkins folder."""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = ROOT / "data"
DB_PATH = DATA_DIR / "wtlive.db"
CATALOG_PATH = DATA_DIR / "vehicles.json"
CONFIG_PATH = ROOT / "config.json"
STATIC_DIR = ROOT / "static"

DEFAULTS: dict = {
    "host": "127.0.0.1",
    "port": 8791,
    "open_browser": True,
    "game_skins_dir": None,        # None -> auto-detect (Steam)
    "downloads_dir": None,         # None -> <Downloads>/WT camo
    "universal_threshold": 4,      # post linked to >= N vehicles is "universal"
    "request_interval": 0.2,       # seconds between WT Live requests (global rate limit)
    "workers": 6,                   # parallel WT Live requests (latency-bound, not bandwidth)
    "max_pages_per_vehicle": 80,   # 25 posts per page -> 2000 posts per vehicle cap
    "vehicle_refresh_hours": 6,    # re-query WT Live for a vehicle when opened after N hours
    "cover_quality": "lq",         # lq | mq
    "backup_file": None,           # None -> <Documents>/WT Camo/installed_skins.txt
}


def load_config() -> dict:
    cfg = dict(DEFAULTS)
    if CONFIG_PATH.exists():
        try:
            user = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
            if isinstance(user, dict):
                cfg.update({k: v for k, v in user.items() if k in DEFAULTS})
        except Exception:  # noqa: BLE001
            pass
    return cfg


def save_config(cfg: dict) -> dict:
    CONFIG_PATH.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    return cfg


def steam_library_paths() -> list[Path]:
    paths: list[Path] = []
    vdf = Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "Steam" / "steamapps" / "libraryfolders.vdf"
    if not vdf.exists():
        return paths
    try:
        text = vdf.read_text(encoding="utf-8", errors="replace")
    except Exception:  # noqa: BLE001
        return paths
    for m in re.finditer(r'"path"\s+"([^"]+)"', text):
        p = Path(m.group(1).replace("\\\\", "\\"))
        if (p / "steamapps").exists():
            paths.append(p)
    return paths


def find_steam_wt_skins_dir() -> Path | None:
    """Steam War Thunder (appid 236390): <library>/steamapps/common/War Thunder/UserSkins"""
    for lib in steam_library_paths():
        common = lib / "steamapps" / "common"
        for name in ("War Thunder", "WarThunder"):
            cand = common / name / "UserSkins"
            if cand.is_dir() and (common / name / "launcher.exe").exists():
                return cand
    return None


def resolve_skins_dir(cfg: dict) -> Path | None:
    val = cfg.get("game_skins_dir")
    if val:
        p = Path(val)
        return p if p.is_dir() else None
    return find_steam_wt_skins_dir()


def resolve_downloads_dir(cfg: dict) -> Path:
    val = cfg.get("downloads_dir")
    if val:
        p = Path(val)
    else:
        dl = Path(os.environ.get("USERPROFILE", str(Path.home()))) / "Downloads"
        p = dl / "WT camo"
    p.mkdir(parents=True, exist_ok=True)
    return p
