#!/usr/bin/env python3
"""Erzeugt playlist.m3u (Kurdisch, Tuerkisch, Deutsch) aus iptv-org + extra.m3u.

- holt die Sprachlisten von iptv-org
- prueft jeden Stream (Playlist + erstes Segment)
- entfernt tote Streams erst nach 2 Fehlschlaegen in Folge (state.json)
- laesst die alte playlist.m3u unveraendert, wenn die neue unplausibel klein ist
Nur Python-Standardbibliothek.
"""
import json
import os
import re
import sys
import time
import unicodedata
import urllib.request
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "playlist.m3u")
STATE = os.path.join(HERE, "state.json")
STATUS = os.path.join(HERE, "STATUS.md")
EXTRA = os.path.join(HERE, "extra.m3u")
WISHLIST = os.path.join(HERE, "wishlist.json")

IPTV = "https://iptv-org.github.io/iptv/"
CHANNELS_API = "https://iptv-org.github.io/api/feeds.json"
# (Gruppe, URL, erlaubte Sprachen) - Sprache laut iptv-org-API, None = alles
KUR = {"kur", "ckb", "kmr", "zza"}
SOURCES = [
    ("Kurdisch", IPTV + "languages/kur.m3u", None),
    ("Kurdisch", IPTV + "languages/ckb.m3u", None),
    ("Kurdisch", IPTV + "languages/zza.m3u", None),
    ("Kurdisch", IPTV + "countries/iq.m3u", KUR),
    ("Tuerkisch", IPTV + "languages/tur.m3u", None),
    ("Tuerkisch", IPTV + "countries/tr.m3u", {"tur"}),
    ("Deutsch", IPTV + "languages/deu.m3u", None),
    ("Deutsch", IPTV + "countries/de.m3u", {"deu"}),
    ("Deutsch", IPTV + "countries/at.m3u", {"deu"}),
    ("Deutsch", IPTV + "countries/ch.m3u", {"deu"}),
]
# Kinder-/Animations-Listen aller Sprachen: Gruppe ergibt sich aus der Sprache
LANG_GROUP = {"deu": "Deutsch", "tur": "Tuerkisch", "kur": "Kurdisch",
              "ckb": "Kurdisch", "kmr": "Kurdisch", "zza": "Kurdisch"}
KID_SOURCES = [IPTV + "categories/animation.m3u", IPTV + "categories/kids.m3u",
               IPTV + "categories/music.m3u"]
INTL_LANGS = {"eng", "jpn"}     # nur Animation/Anime, nicht alle Kindersender
# Playlists, in denen nach Wunschsendern gesucht wird
SEARCH_PLAYLISTS = [
    "https://iptv-org.github.io/iptv/index.m3u",
    "https://raw.githubusercontent.com/Free-TV/IPTV/master/playlist.m3u8",
]
# Zugangsdaten-Links (Bezahl-/Piraten-IPTV) werden nie uebernommen
BAD_URL = re.compile(
    r"(username=|password=|[?&]user=|[?&]pass=|get\.php|/live/[^/]+/[^/]+/\d+\.(ts|m3u8))",
    re.I)
GROUP_ORDER = ["Kurdisch", "Tuerkisch", "Deutsch", "International"]
GROUP_LABEL = {"Kurdisch": "Kurdisch", "Tuerkisch": "Türkisch", "Deutsch": "Deutsch",
               "International": "International"}
# Erwachsenen-/Teleshopping-Kategorien und -Namen werden nie aufgenommen
DROP_CATEGORIES = {"xxx", "adult", "shop"}
DROP_NAME = re.compile(
    r"(\bxxx\b|\bporn|\bsex(?!tet)|erotik|erotic|playboy|hustler|penthouse|"
    r"brazzers|redlight|adult|\bshop|teleshop|tele-shop|\bqvc\b|\bhse\b|"
    r"juwelo|sonnenklar|\bdorcel|\bbabes\b|\blove ?channel|telemarket|"
    r"teleshopping|\bteleshop)", re.I)

