"""Weekly Gulf of Finland shadow fleet report, written automatically from the monitor's statistics and the week's news.

Runs every hour inside the update workflow but writes a post only once per ISO week: on Monday (from 06:00 UTC)
it covers the previous Monday–Sunday. Manual run: python scripts/gof_weekly.py --week 2026-W49 [--force]
The post goes to content/posts/ (section Analysis) and is translated into RO/BG by the normal site build.
"""
from __future__ import annotations

import argparse
import datetime as dt
import html
import re
import sys
import urllib.parse
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import CONFIG, DATA, ROOT, http_request, load_json, normalize  # noqa: E402
from fetch_news import bing_url, google_news_url, is_blocked, parse_feed  # noqa: E402

POSTS = ROOT / "content" / "posts"
PAGE = "https://blackseaway.media/en/gulf-of-finland.html"
PLACE = re.compile(r"baltic|gulf of finland|finland|finnish|estonia|primorsk|ust-luga|ust luga|vysotsk|estlink|balticconnector|"
                   r"kilpilahti|porvoo|helsinki|tallinn|kotka|hanko|kaliningrad|danish straits|skagen", re.I)
TOPIC = re.compile(r"shadow fleet|tanker|oil|sanction|cable|pipeline|vessel|ship|seiz|detain|navy|coast guard|insur|gps|jamming|spoof", re.I)
QUERIES = ['"shadow fleet" Baltic', '"Gulf of Finland" tanker', '"shadow fleet" Finland OR Estonia',
           'Primorsk OR "Ust-Luga" tanker', 'Baltic undersea cable ship', 'Baltic Sea tanker sanctions',
           'Baltic tanker boarded OR detained OR seized', 'Finland OR Estonia tanker inspection OR detained']
ENFORCE = re.compile(r"\bboard(ed|ing)?\b|inspect|detain|detention|seiz|arrest|impound|police|coast ?guard|border guard|"
                     r"navy (stopp|intercept)|intercept|escort(ed)? (out|away)|investigat|charged|court", re.I)
PORTS = {"Primorsk", "Ust-Luga", "Vysotsk", "St Petersburg"}
# Russian Gulf of Finland ports on the EU transaction-ban list (Annex XLVII Part A to Reg. 833/2014): port -> date listed
EU_LISTED = {"Primorsk": "2025-02-24", "Ust-Luga": "2025-02-24", "St Petersburg": "2026-12-18"}
PORT_NAMES = {"primorsk": "Primorsk", "ust-luga": "Ust-Luga", "ust_luga": "Ust-Luga", "vysotsk": "Vysotsk",
              "st-petersburg": "St Petersburg", "st_petersburg": "St Petersburg", "spb": "St Petersburg"}


def week_bounds(week: str):
    y, w = week.split("-W")
    start = dt.datetime.fromisocalendar(int(y), int(w), 1).replace(tzinfo=dt.timezone.utc)
    return start, start + dt.timedelta(days=7)


def prev_week(now: dt.datetime) -> str:
    y, w, _ = (now - dt.timedelta(days=7)).isocalendar()
    return f"{y}-W{w:02d}"


def post_path(week: str, start: dt.datetime) -> Path:
    pub = (start + dt.timedelta(days=7)).date().isoformat()
    y, w = week.split("-W")
    return POSTS / f"{pub}-gulf-of-finland-shadow-fleet-weekly-{y}-w{w}.md"


