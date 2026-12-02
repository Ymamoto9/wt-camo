"""Turn raw WT Live post objects into clean, indexed records.

* description HTML is sanitized (only a small tag whitelist, images only from
  Gaijin's CDN hosts, links decoded from the /away/?enc= redirector)
* a title is derived from the first meaningful text line (WT Live camo posts
  have no separate title field)
* hashtags, category (historical / semi-historical / fictional / anime / esports),
  texture resolution and the franchise reference are extracted from text + tags
"""
from __future__ import annotations

import base64
import html
import re
from html.parser import HTMLParser
from typing import Any
from urllib.parse import parse_qs, unquote, urlsplit

ALLOWED_TAGS = {
    "p", "br", "b", "i", "u", "s", "strong", "em", "a", "img", "span", "div",
    "ul", "ol", "li", "h1", "h2", "h3", "h4", "h5", "h6", "blockquote", "code",
    "pre", "hr", "table", "thead", "tbody", "tr", "td", "th", "small", "sub", "sup",
}
VOID_TAGS = {"br", "img", "hr"}
SKIP_TAGS = {"script", "style", "iframe", "object", "embed", "form", "input",
             "button", "video", "audio", "source", "svg", "noscript", "link", "meta"}
IMG_HOSTS = ("cdn-live.warthunder.com", "images-live.warthunder.com",
             "thumbs-live.warthunder.com", "static.encyclopedia.warthunder.com")
WT = "https://live.warthunder.com"

HASHTAG_RE = re.compile(r'WTL-Embed-Hashtag"[^>]*>([^<]+)<')
PLAIN_TAG_RE = re.compile(r"(?<![\w&])#(\w{2,40})", re.UNICODE)
URL_IN_TEXT_RE = re.compile(r"https?://\S+")