# iptv-org-Kategorie -> deutsche Rubrik (Reihenfolge = Reihenfolge in der Liste)
CATEGORY_ORDER = ["Nachrichten", "Sport", "Filme & Serien", "Musik", "Kinder",
                  "Doku & Wissen", "Religion", "Allgemein"]
CATEGORY_MAP = {
    "news": "Nachrichten", "weather": "Nachrichten", "business": "Nachrichten",
    "legislative": "Nachrichten",
    "sports": "Sport",
    "movies": "Filme & Serien", "series": "Filme & Serien",
    "comedy": "Filme & Serien", "classic": "Filme & Serien",
    "music": "Musik",
    "kids": "Kinder", "animation": "Kinder", "family": "Kinder",
    "documentary": "Doku & Wissen", "science": "Doku & Wissen",
    "education": "Doku & Wissen", "culture": "Doku & Wissen",
    "travel": "Doku & Wissen", "outdoor": "Doku & Wissen",
    "cooking": "Doku & Wissen", "lifestyle": "Doku & Wissen",
    "auto": "Doku & Wissen",
    "religious": "Religion",
}


def category_of(raw):
    """Erste bekannte iptv-org-Kategorie einer group-title-Angabe -> Rubrik."""
    parts = [p.strip().lower() for p in raw.split(";")]
    if DROP_CATEGORIES & set(parts):
        return "__drop"
    for part in parts:
        c = CATEGORY_MAP.get(part)
        if c:
            return c
    return "Allgemein"

UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/124.0 Safari/537.36"
TIMEOUT = 12
MAX_FAILS = 2          # so viele Laeufe in Folge darf ein frueher OK-Stream fehlen
MIN_TOTAL = 60         # darunter wird nicht ueberschrieben


def fetch(url, headers=None, rng=None, limit=200_000):
    h = {"User-Agent": UA}
    if headers:
        h.update(headers)
    if rng:
        h["Range"] = rng
    req = urllib.request.Request(url, headers=h)
    with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
        return r.status, r.read(limit)


def parse_m3u(text, group, is_extra=False):
    entries, extinf, opts = [], None, []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#EXTM3U"):
            continue
        if line.startswith("#EXTINF"):
            extinf, opts = line, []
        elif line.startswith("#EXTVLCOPT") or line.startswith("#EXTHTTP"):
            opts.append(line)
        elif line.startswith("#"):
            continue
        elif extinf:
            name = name_of(extinf)
            attrs = dict(re.findall(r'([\w-]+)="([^"]*)"', extinf))
            hdr = {}
            if attrs.get("http-user-agent"):
                hdr["User-Agent"] = attrs["http-user-agent"]
                opts.append("#EXTVLCOPT:http-user-agent=" + attrs["http-user-agent"])
            if attrs.get("http-referrer"):
                hdr["Referer"] = attrs["http-referrer"]
                opts.append("#EXTVLCOPT:http-referrer=" + attrs["http-referrer"])
            for o in opts:
                m = re.match(r"#EXTVLCOPT:http-referrer=(.*)", o, re.I)
                if m:
                    hdr["Referer"] = m.group(1).strip()
                m = re.match(r"#EXTVLCOPT:http-user-agent=(.*)", o, re.I)
                if m:
                    hdr["User-Agent"] = m.group(1).strip()
            q = re.search(r"\((\d{3,4})p\)", name)
            entries.append({
                "raw_name": name,
                "name": clean_name(name),
                "tvg_id": attrs.get("tvg-id", ""),
                "logo": attrs.get("tvg-logo", ""),
                "group": group,
                "raw_group": attrs.get("group-title", "").lower(),
                "category": category_of(attrs.get("group-title", "")),
                "url": line,
                "opts": opts,
                "headers": hdr,
                "quality": int(q.group(1)) if q else 0,
                "geo": "geo-blocked" in name.lower(),
                "not247": "not 24/7" in name.lower(),
                "extra": is_extra,
            })
            extinf, opts = None, []
    return entries


def name_of(extinf):
    """Text nach dem ersten Komma ausserhalb von Anfuehrungszeichen."""
    quoted = False
    for i, ch in enumerate(extinf):
        if ch == '"':
            quoted = not quoted
        elif ch == "," and not quoted:
            return extinf[i + 1:].strip()
    return extinf.strip()