def news(start, end) -> list[dict]:
    sources = load_json(CONFIG / "sources.json", {}) or {}
    urls = [bing_url(q, "en-US") for q in QUERIES] + [google_news_url(q, "en") for q in QUERIES[:3]]
    out, seen = [], set()
    for u in urls:
        try:
            raw = http_request(u, timeout=25)
        except Exception as e:  # noqa: BLE001
            print("[weekly] news fetch failed:", u.split("?")[0], e)
            continue
        for it in parse_feed(raw):
            t, pub = (it.get("title") or "").strip(), it.get("published")
            if not t or not pub or not (start - dt.timedelta(hours=12) <= pub < end + dt.timedelta(hours=12)):
                continue
            if is_blocked(it, sources) or re.search(r"[ыэё]", t, re.I):
                continue
            text = t + " " + (it.get("summary") or "")
            if not (PLACE.search(text) and TOPIC.search(text)):
                continue
            key = " ".join(sorted(set(normalize(t).split()))[:8])
            if key in seen:
                continue
            seen.add(key)
            src = it.get("source") or (urllib.parse.urlparse(it["url"]).hostname or "").removeprefix("www.")
            if "news.google.com" in it["url"] and " - " in t:  # Google News titles end with " - Publisher"
                t, src = t.rsplit(" - ", 1)[0], src or t.rsplit(" - ", 1)[1]
            out.append({"title": t, "url": it["url"], "source": src, "published": pub,
                        "direct": "news.google.com" not in it["url"]})
    out.sort(key=lambda x: (not x["direct"], -x["published"].timestamp()))
    return out[:16]


def detail(i) -> str:
    """Incident detail as a sentence, without repeating what the label already says."""
    d = md_escape(i.get("detail"))
    for dup in ("entered the Gulf; ", "entered the Gulf", "crossing the "):
        if d.lower().startswith(dup.lower()) and (dup != "crossing the " or i["type"] == "FERRY_CORRIDOR"):
            d = d[len(dup):] if dup != "crossing the " else ""
    d = d.strip(" ;")
    return (d[:1].upper() + d[1:] + ".") if d else ""


def pl(n, one, many=None) -> str:
    return one if n == 1 else (many or one + "s")


def md_escape(s) -> str:
    return str(s or "").replace("|", "/").replace("[", "(").replace("]", ")").strip()