FRANCHISES: list[tuple[str, str]] = [
    ("azur", "Azur Lane"),
    ("azurlane", "Azur Lane"),
    ("blue_archive", "Blue Archive"),
    ("bluearchive", "Blue Archive"),
    ("girls_und_panzer", "Girls und Panzer"),
    ("girlsundpanzer", "Girls und Panzer"),
    ("gup", "Girls und Panzer"),
    ("kancolle", "Kantai Collection"),
    ("kantai", "Kantai Collection"),
    ("honkai", "Honkai"),
    ("wuthering", "Wuthering Waves"),
    ("wuwa", "Wuthering Waves"),
    ("arknights", "Arknights"),
    ("endfield", "Arknights: Endfield"),
    ("umamusume", "Umamusume"),
    ("hololive", "Hololive"),
    ("vtuber", "VTuber"),
    ("genshin", "Genshin Impact"),
    ("star_rail", "Honkai: Star Rail"),
    ("bang_dream", "BanG Dream!"),
    ("bandori", "BanG Dream!"),
    ("project_sekai", "Project Sekai"),
    ("d4dj", "D4DJ"),
    ("love_live", "Love Live!"),
    ("lovelive", "Love Live!"),
    ("idolmaster", "The Idolmaster"),
    ("neptunia", "Neptunia"),
    ("fate_grand", "Fate/Grand Order"),
    ("fgo", "Fate/Grand Order"),
    ("re_zero", "Re:Zero"),
    ("re:zero", "Re:Zero"),
    ("konosuba", "KonoSuba"),
    ("kono_suba", "KonoSuba"),
    ("date_a_live", "Date A Live"),
    ("to_love_ru", "To Love-Ru"),
    ("dxd", "High School DxD"),
    ("evangelion", "Evangelion"),
    ("gundam", "Gundam"),
    ("macross", "Macross"),
    ("code_geass", "Code Geass"),
    ("steins_gate", "Steins;Gate"),
    ("bocchi", "Bocchi the Rock!"),
    ("mygo", "MyGO!!!!!"),
    ("yuru_yuri", "Yuru Yuri"),
    ("yurucamp", "Laid-Back Camp"),
    ("dress_up_darling", "My Dress-Up Darling"),
    ("sonico", "Super Sonico"),
    ("girls_frontline", "Girls' Frontline"),
    ("nikke", "Goddess of Victory: Nikke"),
    ("zenless", "Zenless Zone Zero"),
    ("touhou", "Touhou"),
    ("vocaloid", "Vocaloid"),
    ("miku", "Hatsune Miku"),
    ("kaguya", "Kaguya-sama"),
    ("oregairu", "My Teen Romantic Comedy"),
    ("senran", "Senran Kagura"),
    ("fire_emblem", "Fire Emblem"),
    ("strike_witches", "Strike Witches"),
    ("luminous_witches", "Luminous Witches"),
    ("brave_witches", "Brave Witches"),
    ("frame_arms", "Frame Arms Girl"),
    ("sailor_moon", "Sailor Moon"),
    ("madoka", "Puella Magi Madoka Magica"),
    ("lwa", "Little Witch Academia"),
    ("frieren", "Frieren"),
    ("sword_art", "Sword Art Online"),
    ("sao", "Sword Art Online"),
    ("mushoku", "Mushoku Tensei"),
    ("shield_hero", "The Rising of the Shield Hero"),
    ("naruto", "Naruto"),
    ("one_piece", "One Piece"),
    ("bleach", "Bleach"),
    ("jujutsu", "Jujutsu Kaisen"),
    ("demon_slayer", "Demon Slayer"),
    ("kimetsu", "Demon Slayer"),
    ("chainsaw_man", "Chainsaw Man"),
    ("spy_x_family", "SPY×FAMILY"),
    ("dragon_ball", "Dragon Ball"),
    ("attack_on_titan", "Attack on Titan"),
    ("fma", "Fullmetal Alchemist"),
    ("death_note", "Death Note"),
    ("cowboy_bebop", "Cowboy Bebop"),
    ("trigun", "Trigun"),
    ("black_lagoon", "Black Lagoon"),
    ("jojo", "JoJo's Bizarre Adventure"),
    ("persona", "Persona"),
    ("danganronpa", "Danganronpa"),
    ("ace_attorney", "Ace Attorney"),
    ("fumo", "Fumo"),
    ("zelda", "The Legend of Zelda"),
    ("mario", "Super Mario"),
    ("pokemon", "Pokémon"),
    ("metroid", "Metroid"),
    ("kirby", "Kirby"),
    ("splatoon", "Splatoon"),
    ("animal_crossing", "Animal Crossing"),
    ("sonic", "Sonic"),
    ("mega_man", "Mega Man"),
    ("street_fighter", "Street Fighter"),
    ("king_of_fighters", "The King of Fighters"),
    ("tekken", "Tekken"),
    ("mortal_kombat", "Mortal Kombat"),
    ("dark_souls", "Dark Souls"),
    ("elden_ring", "Elden Ring"),
    ("bloodborne", "Bloodborne"),
    ("sekiro", "Sekiro"),
    ("cyberpunk", "Cyberpunk 2077"),
    ("witcher", "The Witcher"),
    ("fallout", "Fallout"),
    ("skyrim", "Skyrim"),
    ("halo", "Halo"),
    ("warframe", "Warframe"),
    ("mass_effect", "Mass Effect"),
    ("dead_space", "Dead Space"),
    ("doom", "DOOM"),
    ("wolfenstein", "Wolfenstein"),
    ("half_life", "Half-Life"),
    ("tf2", "Team Fortress 2"),
    ("team_fortress", "Team Fortress 2"),
    ("overwatch", "Overwatch"),
    ("valorant", "Valorant"),
    ("cs2", "Counter-Strike"),
    ("counter_strike", "Counter-Strike"),
    ("rainbow_six", "Rainbow Six"),
    ("call_of_duty", "Call of Duty"),
    ("helldivers", "Helldivers"),
    ("warhammer", "Warhammer 40,000"),
    ("star_wars", "Star Wars"),
    ("starwars", "Star Wars"),
    ("star_trek", "Star Trek"),
    ("alien", "Alien"),
    ("predator_", "Predator"),
    ("robocop", "RoboCop"),
    ("mad_max", "Mad Max"),
    ("jurassic", "Jurassic Park"),
    ("godzilla", "Godzilla"),
    ("ghostbusters", "Ghostbusters"),
    ("back_to_the_future", "Back to the Future"),
    ("knight_rider", "Knight Rider"),
    ("a_team", "The A-Team"),
    ("top_gun", "Top Gun"),
    ("initial_d", "Initial D"),
    ("mlp", "My Little Pony"),
    ("my_little_pony", "My Little Pony"),
    ("transformers", "Transformers"),
    ("avatar_", "Avatar"),
    ("korra", "The Legend of Korra"),
    ("samurai_jack", "Samurai Jack"),
    ("adventure_time", "Adventure Time"),
    ("rick_and_morty", "Rick and Morty"),
    ("simpsons", "The Simpsons"),
    ("futurama", "Futurama"),
    ("family_guy", "Family Guy"),
    ("south_park", "South Park"),
    ("spongebob", "SpongeBob"),
    ("looney_tunes", "Looney Tunes"),
    ("tom_and_jerry", "Tom and Jerry"),
    ("pixar", "Pixar"),
    ("shrek", "Shrek"),
    ("kung_fu_panda", "Kung Fu Panda"),
    ("how_to_train", "How to Train Your Dragon"),
    ("ultraman", "Ultraman"),
    ("kamen_rider", "Kamen Rider"),
    ("precure", "Pretty Cure"),
    ("cardcaptor", "Cardcaptor Sakura"),
    ("jack_o_lantern", "Jack-o'-Lantern"),
]
# franchises that are NOT anime (for category purposes)
NON_ANIME_FRANCHISES = {
    "zelda", "mario", "pokemon", "metroid", "kirby", "splatoon", "animal_crossing", "sonic", "mega_man", "street_fighter", "king_of_fighters", "tekken", "mortal_kombat", "dark_souls", "elden_ring", "bloodborne", "sekiro", "cyberpunk", "witcher", "fallout", "skyrim", "halo", "warframe", "mass_effect", "dead_space", "doom", "wolfenstein", "half_life", "tf2", "team_fortress", "overwatch", "valorant", "cs2", "counter_strike", "rainbow_six", "call_of_duty", "helldivers", "warhammer", "star_wars", "starwars", "star_trek", "alien", "predator_", "robocop", "mad_max", "jurassic", "godzilla", "ghostbusters", "back_to_the_future", "knight_rider", "a_team", "top_gun", "initial_d", "mlp", "my_little_pony", "transformers", "avatar_", "korra", "samurai_jack", "adventure_time", "rick_and_morty", "simpsons", "futurama", "family_guy", "south_park", "spongebob", "looney_tunes", "tom_and_jerry", "pixar", "shrek", "kung_fu_panda", "how_to_train", "ultraman", "kamen_rider", "jack_o_lantern",
}