def clean_name(n):
    n = re.sub(r"\[[^\]]*\]", "", n)          # [Not 24/7], [Geo-blocked] ...
    n = re.sub(r"\s*\(\d{3,4}p\)", "", n)      # (1080p)
    return re.sub(r"\s+", " ", n).strip()


def check(entry):
    """True, wenn Playlist und erstes Segment erreichbar sind."""
    url, hdr = entry["url"], entry["headers"]
    if not url.lower().startswith(("http://", "https://")):
        return False
    if "youtube.com" in url or "youtu.be" in url:
        return False                           # Smart-TV-Player koennen das nicht
    try:
        status, body = fetch(url, hdr)
        if status != 200:
            return False
        text = body.decode("utf-8", "ignore")
        if "#EXTM3U" not in text:
            # Direktstream (z. B. .ts/.mp4): erste Bytes lesen
            return len(body) > 0
        base = url
        if "#EXT-X-STREAM-INF" in text:       # Master -> erste Variante
            variant = next(l.strip() for l in text.splitlines()
                           if l.strip() and not l.startswith("#"))
            base = urllib.parse.urljoin(url, variant)
            status, body = fetch(base, hdr)
            if status != 200:
                return False
            text = body.decode("utf-8", "ignore")
        if "#EXTINF" not in text:
            return False
        seg = [l.strip() for l in text.splitlines()
               if l.strip() and not l.startswith("#")]
        if not seg:
            return False
        status, data = fetch(urllib.parse.urljoin(base, seg[-1]), hdr,
                             rng="bytes=0-2047", limit=4096)
        return status in (200, 206) and len(data) > 0
    except Exception:
        return False


def norm(s):
    s = unicodedata.normalize("NFKD", s)
    s = "".join(c for c in s if not unicodedata.combining(c))
    s = re.sub(r"\([^)]*\)|\[[^\]]*\]", "", s)
    return re.sub(r"[^a-z0-9]", "", s.lower())


def plain(url, headers=None):
    return {"url": url, "headers": headers or {}, "opts": [], "logo": ""}


def urls_from_page(url):
    try:
        _, body = fetch(url, limit=3_000_000)
    except Exception:
        return []
    t = body.decode("utf-8", "ignore").replace("\\/", "/")
    found = re.findall(r"https?://[^\"'\s<>\\]+\.m3u8[^\"'\s<>\\]*", t)
    return [plain(u) for u in dict.fromkeys(found)]


def matches_in_playlist(url, wanted):
    try:
        _, body = fetch(url, limit=8_000_000)
    except Exception:
        return []
    return [e for e in parse_m3u(body.decode("utf-8", "ignore"), "Deutsch")
            if norm(e["raw_name"]) in wanted]


def github_candidates(name, wanted, token):
    """Sucht per GitHub-Codesuche nach Playlists, die den Sendernamen enthalten."""
    out = []
    for ext in ("m3u", "m3u8"):
        q = urllib.parse.quote(f'"{name}" extension:{ext}')
        try:
            _, body = fetch(f"https://api.github.com/search/code?q={q}&per_page=6",
                            {"Authorization": f"Bearer {token}",
                             "Accept": "application/vnd.github+json"})
            items = json.loads(body).get("items", [])
        except Exception as e:
            print(f"  GitHub-Suche nicht moeglich: {e}")
            return out
        for it in items:
            raw = (it["html_url"].replace("github.com", "raw.githubusercontent.com")
                   .replace("/blob/", "/"))
            out += matches_in_playlist(raw, wanted)
        time.sleep(3)
    return out


