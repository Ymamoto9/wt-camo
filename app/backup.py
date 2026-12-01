"""Text backup of installed/favorite skins in the user's Documents folder.

The file is plain text on purpose: it survives Windows/game reinstalls, can be
edited by hand (delete a line = don't restore that skin) and is rewritten after
every install/uninstall/favorite change made through the UI.

Format (UTF-8, "|" separated, '#' = comment, INI-like section headers):

    [installed]
    <lang_group> | <title> | <author> | <vehicle ids, comma sep> | <UserSkins folder(s)>
    [favorites]
    <lang_group> | <title> | <author>
"""
from __future__ import annotations

import ctypes
import logging
import os
import re
import time
from pathlib import Path
from typing import Any

log = logging.getLogger("wtlive.backup")

HEADER = """# WT Camo — список установленных скинов (резервная копия)
# Файл обновляется автоматически, когда вы устанавливаете или удаляете скин через WT Camo.
# После переустановки Windows или игры: WT Camo → Настройки → «Установить всё из файла».
# Не нужно восстанавливать какой-то скин — просто удалите его строку.
# Страничка поста: https://live.warthunder.com/post/<id>/en/
#
# Формат: id поста | название | автор | техника | папка в UserSkins
"""

_ID_RE = re.compile(r"^\s*(\d{3,})\s*(?:\||$)")


def documents_dir() -> Path:
    """Real 'Documents' folder (handles OneDrive redirection), with a fallback."""
    try:
        buf = ctypes.create_unicode_buffer(260)
        # CSIDL_PERSONAL = 0x0005
        if ctypes.windll.shell32.SHGetFolderPathW(None, 0x0005, None, 0, buf) == 0 and buf.value:
            return Path(buf.value)
    except Exception:  # noqa: BLE001
        pass
    return Path.home() / "Documents"


def resolve_backup_file(cfg: dict[str, Any]) -> Path:
    v = cfg.get("backup_file")
    if v:
        p = Path(str(v)).expanduser()
        if not p.is_absolute():
            p = documents_dir() / p
        if p.suffix.lower() not in (".txt", ".list"):
            p = p / "installed_skins.txt" if not p.suffix else p.with_suffix(".txt")
        return p
    return documents_dir() / "WT Camo" / "installed_skins.txt"


def _clean(s: Any) -> str:
    return re.sub(r"\s+", " ", str(s or "")).replace("|", "/").strip()


def write_backup(conn, path: Path) -> dict[str, int]:
    """Rewrite the file from the DB. Atomic (tmp + replace)."""
    installed = conn.execute(
        "SELECT p.lang_group, p.title, p.author, p.installed_path, p.installed_at FROM posts p "
        "WHERE p.installed_path IS NOT NULL ORDER BY p.installed_at DESC, p.lang_group DESC"
    ).fetchall()
    favorites = conn.execute(
        "SELECT p.lang_group, p.title, p.author FROM posts p WHERE p.favorite = 1 ORDER BY p.lang_group DESC"
    ).fetchall()
    lines = [HEADER.rstrip("\n"), ""]
    if installed:
        lines.append("[installed]")
        for r in installed:
            vids = [x[0] for x in conn.execute(
                "SELECT vehicle_id FROM post_vehicles WHERE lang_group=? ORDER BY explicit DESC, vehicle_id",
                (r["lang_group"],)).fetchall()]
            lines.append(" | ".join([
                str(r["lang_group"]), _clean(r["title"]) or "(без названия)", _clean(r["author"]) or "-",
                ", ".join(vids[:12]) + ("…" if len(vids) > 12 else ""), _clean(r["installed_path"]),
            ]))
        lines.append("")
    else:
        lines += ["[installed]", "# (пока ничего не установлено)", ""]
    lines.append("[favorites]")
    for r in favorites:
        lines.append(" | ".join([str(r["lang_group"]), _clean(r["title"]) or "(без названия)", _clean(r["author"]) or "-"]))
    lines.append("")
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text("\n".join(lines), encoding="utf-8")
    os.replace(tmp, path)
    return {"installed": len(installed), "favorites": len(favorites)}


def read_backup(path: Path) -> dict[str, Any]:
    """Parse the file. Tolerant: unknown lines are ignored, no section header = installed."""
    out: dict[str, Any] = {"path": str(path), "exists": path.exists(), "mtime": None,
                           "installed": [], "favorites": [], "skipped_lines": 0}
    if not path.exists():
        return out
    out["mtime"] = int(path.stat().st_mtime)
    text = path.read_text(encoding="utf-8-sig", errors="replace")
    section = "installed"
    seen: set[int] = set()
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("[") and line.endswith("]"):
            name = line[1:-1].strip().lower()
            section = "favorites" if name.startswith("fav") or "избран" in name else "installed"
            continue
        m = _ID_RE.match(line)
        if not m:
            out["skipped_lines"] += 1
            continue
        lg = int(m.group(1))
        parts = [x.strip() for x in line.split("|")]
        title = parts[1] if len(parts) > 1 else ""
        author = parts[2] if len(parts) > 2 else ""
        if lg in seen:
            continue
        seen.add(lg)
        out[section].append({"lang_group": lg, "title": title, "author": author})
    return out


def describe(path: Path) -> dict[str, Any]:
    d = read_backup(path)
    d["installed_count"] = len(d["installed"])
    d["favorites_count"] = len(d["favorites"])
    return d


class RestoreJob:
    """Background 'install everything from the file' job with progress for the UI."""

    def __init__(self) -> None:
        self.status: dict[str, Any] = {"running": False, "total": 0, "done": 0, "installed": 0, "skipped": 0,
                                       "failed": 0, "current": None, "log": [], "finished_at": None,
                                       "started_at": None, "stop": False}

    def reset(self, total: int) -> None:
        self.status = {"running": True, "total": total, "done": 0, "installed": 0, "skipped": 0, "failed": 0,
                       "current": None, "log": [], "finished_at": None, "started_at": int(time.time()), "stop": False}

    def add(self, kind: str, lg: int, title: str, msg: str = "") -> None:
        st = self.status
        st["done"] += 1
        st[kind] = st.get(kind, 0) + 1
        line = f"{st['done']}/{st['total']} · " + {"installed": "установлено", "skipped": "пропущено",
                                                 "failed": "ошибка", "favorite": "в избранное"}.get(kind, kind) + f": {title}"
        if msg:
            line += f" — {msg}"
        st["log"].append(line)
        st["log"] = st["log"][-60:]
        st["current"] = None

    def current(self, title: str) -> None:
        self.status["current"] = title