ANIME_WORDS = re.compile(
    r"\banime\b|\banime[\s_-]?skin\b|\bwaifu\b|\bmanga\b|\bneco[\s_-]?mancy\b|\bcute girls\b", re.I)
ESPORTS_WORDS = re.compile(r"\be[\s_-]?sports?\b|\bwt[\s_-]?esports?\b|championship series|\bwcs\b", re.I)
SEMI_WORDS = re.compile(r"semi[\s_-]?hist|\bsemi\b.*\bhistor", re.I)
HIST_WORDS = re.compile(r"\bhistorical\b|\bhist\.?\b|hist[\s_-]?skin|historically|real (?:unit|tank|aircraft|plane)",
                        re.I)
FICTION_WORDS = re.compile(r"\bfictional\b|\bfiction\b|\bwhat[\s-]?if\b|non[\s_-]?histor", re.I)
RES_RE = re.compile(r"\b(1|2|4|8|16)\s?k\b(?!\s*(?:m|km|ph|notch))", re.I)
DDS_RE = re.compile(r"\bdds\b|\bdxt\d\b|\bbc[357]\b|\b uncompressed\b|\bpbr\b", re.I)


# --------------------------------------------------------------------------- HTML
def _clean_href(href: str | None) -> str | None:
    if not href:
        return None
    href = html.unescape(href.strip())
    if href.startswith("//"):
        href = "https:" + href
    elif href.startswith("/"):
        href = WT + href
    parts = urlsplit(href)
    if parts.scheme not in ("http", "https"):
        return None
    # WT Live link redirector: /away/?enc=1&to=<base64 url>
    if parts.netloc.endswith("warthunder.com") and parts.path.startswith("/away/"):
        to = parse_qs(parts.query).get("to", [""])[0]
        try:
            pad = "=" * (-len(to) % 4)
            inner = base64.urlsafe_b64decode(to + pad).decode("utf-8", "replace")
        except Exception:  # noqa: BLE001
            return None
        inner = inner if inner.startswith("http") else "https://" + inner.lstrip("/")
        return inner if urlsplit(inner).scheme in ("http", "https") else None
    return href


