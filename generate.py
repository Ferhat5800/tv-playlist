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
import urllib.request
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "playlist.m3u")
STATE = os.path.join(HERE, "state.json")
STATUS = os.path.join(HERE, "STATUS.md")
EXTRA = os.path.join(HERE, "extra.m3u")

BASE = "https://iptv-org.github.io/iptv/languages/"
SOURCES = [
    ("Kurdisch", BASE + "kur.m3u"),
    ("Kurdisch", BASE + "ckb.m3u"),
    ("Tuerkisch", BASE + "tur.m3u"),
    ("Deutsch", BASE + "deu.m3u"),
]
GROUP_ORDER = ["Kurdisch", "Tuerkisch", "Deutsch"]
GROUP_LABEL = {"Kurdisch": "Kurdisch", "Tuerkisch": "Türkisch", "Deutsch": "Deutsch"}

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
    for part in raw.split(";"):
        c = CATEGORY_MAP.get(part.strip().lower())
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


def main():
    entries = []
    for group, url in SOURCES:
        try:
            _, body = fetch(url, limit=5_000_000)
            got = parse_m3u(body.decode("utf-8", "ignore"), group)
            print(f"{url}: {len(got)} Eintraege")
            entries += got
        except Exception as e:
            print(f"WARNUNG: {url} nicht ladbar: {e}")
    if os.path.exists(EXTRA):
        with open(EXTRA, encoding="utf-8") as f:
            for e in parse_m3u(f.read(), "Kurdisch", True):
                # Gruppe aus group-title der Zeile uebernehmen, falls bekannt
                entries.append(e)

    # Vorfilter: 24/7 und Geo-Blocks
    cand = []
    for e in entries:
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

    state = {}
    if os.path.exists(STATE):
        with open(STATE, encoding="utf-8") as f:
            state = json.load(f)
    new_state, keep = {}, []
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
    final.sort(key=lambda e: (GROUP_ORDER.index(e["group"]),
                              CATEGORY_ORDER.index(e["category"]),
                              not e["extra"], e["name"].lower()))

    if len(final) < MIN_TOTAL:
        print(f"ABBRUCH: nur {len(final)} Streams, playlist.m3u bleibt unveraendert")
        sys.exit(1)

    lines = ["#EXTM3U"]
    for e in final:
        attrs = f'tvg-id="{e["tvg_id"]}" ' if e["tvg_id"] else ""
        if e["logo"]:
            attrs += f'tvg-logo="{e["logo"]}" '
        attrs += f'group-title="{GROUP_LABEL[e["group"]]} | {e["category"]}"'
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
    print(f"OK: {len(final)} Sender {counts}")


if __name__ == "__main__":
    main()