def discover(w, state, token):
    """Findet einen laufenden Stream fuer einen Wunschsender.
    Reihenfolge: bekannter Link, feste Links, offizielle Seiten, Playlists, GitHub."""
    wanted = {norm(n) for n in [w["name"]] + w.get("aliases", [])}
    cached = state.get("wish:" + w["name"], {}).get("url")
    cands = []
    if cached:
        cands.append(("bekannt", plain(cached)))
    cands += [("fest", plain(u)) for u in w.get("urls", [])]

    def first_alive(items, label):
        n = 0
        for src, e in items:
            if BAD_URL.search(e["url"]):
                continue
            n += 1
            if n > 15:
                break
            if check(e):
                return e, label or src
        return None, None

    e, src = first_alive(cands, None)
    if e is None:
        pages = [("Webseite", c) for p in w.get("pages", []) for c in urls_from_page(p)]
        e, src = first_alive(pages, None)
    if e is None:
        for pl in SEARCH_PLAYLISTS:
            e, src = first_alive([("Playlist", c) for c in matches_in_playlist(pl, wanted)], None)
            if e:
                break
    if e is None and token:
        e, src = first_alive([("GitHub-Suche", c) for c in
                              github_candidates(w["name"], wanted, token)], None)
    if e is None:
        if cached:                              # Gnadenfrist ueber state.json
            e, src = plain(cached), "Gnadenfrist"
        else:
            return None, "nicht gefunden"
    base = dict(e)
    base.update({
        "raw_name": w["name"], "name": w["name"], "tvg_id": w.get("tvg_id", ""),
        "group": w["language"], "category": w["category"], "quality": 9999,
        "geo": False, "not247": False, "extra": True,
    })
    base.setdefault("logo", "")
    return base, src


def load_wishlist():
    if not os.path.exists(WISHLIST):
        return []
    with open(WISHLIST, encoding="utf-8") as f:
        return json.load(f)


def load_langs():
    """tvg-id (ohne Feed) -> Sprachen laut iptv-org-API."""
    try:
        _, body = fetch(CHANNELS_API, limit=60_000_000)
        out = {}
        for f in json.loads(body):
            out.setdefault(f["channel"], set()).update(f.get("languages") or [])
        return out
    except Exception as e:
        print(f"WARNUNG: Kanal-API nicht ladbar: {e}")
        return {}