def _clean_img(src: str | None) -> str | None:
    if not src:
        return None
    src = html.unescape(src.strip())
    if src.startswith("//"):
        src = "https:" + src
    elif src.startswith("/"):
        src = "https://cdn-live.warthunder.com" + src
    parts = urlsplit(src)
    if parts.scheme != "https" or not parts.netloc.endswith(IMG_HOSTS):
        return None
    return src


class _Sanitizer(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.out: list[str] = []
        self.text: list[str] = []
        self.stack: list[str] = []
        self.skip: str | None = None

    def _emit(self, s: str) -> None:
        self.out.append(s)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if self.skip:
            return
        tag = tag.lower()
        if tag in SKIP_TAGS:
            self.skip = tag
            return
        if tag not in ALLOWED_TAGS:
            return
        d = {k.lower(): (v or "") for k, v in attrs}
        if tag == "a":
            href = _clean_href(d.get("href"))
            if not href:
                return
            self.out.append(f'<a href="{html.escape(href, quote=True)}" target="_blank" rel="noopener nofollow">')
            self.stack.append("a")
            return
        if tag == "img":
            src = _clean_img(d.get("src") or d.get("data-src"))
            if not src:
                return
            self.out.append(f'<img src="{html.escape(src, quote=True)}" loading="lazy" referrerpolicy="no-referrer">')
            return
        if tag in VOID_TAGS:
            self.out.append(f"<{tag}>")
            return
        self.out.append(f"<{tag}>")
        self.stack.append(tag)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() in VOID_TAGS:
            self.handle_starttag(tag, attrs)

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if self.skip:
            if tag == self.skip:
                self.skip = None
            return
        if tag in self.stack:
            while self.stack:
                t = self.stack.pop()
                self.out.append(f"</{t}>")
                if t == tag:
                    break

    def handle_data(self, data: str) -> None:
        if self.skip:
            return
        self.out.append(html.escape(data, quote=False))
        self.text.append(data)


def sanitize(description_html: str) -> tuple[str, str]:
    """Return (safe_html, plain_text)."""
    if not description_html:
        return "", ""
    s = _Sanitizer()
    try:
        s.feed(description_html)
        s.close()
    except Exception:  # noqa: BLE001
        plain = re.sub(r"<[^>]+>", " ", description_html)
        return f"<p>{html.escape(plain)}</p>", html.unescape(plain)
    while s.stack:
        s.out.append(f"</{s.stack.pop()}>")
    safe = "".join(s.out)
    text = html.unescape("".join(s.text))
    text = re.sub(r"[ \t\u00a0]+", " ", text)
    text = re.sub(r"\s*\n\s*", "\n", text)
    return safe, text.strip()


# --------------------------------------------------------------------------- fields
def image_variants(src: str | None) -> dict[str, str]:
    if not src:
        return {}
    out = {"lq": src, "mq": src, "full": src}
    m = re.match(r"^(https://cdn-live\.warthunder\.com/uploads/[0-9a-f/]+/[0-9a-f]+)_(lq|mq|hq)(/.+)$", src)
    if m:
        base, _, tail = m.groups()
        out = {"lq": f"{base}_lq{tail}", "mq": f"{base}_mq{tail}", "full": f"{base}{tail}"}
    return out


def extract_tags(description_html: str, text: str) -> list[str]:
    tags: list[str] = []
    seen: set[str] = set()
    for m in HASHTAG_RE.finditer(description_html or ""):
        t = html.unescape(m.group(1)).strip().lstrip("#").lower()
        if t and t not in seen:
            seen.add(t)
            tags.append(t)
    for m in PLAIN_TAG_RE.finditer(text or ""):
        t = m.group(1).lower()
        if t not in seen:
            seen.add(t)
            tags.append(t)
    return tags[:60]


def derive_title(text: str, file_name: str | None) -> str:
    candidates = [ln.strip() for ln in re.split(r"\n+", text or "")]
    for ln in candidates:
        ln = PLAIN_TAG_RE.sub("", ln)
        ln = URL_IN_TEXT_RE.sub("", ln)
        ln = re.sub(r"\s{2,}", " ", ln).strip(" \t-–—|:;，。、！？.,!")
        if len(ln) >= 3:
            return ln[:160]
    if file_name:
        stem = re.sub(r"\.(zip|rar|7z)$", "", file_name, flags=re.I)
        stem = re.sub(r"[_]+", " ", stem)
        return stem.strip()[:160]
    return "Без названия"


def detect_category(tags: list[str], text: str) -> tuple[str, str | None]:
    blob = " ".join(tags) + "\n" + (text or "")
    low = blob.lower()
    norm = re.sub(r"[\s\-]+", "_", low)
    franchise = None
    for key, name in FRANCHISES:
        if key in low or key in norm:
            franchise = name
            break
    anime = bool(ANIME_WORDS.search(blob)) or any(t in ("anime", "animeskin", "anime_skin", "waifu") for t in tags)
    if not anime and franchise and not any(k in norm for k in NON_ANIME_FRANCHISES) and _franchise_is_anime(franchise):
        anime = True
    if anime:
        return "anime", franchise
    if ESPORTS_WORDS.search(blob):
        return "esports", franchise
    if SEMI_WORDS.search(blob):
        return "semi_historical", franchise
    if HIST_WORDS.search(blob):
        return "historical", franchise
    if FICTION_WORDS.search(blob):
        return "fictional", franchise
    if franchise and not any(k in norm for k in ("vtuber", "hololive")):
        return "crossover", franchise
    return "", franchise


ANIME_FRANCHISE_NAMES = {
    "Ace Attorney", "Arknights", "Arknights: Endfield", "Attack on Titan", "Azur Lane", "BanG Dream!", "Black Lagoon", "Bleach", "Blue Archive", "Bocchi the Rock!", "Brave Witches", "Cardcaptor Sakura", "Chainsaw Man", "Code Geass", "Cowboy Bebop", "D4DJ", "Danganronpa", "Date A Live", "Death Note", "Demon Slayer", "Dragon Ball", "Evangelion", "Fate/Grand Order", "Fire Emblem", "Frame Arms Girl", "Frieren", "Fullmetal Alchemist", "Fumo", "Genshin Impact", "Girls und Panzer", "Girls' Frontline", "Goddess of Victory: Nikke", "Gundam", "Hatsune Miku", "High School DxD", "Hololive", "Honkai", "Honkai: Star Rail", "JoJo's Bizarre Adventure", "Jujutsu Kaisen", "Kaguya-sama", "Kantai Collection", "KonoSuba", "Laid-Back Camp", "Little Witch Academia", "Love Live!", "Luminous Witches", "Macross", "Mushoku Tensei", "My Dress-Up Darling", "My Teen Romantic Comedy", "MyGO!!!!!", "Naruto", "Neptunia", "One Piece", "Persona", "Pretty Cure", "Project Sekai", "Puella Magi Madoka Magica", "Re:Zero", "SPY×FAMILY", "Sailor Moon", "Senran Kagura", "Steins;Gate", "Strike Witches", "Super Sonico", "Sword Art Online", "The Idolmaster", "The Rising of the Shield Hero", "To Love-Ru", "Touhou", "Trigun", "Umamusume", "VTuber", "Vocaloid", "Wuthering Waves", "Yuru Yuri", "Zenless Zone Zero",
}


def _franchise_is_anime(name: str) -> bool:
    return name in ANIME_FRANCHISE_NAMES


def detect_resolution(text: str, tags: list[str]) -> str:
    blob = f"{text or ''} {' '.join(tags)}"
    found = {int(m.group(1)) for m in RES_RE.finditer(blob)}
    return f"{max(found)}K" if found else ""


PACK_RE = re.compile(r"(?<![#\w])(packs?|сборник\w*|набор\w*|bundle)(?![\w])", re.I)
TEMPLATE_RE = re.compile(r"^\s*(шаблон|template)s?(?![a-z])", re.I)


def detect_features(text: str, tags: list[str], pbr_ready: bool, file_name: str = "") -> list[str]:
    blob = f"{text or ''} {' '.join(tags)}"
    feats = []
    if DDS_RE.search(blob):
        feats.append("dds")
    if pbr_ready or re.search(r"pbr", blob, re.I):
        feats.append("pbr")
    if re.search(r"uncompressed", blob, re.I):
        feats.append("uncompressed")
    # a pack = several vehicles in one post (keyword in text/tags; archive names are always template_<id>.zip)
    if PACK_RE.search(blob):
        feats.append("pack")
    # a blank template rather than a finished camo: only when the post title starts with "template"/"шаблон"
    # (title = first line of the description, or the archive name when the description is empty)
    if TEMPLATE_RE.match(text or "") or (not (text or "").strip() and TEMPLATE_RE.match(file_name or "")):
        feats.append("template")
    return feats


def parse_post(p: dict[str, Any], file_url_override: str | None = None) -> dict[str, Any]:
    lang_group = int(p["lang_group"])
    created = int(p.get("created") or 0)
    author = p.get("author") or {}
    file = p.get("file") or {}
    images = []
    for im in p.get("images") or []:
        src = im.get("src")
        if not src:
            continue
        v = image_variants(src)
        images.append({
            "lq": v.get("lq"), "mq": v.get("mq"), "full": v.get("full"),
            "w": int(im.get("width") or 0), "h": int(im.get("height") or 0),
        })
    safe_html, text = sanitize(p.get("description") or "")
    tags = extract_tags(p.get("description") or "", text)
    file_name = file.get("name") or ""
    title = derive_title(text, file_name)
    category, franchise = detect_category(tags, text)
    pbr_ready = bool(p.get("pbr_ready"))
    return {
        "lang_group": lang_group,
        "post_id": int(p.get("id") or 0),
        "language": p.get("language") or "en",
        "type": p.get("type") or "",
        "created": created,
        "author_id": int(author.get("id") or 0),
        "author": str(author.get("nickname") or "").strip(),   # WT Live returns a bare id for deleted accounts
        "avatar": _clean_img(author.get("avatar")) or "",
        "likes": int(p.get("likes") or 0),
        "downloads": int(p.get("downloads") or 0),
        "comments": int(p.get("comments") or 0),
        "views": int(p.get("views") or 0),
        "title": title,
        "description_html": safe_html,
        "description_text": text[:6000],
        "tags": tags,
        "images": images,
        "file_name": file_name,
        "file_link": file.get("link") or file_url_override or "",
        "file_size": int(file.get("size") or 0),
        "file_type": file.get("type") or "",
        "pbr_ready": 1 if pbr_ready else 0,
        "market_suitable": 1 if p.get("isMarketSuitable") else 0,
        "category": category,
        "franchise": franchise or "",
        "resolution": detect_resolution(text, tags),
        "features": detect_features(text, tags, pbr_ready, file_name),
        "wt_url": f"{WT}/post/{lang_group}/en/",
    }