def build(week: str, now: dt.datetime) -> tuple[Path, str] | None:
    start, end = week_bounds(week)
    lo, hi = start.strftime("%Y-%m-%dT%H:%M:%SZ"), end.strftime("%Y-%m-%dT%H:%M:%SZ")
    weeks = load_json(DATA / "gof_weeks.json", {}) or {}
    ships = weeks.get(week) or {}
    if not ships:
        print(f"[weekly] no monitor data for {week}")
        return None
    inc = [i for i in (load_json(DATA / "gof_incidents.json", {}) or {}).get("items", []) if lo <= i["t"] < hi]
    pas = [p for p in (load_json(DATA / "gof_passages.json", {}) or {}).get("items", []) if lo <= p["t"] < hi]
    prev = weeks.get(f"{(start - dt.timedelta(days=7)).isocalendar()[0]}-W{(start - dt.timedelta(days=7)).isocalendar()[1]:02d}") or {}
    first_seen = min(r.get("first", hi) for w in weeks.values() for r in w.values())
    partial = first_seen > lo

    for m, r in ships.items():
        r.setdefault("mmsi", m)
    sanctioned = {m: r for m, r in ships.items() if r.get("sanctions")}
    prev_sanc = sum(1 for r in prev.values() if r.get("sanctions"))
    to_ru = Counter(r["dest"] for r in ships.values() if r.get("dest") in PORTS)
    flags = Counter(r.get("flag") or "unknown" for r in sanctioned.values())
    by_type = Counter(i["type"] for i in inc)
    entries = [p for p in pas if p["dir"] == "in"]
    exits = [p for p in pas if p["dir"] == "out"]
    laden = [p for p in exits if p.get("laden")]
    laden_unins = [p for p in laden if p.get("ig_pi") is not True]
    est_t = sum(int(p["dwt"] * 0.9) for p in laden_unins if p.get("dwt"))
    shadow = sum(1 for r in ships.values() if "shadow_fleet" in (r.get("tags") or []))
    called = {}
    for p in exits:
        if p.get("port"):
            called.setdefault(p["mmsi"], p)
    port_calls = Counter(PORT_NAMES.get(p["port"], p["port"].title()) for p in called.values())
    called_sanc = [p for m, p in called.items() if m in sanctioned]
    found = news(start, end)
    enforce = [n for n in found if ENFORCE.search(n["title"])][:8]
    items = [n for n in found if n not in enforce][:8]

    d1, d2 = start.date(), (end - dt.timedelta(days=1)).date()
    span = f"{d1.day} {d1:%b}–{d2.day} {d2:%b %Y}" if d1.month != d2.month else f"{d1.day}–{d2.day} {d2:%b %Y}"
    n_s, n_ru = len(sanctioned), sum(to_ru.values())
    title = f"Gulf of Finland shadow fleet weekly: {n_s} sanctioned ship{'s' if n_s != 1 else ''} tracked, {n_ru} heading for Russian ports ({span})"
    summary = (f"Black Sea Way's monitor followed {len(ships)} tankers and watchlisted ships in the Gulf of Finland, "
               f"{n_s} of them under sanctions. {by_type.get('DARK_VESSEL', 0)} AIS {pl(by_type.get('DARK_VESSEL', 0), 'blackout')} and "
               f"{by_type.get('CABLE_LOITER', 0)} {pl(by_type.get('CABLE_LOITER', 0), 'slowdown')} over undersea cables were recorded.")

    L = []
    L.append(f"This is the weekly summary of the [Gulf of Finland Maritime Risk Monitor]({PAGE}), which tracks Russian "
             f"“shadow fleet” tankers and other high-risk ships between the Hanko – Osmussaar line and the Russian oil ports. "
             f"It covers {span}.")
    if partial:
        L.append(f"\n*The monitor started collecting data on {first_seen[:10]}, so this first report covers only part of the week.*")
    L.append("\n## The week in numbers\n")
    trend = ""
    if prev:
        diff = n_s - prev_sanc
        trend = f" ({'+' if diff >= 0 else ''}{diff} compared with the previous week)"
    L += [f"- **{len(ships)}** tankers and watchlisted ships tracked in the Gulf",
          f"- **{n_s}** of them on a sanctions list now or in the past{trend} – all marked critical on the map",
          f"- **{shadow}** listed in shadow fleet registers",
          f"- **{len(entries)}** {pl(len(entries), 'entry', 'entries')} through the Hanko – Osmussaar line, **{sum(1 for p in entries if p['tier'] == 'red')}** of them by critical-risk ships",
          f"- **{n_ru}** ships heading for Russian ports: " + (", ".join(f"{k} {v}" for k, v in to_ru.most_common()) or "none"),
          f"- **{len(called)}** ships left the Gulf after calling at a Russian port, **{len(called_sanc)}** of them sanctioned: "
          + (", ".join(f"{k} {v}" for k, v in port_calls.most_common()) or "none"),
          f"- **{len(laden)}** ships left the Gulf visibly laden (draught at least 1.5 m deeper than on entry), "
          f"**{len(laden_unins)}** without confirmed International Group P&I insurance" + (f" – about {est_t:,} t of oil" if est_t else "")]

    if sanctioned:
        L.append("\n## Sanctioned ships seen this week\n")
        L.append("| Ship | IMO | Flag | Sanctions | Heading for |\n|---|---|---|---|---|")
        for r in sorted(sanctioned.values(), key=lambda r: (-(r.get("score") or 0), not r.get("name"), r.get("name") or ""))[:20]:
            L.append(f"| {md_escape(r.get('name') or 'MMSI ' + str(r['mmsi']))} | {md_escape(r.get('imo') or '–')} | {md_escape(r.get('flag') or '–')} | "
                     f"{md_escape(', '.join(r.get('sanctions') or []))} | {md_escape(r.get('dest') or '–')} |")
        if len(sanctioned) > 20:
            L.append(f"\n…and {len(sanctioned) - 20} more. The full list is on the [monitor]({PAGE}) and can be downloaded as CSV.")
        if flags:
            L.append("\nFlags of the sanctioned ships: " + ", ".join(f"{k} {v}" for k, v in flags.most_common(8)) + ".")

    listed = {k: v for k, v in EU_LISTED.items() if v <= d2.isoformat()}
    if listed:
        L.append("\n## Ships bound for EU-sanctioned ports\n")
        L.append("The EU bans its companies from any transactions with these Russian ports (Annex XLVII to Regulation 833/2014). "
                 "For St Petersburg, only the St. Petersburg Oil Terminal is listed (since 18 December 2026); our figures cover the whole port.\n")
        L.append("| Port | Heading there | of them sanctioned | Left the Gulf after a call |\n|---|---|---|---|")
        for port in listed:
            head = [r for r in ships.values() if r.get("dest") == port]
            L.append(f"| {port} | {len(head)} | {sum(1 for r in head if r.get('sanctions'))} | {port_calls.get(port, 0)} |")
    L.append("\n## Violations and warning signs\n")
    dark_s = sorted({i.get("name") or i["mmsi"] for i in inc if i["type"] == "DARK_VESSEL" and i["mmsi"] in sanctioned})
    L += [f"- **{by_type.get('DARK_VESSEL', 0)}** AIS {pl(by_type.get('DARK_VESSEL', 0), 'blackout')} (risk ship silent for more than 90 minutes)"
          + (f", including by sanctioned ships: {md_escape(', '.join(map(str, dark_s)))}" if dark_s else ""),
          f"- **{by_type.get('CABLE_LOITER', 0)}** suspicious {pl(by_type.get('CABLE_LOITER', 0), 'slowdown')} over undersea cables and pipelines",
          f"- **{by_type.get('SPOOFING', 0) + by_type.get('SPOOFING_SPIKE', 0)}** GPS spoofing alerts",
          f"- **{by_type.get('FERRY_CORRIDOR', 0)}** {pl(by_type.get('FERRY_CORRIDOR', 0), 'crossing')} of the Helsinki – Tallinn ferry corridor by risk ships"]
    L.append("\nThese are signals from open AIS data, not proof of wrongdoing.")

    if found:
        L.append("\n## Inspections, detentions and arrests\n")
    if enforce:
        for n in enforce:
            L.append(f"- [{md_escape(html.unescape(n['title']))}]({n['url']}) – {md_escape(n['source'])}, {n['published']:%d %b}")
    elif found:
        L.append("We found no reports of inspections, detentions or arrests of ships in the Gulf of Finland or the wider Baltic "
                 "in open sources this week.")

    notable = [i for i in inc if i["type"] in ("CABLE_LOITER", "DARK_VESSEL", "ENTRY_RED", "FERRY_CORRIDOR", "SPOOFING_SPIKE")]
    if notable:
        labels = load_json(CONFIG / "i18n.json")["en"]["gof"]["types"]
        L.append("\n## Notable incidents\n")
        for i in notable[-10:]:
            t = dt.datetime.strptime(i["t"], "%Y-%m-%dT%H:%M:%SZ")
            who = i.get("name") or ("MMSI " + str(i["mmsi"]) if i["mmsi"] != "all" else "")
            L.append(f"- **{t:%d %b, %H:%M} UTC** – {labels.get(i['type'], i['type'])}: {md_escape(who)}"
                     f"{' (IMO ' + i['imo'] + ')' if i.get('imo') else ''}. {detail(i)}")

    if items:
        L.append("\n## In the news\n")
        for n in items:
            L.append(f"- [{md_escape(html.unescape(n['title']))}]({n['url']}) – {md_escape(n['source'])}, {n['published']:%d %b}")

    L.append("\n## How we count\n")
    L.append("The figures come from open AIS data of Fintraffic (Digitraffic), the OpenSanctions maritime database and "
             "the monitor's own detectors. Positions are sampled every hour, so short events can be missed. "
             "Insurance, ice class and ship age are counted only where open sources confirm them. "
             "Risk scores are analytical OSINT assessments based on open data, not official legal determinations.")
    body = "\n".join(L) + "\n"
    head = (f'---\ntitle: "{title}"\ndate: {end.date().isoformat()}\nsummary: "{summary}"\n'
            f"author: Black Sea Way monitoring desk\nkind: analysis\ndraft: false\n---\n")
    return post_path(week, start), head + body


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--week")
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--stdout", action="store_true")
    a = ap.parse_args()
    now = dt.datetime.now(dt.timezone.utc)
    if not a.week and not a.force and (now.isoweekday() != 1 or now.hour < 6):
        return
    week = a.week or prev_week(now)
    start, _ = week_bounds(week)
    path = post_path(week, start)
    if path.exists() and not a.force:
        return
    res = build(week, now)
    if not res:
        return
    path, text = res
    if a.stdout:
        print(text)
        return
    path.write_text(text, encoding="utf-8")
    print(f"[weekly] wrote {path.name}")


if __name__ == "__main__":
    main()