def main():
    state = {}
    if os.path.exists(STATE):
        with open(STATE, encoding="utf-8") as f:
            state = json.load(f)
    token = os.environ.get("GITHUB_TOKEN")
    entries = []
    langs = load_langs()

    def langs_of(e):
        return langs.get(e["tvg_id"].split("@")[0], set())

    for group, url, allowed in SOURCES:
        try:
            _, body = fetch(url, limit=8_000_000)
            got = parse_m3u(body.decode("utf-8", "ignore"), group)
            if allowed is not None:
                if not langs:
                    got = []                   # ohne API keine Sprachpruefung
                got = [e for e in got if langs_of(e) & allowed]
            print(f"{url}: {len(got)} Eintraege")
            entries += got
        except Exception as e:
            print(f"WARNUNG: {url} nicht ladbar: {e}")
    for url in KID_SOURCES:
        try:
            _, body = fetch(url, limit=8_000_000)
            got = parse_m3u(body.decode("utf-8", "ignore"), "International")
            n = 0
            for e in got:
                ls = langs_of(e)
                grp = next((LANG_GROUP[l] for l in ("deu", "tur", "kur", "ckb", "kmr", "zza")
                            if l in ls), None)
                if grp is None and ls & INTL_LANGS and "animation" in e["raw_group"]:
                    grp = "International"
                if grp:
                    e["group"] = grp
                    if "music" in e["raw_group"] and "kids" not in e["raw_group"] \
                            and "animation" not in e["raw_group"]:
                        e["category"] = "Musik"
                    else:
                        e["category"] = "Kinder"
                    entries.append(e)
                    n += 1
            print(f"{url}: {n} uebernommen")
        except Exception as e:
            print(f"WARNUNG: {url} nicht ladbar: {e}")
    if os.path.exists(EXTRA):
        with open(EXTRA, encoding="utf-8") as f:
            for e in parse_m3u(f.read(), "Kurdisch", True):
                # Gruppe aus group-title der Zeile uebernehmen, falls bekannt
                entries.append(e)

    # Wunschliste: aktiv nach Streams suchen
    wish_state, wish_report = {}, []
    for w in load_wishlist():
        ent, src = discover(w, state, token)
        wish_report.append((w["name"], src))
        print(f"Wunschsender {w['name']}: {src}")
        if ent:
            entries.append(ent)
            wish_state["wish:" + w["name"]] = {"url": ent["url"], "source": src}

    # Vorfilter: 24/7 und Geo-Blocks
    cand = []
    for e in entries:
        if e["category"] == "__drop" or DROP_NAME.search(e["raw_name"]):
            continue
        if e["not247"]:
            continue
        if e["geo"] and e["group"] != "Deutsch":
            continue                           # aus Deutschland nicht abspielbar
        cand.append(e)

    # Pruefen (Geo-gesperrte deutsche Streams koennen vom Runner nicht
    # geprueft werden -> unveraendert uebernehmen)
    def work(e):
        if e["geo"] and e["group"] == "Deutsch":
            return None
        return check(e) or check(e)           # ein Wiederholungsversuch

    with ThreadPoolExecutor(max_workers=40) as ex:
        results = list(ex.map(work, cand))

    new_state, keep = dict(wish_state), []
    for e, ok in zip(cand, results):
        s = state.get(e["url"], {"fails": 0, "seen_ok": False})
        if ok is None:                         # ungeprueft (Geo)
            keep.append(e)
            new_state[e["url"]] = s
            continue
        if ok:
            s = {"fails": 0, "seen_ok": True}
            keep.append(e)
        else:
            s = {"fails": s["fails"] + 1, "seen_ok": s["seen_ok"]}
            if s["seen_ok"] and s["fails"] < MAX_FAILS:
                keep.append(e)                 # Gnadenfrist
        new_state[e["url"]] = s

    # Duplikate je tvg-id: bestes zuerst (Qualitaet), Extras haben Vorrang
    keep.sort(key=lambda e: (not e["extra"], -e["quality"]))
    seen, final = set(), []
    for e in keep:
        key = (e["group"], e["tvg_id"] or e["name"].lower())
        if key in seen:
            continue
        seen.add(key)
        final.append(e)
    # Erst alle Nachrichtensender (je Sprache), danach die uebrigen Sender je Sprache
    final.sort(key=lambda e: (e["category"] != "Nachrichten",
                              GROUP_ORDER.index(e["group"]),
                              e["category"] in ("Musik", "Kinder"), e["category"],
                              not e["extra"], e["name"].lower()))

    if len(final) < MIN_TOTAL:
        print(f"ABBRUCH: nur {len(final)} Streams, playlist.m3u bleibt unveraendert")
        sys.exit(1)

    lines = ["#EXTM3U"]
    for e in final:
        attrs = f'tvg-id="{e["tvg_id"]}" ' if e["tvg_id"] else ""
        if e["logo"]:
            attrs += f'tvg-logo="{e["logo"]}" '
        lang = GROUP_LABEL[e["group"]]
        if e["category"] == "Nachrichten":
            title = f"Nachrichten | {lang}"
        elif e["category"] == "Kinder":
            title = f"Kinder & Anime | {lang}"
        elif e["category"] == "Musik":
            title = f"Musik | {lang}"
        else:
            title = lang
        attrs += f'group-title="{title}"'
        lines.append(f'#EXTINF:-1 {attrs},{e["name"]}')
        lines += list(dict.fromkeys(e["opts"]))
        lines.append(e["url"])
    with open(OUT, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    with open(STATE, "w", encoding="utf-8") as f:
        json.dump(new_state, f, indent=0)

    counts = {g: sum(1 for e in final if e["group"] == g) for g in GROUP_ORDER}
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    with open(STATUS, "w", encoding="utf-8") as f:
        f.write(f"# Status\n\nLetzte Aktualisierung: {now}\n\n")
        for g in GROUP_ORDER:
            f.write(f"- {GROUP_LABEL[g]}: {counts[g]} Sender\n")
        f.write(f"- Gesamt: {len(final)}\n")
        if wish_report:
            f.write("\n## Wunschsender\n\n")
            for n, src in wish_report:
                f.write(f"- {n}: {src}\n")
    print(f"OK: {len(final)} Sender {counts}")


if __name__ == "__main__":
    main()
