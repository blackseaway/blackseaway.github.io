"""Build the static site into _site/ (EN / RO / BG / FI / ET / LT).

python scripts/build.py           build with DeepL translation of articles (if key present)
python scripts/build.py --offline build without calling DeepL
"""
from __future__ import annotations

import datetime as dt
import hashlib
import html
import json
import re
import shutil
import sys
from collections import Counter
from email.utils import format_datetime
from pathlib import Path

import markdown
import yaml
from jinja2 import Environment, FileSystemLoader, select_autoescape

from cards import news_card, og_card
from covers import cover
from common import CONFIG, CONTENT, DATA, ROOT, iso, load_json, not_yet_published, now_utc, parse_iso, save_json, site_config

OUT = ROOT / "_site"
POST_TR_FILE = DATA / "post_translations.json"
OFFLINE = "--offline" in sys.argv
POST_TIMES_FILE = DATA / "post_times.json"  # when each post first went online: orders the posts of one day


# ---------------------------------------------------------------- content
def read_md(path: Path) -> tuple[dict, str]:
    text = path.read_text(encoding="utf-8")
    meta, body = {}, text
    if text.startswith("---"):
        _, fm, body = text.split("---", 2)
        meta = yaml.safe_load(fm) or {}
    return meta, body.strip()


CAPTION_START = re.compile(
    r"(Cover|Illustrati|Photo|Image|Map\b|Charts and maps|Корица|Илюстра|Снимка|Карта|"
    r"Copert|Ilustra|Fotografi|Foto\b|Imagine|Hart)", re.I)
CAPTION_CREDIT = re.compile(r"(Photos?|Image|Снимка|Foto|Imagine): ")


def mark_captions(html: str) -> str:
    """Give photo and map captions (paragraphs fully in italics) their own small style."""
    blocks = re.split(r"\n(?=<)", html)
    for i, b in enumerate(blocks):
        if not (b.startswith("<p><em>") and b.rstrip().endswith("</em></p>")):
            continue
        text = re.sub(r"<[^>]+>", "", b)
        after_picture = i > 0 and re.search(r"<img|<video", blocks[i - 1])
        if after_picture or CAPTION_START.match(text) or (i == 0 and CAPTION_CREDIT.search(text)):
            blocks[i] = '<p class="caption">' + b[3:]
    return "\n".join(blocks)


def md_to_html(body: str) -> str:
    return mark_captions(markdown.markdown(body, extensions=["extra", "sane_lists"], output_format="html"))


def load_posts(cfg: dict) -> list[dict]:
    langs = cfg["languages"]
    files = sorted((CONTENT / "posts").glob("*.md"))
    manual = {}  # (slug, lang) -> file for hand-made translations like 2026-11-25-x.ro.md
    originals = []
    for f in files:
        m = re.match(r"^(.*)\.(" + "|".join(langs) + r")$", f.stem)
        if m:
            manual[(m.group(1), m.group(2))] = f
        else:
            originals.append(f)
    tr_cache = load_json(POST_TR_FILE, {}) or {}
    times = load_json(POST_TIMES_FILE, {}) or {}
    times_before = dict(times)
    translator = None
    core = set(cfg.get("core_languages") or langs)
    extra_days = int(cfg["news"].get("extra_translate_post_days", 21))
    posts = []
    for f in originals:
        meta, body = read_md(f)
        if meta.get("draft") or not_yet_published(meta):
            continue
        slug = re.sub(r"^\d{4}-\d{2}-\d{2}-", "", f.stem)
        date = meta.get("date") or dt.date.today()
        if isinstance(date, str):
            date = dt.date.fromisoformat(date[:10])
        src_lang = meta.get("lang", "en")
        base = {
            "title": str(meta.get("title", slug)),
            "summary": str(meta.get("summary", "")),
            "html": md_to_html(body),
        }
        words = len(re.findall(r"\w+", body))
        pin_until = meta.get("pin_until")
        if isinstance(pin_until, str):
            pin_until = dt.date.fromisoformat(pin_until[:10])
        post = {"slug": slug, "date": date, "lang": src_lang, "author": meta.get("author", cfg["editor"]),
                "quote": str(meta.get("quote", "")), "quote_by": str(meta.get("quote_by", "")), "quote_slug": str(meta.get("quote_slug", "")),
                "image": meta.get("image"), "minutes": max(1, round(words / 220)), "versions": {},
                "kind": meta.get("kind", "analysis"),
                "modified": str(meta.get("updated") or date) + "T08:00:00Z",
                "pinned": bool(pin_until and pin_until >= dt.date.today()),
                # `home: false` keeps a short note off the home page (it stays in the article list, feeds and search)
                "home": meta.get("home", True) is not False}
        # picture for the section page: the cover, else the first picture (or video poster) inside the article
        inner = re.search(r'(?:<img[^>]*?\ssrc|<video[^>]*?\sposter)="/?((?:assets|media)/[^"]+)"', base["html"])
        post["card_image"] = post["image"] or (inner.group(1) if inner else None)
        post["online_at"] = times.setdefault(slug, iso(now_utc()))
        digest = hashlib.sha1(json.dumps(base, sort_keys=True).encode()).hexdigest()[:16]
        for lang in langs:
            if lang == src_lang:
                post["versions"][lang] = dict(base, auto=False, untranslated=False)
                continue
            if (f.stem, lang) in manual:
                mm, mb = read_md(manual[(f.stem, lang)])
                post["versions"][lang] = {"title": str(mm.get("title", base["title"])),
                                          "summary": str(mm.get("summary", base["summary"])),
                                          "html": md_to_html(mb), "auto": False, "untranslated": False}
                continue
            key = f"{slug}:{lang}"
            cached = tr_cache.get(key)
            # older posts are not machine-translated into the languages added later (DeepL budget)
            recent = lang in core or (dt.date.today() - date).days <= extra_days
            if not cached or cached.get("hash") != digest:
                cached = None
                # articles are translated by hand (<name>.ro.md / .bg.md); DeepL is a fixed total, not monthly
                if not OFFLINE and recent and cfg["news"].get("machine_translate_posts", True):
                    if translator is None:
                        from translate import Translator
                        translator = Translator()
                    res = translator.translate([base["title"], base["summary"] or " "], lang, src_lang)
                    res_html = translator.translate([base["html"]], lang, src_lang, html=True) if res else None
                    if res and res_html:
                        cached = {"hash": digest, "title": res[0], "summary": res[1].strip(), "html": res_html[0]}
                        tr_cache[key] = cached
            if cached:
                post["versions"][lang] = {"title": cached["title"], "summary": cached["summary"],
                                          "html": cached["html"], "auto": True, "untranslated": False}
            else:
                post["versions"][lang] = dict(base, auto=False, untranslated=True)
        posts.append(post)
    if translator is not None:
        translator.save()
        save_json(POST_TR_FILE, tr_cache)
    if times != times_before and not OFFLINE:
        save_json(POST_TIMES_FILE, times)
    posts.sort(key=lambda p: (p["date"], p["online_at"]), reverse=True)  # newest first, also within one day
    return posts


class _Tr:
    """Lazy shared DeepL translator with the cache in data/post_translations.json."""
    def __init__(self):
        self.cache = load_json(POST_TR_FILE, {}) or {}
        self.tr = None
        self.dirty = False

    def get(self, key: str, src: str, lang: str, texts: list[str], html_text: str | None = None):
        digest = hashlib.sha1(json.dumps([texts, html_text], sort_keys=True).encode()).hexdigest()[:16]
        c = self.cache.get(key)
        if c and c.get("hash") == digest:
            return c["texts"], c.get("html")
        if OFFLINE:
            return None
        if self.tr is None:
            from translate import Translator
            self.tr = Translator()
        res = self.tr.translate([t or " " for t in texts], lang, src)
        res_html = self.tr.translate([html_text], lang, src, html=True) if (res and html_text) else [None]
        if not res or res_html is None:
            return None
        self.cache[key] = {"hash": digest, "texts": [r.strip() for r in res], "html": res_html[0]}
        self.dirty = True
        return self.cache[key]["texts"], res_html[0]

    def save(self):
        if self.tr is not None:
            self.tr.save()
        if self.dirty:
            save_json(POST_TR_FILE, self.cache)


def load_hubs(cfg: dict, tr: _Tr) -> list[dict]:
    """Topic and port pages from content/topics/*.md (English, translated automatically)."""
    hubs = []
    for f in sorted((CONTENT / "topics").glob("*.md")):
        meta, body = read_md(f)
        faq = meta.get("faq") or []
        texts = [str(meta.get("title", f.stem)), str(meta.get("summary", ""))] \
            + [q["q"] for q in faq] + [q["a"] for q in faq]
        html_en = md_to_html(body)
        hub = {"slug": f.stem, "group": meta.get("group", "topic"), "order": meta.get("order", 99),
               "topics": meta.get("topics") or [], "places": meta.get("places") or [],
               "port": meta.get("port"), "versions": {}}
        n = len(faq)
        for lang in cfg["languages"]:
            got = (texts, html_en) if lang == "en" else tr.get(f"hub:{f.stem}:{lang}", "en", lang, texts, html_en)
            auto = lang != "en" and got is not None
            t, h = got or (texts, html_en)
            hub["versions"][lang] = {"title": t[0], "summary": t[1], "html": h, "auto": auto,
                                     "untranslated": got is None,
                                     "faq": [{"q": t[2 + k], "a": t[2 + n + k]} for k in range(n)]}
        hubs.append(hub)
    hubs.sort(key=lambda h: (h["group"] != "topic", h["order"]))
    return hubs


def load_incidents(cfg: dict, tr: _Tr) -> list[dict]:
    data = (load_json(DATA / "incidents.json", {}) or {}).get("incidents", [])
    out = []
    for inc in sorted(data, key=lambda i: i.get("date", ""), reverse=True):
        desc = dict(inc.get("description") or {})
        for lang in cfg["languages"]:
            if not desc.get(lang) and desc.get("en"):
                key = "inc:" + hashlib.sha1((inc.get("date", "") + inc.get("vessel", "")).encode()).hexdigest()[:10] + ":" + lang
                got = tr.get(key, "en", lang, [desc["en"]])
                if got:
                    desc[lang] = got[0][0]
        out.append(dict(inc, description=desc))
    return out


def load_statements(cfg: dict, tr: _Tr) -> list[dict]:
    """Official statements (data/statements.json): summary and role written in English, translated automatically."""
    data = (load_json(DATA / "statements.json", {}) or {}).get("statements", [])
    out = []
    for s in sorted(data, key=lambda x: x.get("date", ""), reverse=True):
        summary, role = dict(s.get("summary") or {}), dict(s.get("role") or {})
        auto = {}
        for lang in cfg["languages"]:
            if summary.get(lang) or not summary.get("en"):
                continue
            got = tr.get(f"st:{s['id']}:{lang}", "en", lang, [summary["en"], role.get("en", "")])
            if got:
                summary[lang] = got[0][0]
                if not role.get(lang):
                    role[lang] = got[0][1]
                auto[lang] = True
        out.append(dict(s, summary=summary, role=role, auto=auto, day=dt.date.fromisoformat(s["date"][:10])))
    return out


def load_page(name: str, lang: str) -> dict:
    p = CONTENT / "pages" / f"{name}.{lang}.md"
    if not p.exists():
        p = CONTENT / "pages" / f"{name}.en.md"
    meta, body = read_md(p)
    return {"title": meta.get("title", name), "html": md_to_html(body)}


# ---------------------------------------------------------------- stats
def week_start(d: dt.datetime) -> dt.date:
    day = d.date()
    return day - dt.timedelta(days=day.weekday())


def compute_stats(items: list[dict], sources: dict) -> dict:
    now = now_utc()
    this_week = week_start(now)
    weeks = [this_week - dt.timedelta(weeks=k) for k in range(11, -1, -1)]
    wcount = Counter()
    last30 = [i for i in items if now - parse_iso(i["published"]) <= dt.timedelta(days=30)]
    last7 = [i for i in items if now - parse_iso(i["published"]) <= dt.timedelta(days=7)]
    for i in items:
        wcount[week_start(parse_iso(i["published"]))] += 1
    topic_counts = Counter(t for i in last30 for t in i["topics"])
    place_counts = Counter(p for i in last30 for p in i["places"])
    place_week = Counter(p for i in last7 for p in i["places"])
    places = {p["id"]: p for p in sources["places"]}
    return {
        "weeks": [{"week": w, "count": wcount.get(w, 0), "partial": w == this_week} for w in weeks],
        "topics": sorted(({"id": t, "count": c, "share": c / max(1, len(last30))}
                          for t, c in topic_counts.items()), key=lambda x: -x["count"]),
        "places": [dict(places[p], count=c) for p, c in place_counts.most_common()],
        "hotspots": [dict(places[p], count=c) for p, c in place_week.most_common(6)],
        "total30": len(last30),
        "total7": len(last7),
    }


def compute_ports(items: list[dict], ports_cfg: list[dict], weather: dict) -> list[dict]:
    now = now_utc()
    recent = [i for i in items if now - parse_iso(i["published"]) <= dt.timedelta(days=7)]
    out = []
    for p in ports_cfg:
        mine = [i for i in recent if set(i["places"]) & set(p["places"])]
        out.append({
            "id": p["id"], "names": p["names"], "country": p.get("country", ""),
            "count7": len(mine),
            "attacks7": sum(1 for i in mine if "attacks" in i["topics"]),
            "latest": mine[:2],
            "weather": (weather.get("ports") or {}).get(p["id"]),
        })
    return out


PRIORITY = {"attacks": 5, "mines": 4, "insurance": 4, "prices": 3, "shipping": 2, "grain": 2, "energy": 2, "ports": 1}
SECTIONS = [("policy", ["policy"]), ("attacks", ["attacks", "mines"]), ("shipping", ["shipping", "ports"]),
            ("insurance", ["insurance", "prices"]), ("grain", ["grain", "energy"])]


def home_layout(items: list[dict], lang: str | None = None) -> dict:
    """Featured block (stories with pictures first), topic sections, then the rest.

    With `lang`, the featured block and sections only use headlines available in that language."""
    now = now_utc()
    if lang:
        in_lang = [i for i in items if lang in i["titles"]]
        if sum(1 for i in in_lang if i.get("image")) >= 8:
            pics_other = [i for i in items if lang not in i["titles"] and not i.get("image")]
            items = sorted(in_lang + pics_other, key=lambda i: i["published"], reverse=True)
    # prefer the last 24 hours; widen only if there are too few stories with pictures
    fresh = [i for i in items if now - parse_iso(i["published"]) <= dt.timedelta(hours=24)]
    if sum(1 for i in fresh if i.get("image")) < 4:
        fresh = [i for i in items if now - parse_iso(i["published"]) <= dt.timedelta(hours=48)] or items[:30]

    def score(i):
        # recency matters most: a story loses one "priority point" every 3 hours
        age_h = (now - parse_iso(i["published"])).total_seconds() / 3600
        return (2 if i.get("image") else 0) + max([PRIORITY.get(t, 0) for t in i["topics"]] or [0]) \
            + 0.5 * min(len(i.get("also", [])), 2) - age_h / 3
    # featured block and topic sections: only stories with a picture (lead first);
    # stories without one (e.g. fresh Google News items) go to the "Latest news" column
    with_img = [i for i in sorted(fresh, key=score, reverse=True) if i.get("image")]
    if len(with_img) < 4:
        with_img += [i for i in sorted(items, key=score, reverse=True) if i.get("image") and i not in with_img]
    featured = with_img[:4]
    used = {i["id"] for i in featured}
    sections = []
    for key, topics in SECTIONS:
        sec = [i for i in items if i["id"] not in used and i.get("image") and set(i["topics"]) & set(topics)][:4]
        used |= {i["id"] for i in sec}
        if sec:
            sections.append({"key": key, "items": sec})
    latest = [i for i in items if i["id"] not in used][:12]
    return {"featured": featured, "sections": sections, "latest": latest}


def curated_news(items: list[dict], lang: str, core: list[str], per_day: int = 3) -> list[dict]:
    """Editor's cut: only the few most important external stories of each day (Kyiv time).

    A story qualifies for a language page only if its headline exists in that language
    (FI/ET/LT fall back to English), so pages no longer mix languages."""
    def has_title(i):
        if i["lang"] == lang or lang in i["titles"]:
            return True
        return lang not in core and (i["lang"] == "en" or "en" in i["titles"])

    def weight(i):
        return (max([PRIORITY.get(t, 0) for t in i["topics"]] or [0]) + 0.5 * len(i["places"][:2])
                + 1.0 * min(len(i.get("also", [])), 3) + (1 if i.get("image") else 0))
    kyiv = dt.timezone(dt.timedelta(hours=2))
    by_day: dict = {}
    for i in items:
        if has_title(i):
            by_day.setdefault(parse_iso(i["published"]).astimezone(kyiv).date(), []).append(i)
    out = []
    for day in sorted(by_day, reverse=True):
        out += sorted(sorted(by_day[day], key=weight, reverse=True)[:per_day],
                      key=lambda i: i["published"], reverse=True)
    return out


def compute_counters(items: list[dict]) -> dict:
    now = now_utc()

    def count(topic, lo, hi):
        return sum(1 for i in items if topic in i["topics"]
                   and dt.timedelta(days=lo) <= now - parse_iso(i["published"]) < dt.timedelta(days=hi))
    return {"attacks7": count("attacks", 0, 7), "attacks_prev7": count("attacks", 7, 14),
            "attacks30": count("attacks", 0, 30), "mines30": count("mines", 0, 30)}


def compass(deg) -> str:
    if deg is None:
        return ""
    return ["N", "NE", "E", "SE", "S", "SW", "W", "NW"][int((deg % 360) / 45 + 0.5) % 8]


# ---------------------------------------------------------------- render
def make_env(cfg, i18n):
    env = Environment(loader=FileSystemLoader(str(ROOT / "templates")),
                      autoescape=select_autoescape(["html", "xml"]), trim_blocks=True, lstrip_blocks=True)
    base = cfg["base_path"].rstrip("/")

    def url(path=""):
        return f"{base}/{path.lstrip('/')}"

    def fmt_date(value, lang, time=False):
        if isinstance(value, str):
            value = parse_iso(value)
        months = i18n[lang]["months"]
        s = f"{value.day} {months[value.month - 1]} {value.year}"
        if time and isinstance(value, dt.datetime):
            s += f", {value.strftime('%H:%M')} UTC"
        return s

    ld_site = {
        "@context": "https://schema.org",
        "@graph": [
            {"@type": "NewsMediaOrganization", "@id": cfg["base_url"] + "/#org", "name": cfg["name"],
             "url": cfg["base_url"] + "/", "logo": {"@type": "ImageObject", "url": cfg["base_url"] + "/assets/logo.jpg",
                                                  "width": 600, "height": 600},
             "email": cfg.get("contact_email", ""), "sameAs": [x["url"] for x in cfg.get("social", [])],
             "areaServed": ["Black Sea", "Romania", "Bulgaria", "Ukraine", "Türkiye", "Georgia",
                             "Baltic Sea", "Gulf of Finland", "Finland", "Estonia", "Lithuania"]},
            {"@type": "WebSite", "@id": cfg["base_url"] + "/#website", "name": cfg["name"], "url": cfg["base_url"] + "/",
             "inLanguage": cfg["languages"], "publisher": {"@id": cfg["base_url"] + "/#org"}},
        ],
    }
    env.globals.update(url=url, cfg=cfg, i18n=i18n, langs=cfg["languages"], build_time=now_utc(), ld_site=ld_site,
                       gc_local=(ROOT / "assets" / "gc-count.js").exists())
    env.filters["date"] = fmt_date
    env.filters["pct"] = lambda v: f"{round(v * 100)}%"
    env.filters["compass"] = compass

    def faq_ld(faq):
        data = {"@context": "https://schema.org", "@type": "FAQPage",
                "mainEntity": [{"@type": "Question", "name": f["q"],
                                "acceptedAnswer": {"@type": "Answer", "text": f["a"]}} for f in faq]}
        return json.dumps(data, ensure_ascii=False).replace("</", "<\\/")
    env.globals["faq_ld"] = faq_ld

    def short_dt(value, lang):
        d = parse_iso(value) if isinstance(value, str) else value
        return f"{d.day} {i18n[lang]['months'][d.month - 1]}, {d.strftime('%H:%M')}"
    env.filters["short"] = short_dt
    env.filters["num"] = lambda v, d=1: "–" if v is None else (f"{v:.{d}f}" if d else f"{round(v)}")
    env.filters["tojson_safe"] = lambda v: json.dumps(v, ensure_ascii=False)
    return env


def news_view(item: dict, lang: str) -> dict:
    title = item["titles"].get(lang)
    return {
        "id": item["id"],
        "title": title or item["title"],
        "translated": bool(title) and lang != item["lang"],
        "shown_lang": lang if title else item["lang"],
        "orig_lang": item["lang"],
        "url": item["url"],
        "source": item["source"],
        "published": item["published"],
        "topics": item["topics"],
        "places": item["places"],
        "also": item.get("also", []),
        "image": item.get("image", ""),
        "summary": item.get("summary", "") if not title or lang == item["lang"] else "",
    }


def indicator_view(ind: dict, lang: str) -> dict:
    pick = lambda d: (d or {}).get(lang) or (d or {}).get("en", "")  # noqa: E731
    return {"label": pick(ind.get("label")), "value": ind.get("value", ""), "unit": pick(ind.get("unit")),
            "note": pick(ind.get("note")), "date": ind.get("date", ""), "source": ind.get("source", {})}



def _plain(html_text: str, limit: int = 4000) -> str:
    text = re.sub(r"<[^>]+>", " ", html_text or "")
    text = html.unescape(text)
    return re.sub(r"\s+", " ", text).strip()[:limit]


def search_index(lang: str, posts: list[dict], nv: list[dict], statements: list[dict], hubs: list[dict]) -> list[dict]:
    """Search index for one language: newsroom articles, topic pages, official statements and collected news."""
    out = []
    for p in posts:
        v = p["versions"][lang]
        out.append({"k": "a" if p.get("kind") != "news" else "n", "t": v["title"], "s": v.get("summary", ""),
                    "x": _plain(v.get("html", "")), "u": f"{lang}/articles/{p['slug']}.html", "d": str(p["date"])})
    for h in hubs:
        v = h["versions"][lang]
        out.append({"k": "p", "t": v["title"], "s": v.get("summary", ""), "x": _plain(v.get("html", ""), 2000),
                    "u": f"{lang}/topics/{h['slug']}.html", "d": ""})
    for st in statements:
        out.append({"k": "s", "t": st["who"], "s": st["summary"].get(lang) or st["summary"].get("en", ""),
                    "x": " ".join([st["role"].get(lang) or st["role"].get("en", ""), st.get("quote", ""),
                                   st.get("source", {}).get("name", "")]),
                    "u": f"{lang}/statements.html#st-{st['id']}", "d": str(st["date"])[:10]})
    for n in nv:
        out.append({"k": "m", "t": n["title"], "s": n.get("summary", "")[:300], "x": n["source"], "u": n["url"],
                    "d": n["published"][:10], "src": n["source"]})
    return out

def write(path: Path, text: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


MEDIA = ROOT / "media"  # thumbnail cache, kept between runs by actions/cache (not in git)
THUMB_W = 640


def localize_images(items: list[dict]) -> None:
    """Download each news picture once, store a small JPEG copy and serve it from our site.

    Some publishers block their images on other sites, so a local thumbnail is the only way to
    show them reliably. Items whose picture cannot be fetched are shown without one."""
    import io
    import urllib.request

    from PIL import Image

    MEDIA.mkdir(exist_ok=True)
    used, got, failed = set(), 0, 0
    for i in items:
        src = i.get("image")
        if not src:
            continue
        name = hashlib.sha1(src.encode()).hexdigest()[:16] + ".jpg"
        path = MEDIA / name
        if not path.exists() and not OFFLINE:
            try:
                req = urllib.request.Request(src, headers={
                    "User-Agent": "Mozilla/5.0 (compatible; BlackSeaWayBot/1.0; +https://blackseaway.media/)",
                    "Referer": i.get("url", ""), "Accept": "image/avif,image/webp,image/*,*/*;q=0.8"})
                with urllib.request.urlopen(req, timeout=15) as r:
                    raw = r.read(8_000_000)
                im = Image.open(io.BytesIO(raw))
                im = im.convert("RGB")
                if im.width < 160 or im.height < 90:
                    raise ValueError("too small")
                if im.width > THUMB_W:
                    im = im.resize((THUMB_W, round(im.height * THUMB_W / im.width)), Image.LANCZOS)
                im.save(path, "JPEG", quality=78, optimize=True, progressive=True)
                got += 1
            except Exception as e:  # noqa: BLE001
                failed += 1
                print(f"[thumbs] {i.get('source', '')}: {str(e)[:100]}")
        if path.exists():
            i["image"] = f"media/{name}"
            used.add(name)
        elif not OFFLINE:
            i["image"] = ""
    for old in MEDIA.glob("*.jpg"):  # drop thumbnails of news that left the site
        if old.name not in used:
            old.unlink()
    print(f"[thumbs] {len(used)} pictures ({got} new, {failed} failed)")


def build():
    cfg = site_config()
    i18n = load_json(CONFIG / "i18n.json")
    # any interface text missing in a language falls back to English
    for l in cfg["languages"]:
        base_en = i18n["en"]
        mine = i18n.setdefault(l, {})
        merged = {**base_en, **mine}
        for k, v in base_en.items():
            if isinstance(v, dict):
                merged[k] = {**v, **(mine.get(k) or {})}
                if k == "gof":
                    for kk, vv in v.items():
                        if isinstance(vv, dict):
                            merged[k][kk] = {**vv, **((mine.get(k) or {}).get(kk) or {})}
        i18n[l] = merged
    sources = load_json(CONFIG / "sources.json")
    # place and port names: English when a language has no name of its own
    for p in sources["places"]:
        for l in cfg["languages"]:
            p["names"].setdefault(l, p["names"]["en"])
    news = load_json(DATA / "news.json", {"updated": None, "items": []})
    indicators = [i for i in (load_json(DATA / "indicators.json", {}) or {}).get("indicators", [])
                  if i.get("published")]
    queue = load_json(DATA / "social_queue.json", {}) or {}
    weather = load_json(DATA / "weather.json", {}) or {}
    safety = load_json(CONFIG / "safety.json", {}) or {}
    ports_cfg = (load_json(CONFIG / "ports.json", {}) or {}).get("ports", [])
    for p in ports_cfg:
        for l in cfg["languages"]:
            p["names"].setdefault(l, p["names"]["en"])
    items = news["items"]
    today = dt.date.today().isoformat()
    pins = [p for p in (load_json(CONFIG / "pinned.json", {}) or {}).get("items", [])
            if p.get("url") and p.get("until", "9999") >= today]
    pin_ext = pins[-1] if pins else None
    if pin_ext:
        items = [i for i in items if i["url"] != pin_ext["url"]]
    localize_images(items + ([pin_ext] if pin_ext else []))
    posts = load_posts(cfg)
    hub_tr = _Tr()
    hubs = load_hubs(cfg, hub_tr)
    incidents = load_incidents(cfg, hub_tr)
    statements = load_statements(cfg, hub_tr)
    hub_tr.save()
    gof_cfg = load_json(CONFIG / "gof.json", {}) or {}
    stats = compute_stats(items, sources)
    ports = compute_ports(items, ports_cfg, weather)
    counters = compute_counters(items)

    if OUT.exists():
        shutil.rmtree(OUT)
    OUT.mkdir()
    shutil.copytree(ROOT / "assets", OUT / "assets", ignore=shutil.ignore_patterns("fonts"))
    write(OUT / ".nojekyll", "")
    # site-verification files (Google Search Console etc.): served from the root and from each language folder
    for f in (ROOT / "static").glob("*"):
        if f.is_file():
            shutil.copy2(f, OUT / f.name)
            for lang in cfg["languages"]:
                (OUT / lang).mkdir(exist_ok=True)
                shutil.copy2(f, OUT / lang / f.name)
    if MEDIA.exists():
        shutil.copytree(MEDIA, OUT / "media")
    og_card(OUT / "assets" / "og-default.png", cfg["name"], i18n["en"]["tagline"])
    for p in posts:  # regular posts without a picture get an automatic one
        if not p["card_image"]:
            p["card_image"] = cover(p["slug"], *(p["versions"][p["lang"]][k] for k in ("title", "summary")), p["date"], OUT)

    env = make_env(cfg, i18n)
    pages_for_sitemap = []

    def render(tpl, out_rel, lang, **ctx):
        t = i18n[lang]
        html_out = env.get_template(tpl).render(lang=lang, t=t, path=out_rel, **ctx)
        write(OUT / lang / out_rel, html_out)
        pages_for_sitemap.append(f"{lang}/{out_rel}".replace("index.html", ""))

    for lang in cfg["languages"]:
        nv = [news_view(i, lang) for i in items]
        per_day = int(cfg["news"].get("curated_per_day", 3))
        cut = curated_news(items, lang, cfg.get("core_languages", ["en"]), per_day)
        cut_v = [news_view(i, lang) for i in cut]
        common_ctx = dict(news_updated=news.get("updated"), place_names={p["id"]: p["names"][lang]
                                                                         for p in sources["places"]})
        # home page: our articles first, then only the editor's cut of external news
        feat = cut[:5]  # lead + 4 side stories
        # the lead shows a few lines of text, so prefer a story with a usable summary in this language
        def has_text(i):
            sm = news_view(i, lang)["summary"].strip()
            return len(sm) > 60 and not sm.lower().startswith(i["title"].lower()[:40])
        lead = next((i for i in feat if has_text(i)), None)
        if lead:
            feat = [lead] + [i for i in feat if i is not lead]
        hl = {"featured": feat, "sections": [], "latest": cut[5:14]}
        view = lambda lst: [news_view(i, lang) for i in lst]  # noqa: E731
        pinned = next((p for p in posts if p["pinned"] and p.get("image") and p["home"]), None)
        render("home.html", "index.html", lang, news=cut_v[:24], pinned=pinned, pin_ext=pin_ext,
               featured=view(hl["featured"]), latest=view(hl["latest"]),
               sections=[{"key": sct["key"], "items": view(sct["items"])} for sct in hl["sections"]], posts=[p for p in posts if p["home"]][:8],
               indicators=[indicator_view(i, lang) for i in indicators][:4], stats=stats,
               ports=[dict(p, latest=[news_view(i, lang) for i in p["latest"]]) for p in ports],
               counters=counters, safety=safety, weather=weather, hubs=hubs, **common_ctx)
        render("news.html", "news.html", lang, news=cut_v, topics=[tp for tp in sources["topics"] if any(tp in n["topics"] for n in cut_v)], **common_ctx)
        render("contact.html", "contact.html", lang, **common_ctx)
        render("thanks.html", "thanks.html", lang, **common_ctx)
        render("stats.html", "stats.html", lang, stats=stats, ports=ports, safety=safety,
               indicators=[indicator_view(i, lang) for i in indicators], **common_ctx)
        render("articles.html", "articles/index.html", lang, posts=posts, **common_ctx)
        for p in posts:
            render("article.html", f"articles/{p['slug']}.html", lang, post=p, v=p["versions"][lang],
                   related=[r for r in posts if r["slug"] != p["slug"]][:4],
                   og_image=(f"{cfg['base_url']}/{p['card_image']}" if p.get("card_image") else None), **common_ctx)
        render("page.html", "about.html", lang, page=load_page("about", lang), **common_ctx)
        render("search.html", "search.html", lang, **common_ctx)
        render("media.html", "media.html", lang, **common_ctx)
        write(OUT / lang / "search-index.json",
              json.dumps(search_index(lang, posts, nv, statements, hubs), ensure_ascii=False, separators=(",", ":")))
        render("topics.html", "topics/index.html", lang, hubs=hubs, **common_ctx)
        ports_by_id = {p["id"]: p for p in ports}
        for h in hubs:
            rel = [i for i in items if set(i["topics"]) & set(h["topics"]) or set(i["places"]) & set(h["places"])]
            render("topic.html", f"topics/{h['slug']}.html", lang, hub=h, v=h["versions"][lang],
                   news=[news_view(i, lang) for i in rel[:20]], port=ports_by_id.get(h.get("port")),
                   others=[o for o in hubs if o["slug"] != h["slug"]], **common_ctx)
        render("gof.html", "gulf-of-finland.html", lang, gof_weights=gof_cfg.get("weights", {}), **common_ctx)
        st_countries = sorted({c for s in statements for c in s.get("countries", [])},
                              key=lambda c: i18n[lang]["countries"].get(c, c))
        render("statements.html", "statements.html", lang, statements=statements, st_countries=st_countries,
               news=[news_view(i, lang) for i in items if "policy" in i["topics"]][:20],
               posts_by_slug={p["slug"]: p for p in posts}, hubs=hubs, **common_ctx)
        render("incidents.html", "incidents.html", lang, incidents=incidents,
               news=[news_view(i, lang) for i in items if "attacks" in i["topics"]][:15], hubs=hubs, **common_ctx)

    # root: language redirect + 404
    write(OUT / "index.html", env.get_template("root_index.html").render(t=i18n["en"], lang="en", path=""))
    # first address of the site (blackseaway.github.io/blackseaway/)
    write(OUT / "blackseaway" / "index.html", (
        '<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><title>Black Sea Way</title>'
        f'<link rel="canonical" href="{cfg["base_url"]}/"><meta http-equiv="refresh" content="0; url={cfg["base_url"]}/">'
        f'</head><body><p><a href="{cfg["base_url"]}/">Black Sea Way</a></p></body></html>'))
    write(OUT / "404.html", env.get_template("404.html").render(t=i18n["en"], lang="en", path=""))
    if cfg.get("indexnow_key"):  # IndexNow checks the key at the site root
        write(OUT / f"{cfg['indexnow_key']}.txt", cfg["indexnow_key"])
    write(OUT / "robots.txt", f"User-agent: *\nAllow: /\nDisallow: /*/thanks.html\n"
                              f"Sitemap: {cfg['base_url']}/sitemap.xml\nSitemap: {cfg['base_url']}/news-sitemap.xml\n")
    gof_build(cfg, i18n)
    extra_pages = [("gulf-of-finland.html", news.get("updated"), "hourly", "0.9"), ("statements.html", news.get("updated"), "daily", "0.9"), ("topics/", news.get("updated"), "daily", "0.8"), ("incidents.html", news.get("updated"), "daily", "0.8"), ("media.html", news.get("updated"), "monthly", "0.5")]
    extra_pages += [(f"topics/{h['slug']}.html", news.get("updated"), "hourly", "0.9") for h in hubs]
    write(OUT / "sitemap.xml", sitemap_xml(cfg, posts, news.get("updated"), extra=extra_pages))
    write(OUT / "news-sitemap.xml", news_sitemap_xml(cfg, posts))
    for lang in cfg["languages"]:  # per-language copies for Search Console properties like /en/
        write(OUT / lang / "sitemap.xml", sitemap_xml(cfg, posts, news.get("updated"), only=lang, extra=extra_pages))
        write(OUT / lang / "news-sitemap.xml", news_sitemap_xml(cfg, posts, only=lang))
    for lang in cfg["languages"]:
        write(OUT / f"feed-{lang}.xml", rss_feed(cfg, posts, items, lang))
    write(OUT / "feed.xml", rss_feed(cfg, posts, items, "en", name="feed.xml"))
    retired_redirects(cfg)

    # social cards for the queued item(s)
    for c in queue.get("cards", []):
        news_card(OUT / "cards" / f"{c['id']}.jpg", c["headline"], c["label"], c["footer"], c.get("alert", False))
    write(OUT / "data" / "stats.json", json.dumps({"updated": iso(now_utc()), "total30": stats["total30"],
                                                   "places": [{"id": p["id"], "count": p["count"]}
                                                              for p in stats["places"]]}, ensure_ascii=False))
    print(f"[build] {len(pages_for_sitemap)} pages, {len(items)} news, {len(posts)} articles → {OUT}")


def gof_build(cfg, i18n):
    """Gulf of Finland monitor: publish the JSON written by fetch_gof.py and an RSS feed of alerts."""
    pub = ROOT / "gof_cache" / "public"
    (OUT / "data").mkdir(parents=True, exist_ok=True)
    for name in ("gof.json", "gof-tracks.json"):
        src = pub / name
        if src.exists():
            shutil.copy2(src, OUT / "data" / name)
        elif not (OUT / "data" / name).exists():
            write(OUT / "data" / name, "{}" if "tracks" in name else json.dumps({"vessels": [], "incidents": [], "stats": {}}))
    arch = (load_json(DATA / "gof_incidents.json", {}) or {}).get("items", [])
    arch = [i for i in arch if i.get("alert")][-60:][::-1]
    labels = i18n["en"]["gof"]["types"]
    page = f"{cfg['base_url']}/en/gulf-of-finland.html"
    rows = []
    for i in arch:
        title = f"{labels.get(i['type'], i['type'])}: {i.get('name') or 'MMSI ' + str(i['mmsi'])}"
        desc = f"Risk {i.get('score', 0)}/100. {i.get('detail', '')}" + (f" IMO {i['imo']}." if i.get("imo") else "")
        when = dt.datetime.strptime(i["t"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.timezone.utc)
        rows.append(f"<item><title>{html.escape(title)}</title><link>{page}?{('imo=' + i['imo']) if i.get('imo') else ('mmsi=' + str(i['mmsi']))}</link>"
                    f"<guid isPermaLink=\"false\">{html.escape(i['id'])}</guid><pubDate>{format_datetime(when)}</pubDate>"
                    f"<description>{html.escape(desc)}</description></item>")
    write(OUT / "gof-alerts.xml", '<?xml version="1.0" encoding="UTF-8"?><rss version="2.0"><channel>'
          f"<title>Gulf of Finland Maritime Risk Monitor – alerts</title><link>{page}</link>"
          "<description>Shadow fleet and high-risk ship alerts in the Gulf of Finland (Black Sea Way OSINT)</description>"
          + "".join(rows) + "</channel></rss>")


def retired_redirects(cfg: dict) -> None:
    """FI/ET/LT versions were dropped: every old page forwards readers to the English one."""
    base = cfg["base_url"]
    en_dir = OUT / cfg["default_language"]
    for old in cfg.get("retired_languages", []):
        for f in en_dir.rglob("*.html"):
            rel = f.relative_to(en_dir).as_posix()
            target = f"{base}/{cfg['default_language']}/{rel.replace('index.html', '')}"
            write(OUT / old / rel, (
                '<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">'
                f'<title>{html.escape(cfg["name"])}</title><meta name="robots" content="noindex">'
                f'<link rel="canonical" href="{target}"><meta http-equiv="refresh" content="0; url={target}">'
                f'<script>location.replace("{target}" + location.hash)</script></head>'
                f'<body><p><a href="{target}">{html.escape(cfg["name"])} (English)</a></p></body></html>'))
        en_feed = OUT / f"feed-{cfg['default_language']}.xml"
        if en_feed.exists():  # old feed subscribers keep receiving news, now in English
            shutil.copy2(en_feed, OUT / f"feed-{old}.xml")


def rss_feed(cfg, posts, items, lang="en", name=None) -> str:
    """RSS 2.0 feed for one language: our articles plus external news whose headline is in that language."""
    base = cfg["base_url"]
    entries = []
    for p in posts[:20]:
        v = p["versions"][lang]
        d = dt.datetime.combine(p["date"], dt.time(8, 0), tzinfo=dt.timezone.utc)
        entries.append((d, v["title"], f"{base}/{lang}/articles/{p['slug']}.html", v["summary"], cfg["name"]))
    # FI/ET/LT have almost no native news, so their feeds fall back to English headlines
    fallback = lang not in cfg.get("core_languages", ["en"])

    def headline(i):
        t = i.get("titles", {})
        if i.get("lang") == lang or t.get(lang):
            return t.get(lang) or i["title"]
        if fallback and (i.get("lang") == "en" or t.get("en")):
            return t.get("en") or i["title"]
        return None

    news = [(i, headline(i)) for i in items]
    news = [(i, t) for i, t in news if t]
    for i, title in news[:40]:
        title = re.sub(r"^site\.[a-z0-9-]+(?=\S)", "", title.strip())  # scraped "site.bta…" prefixes
        entries.append((parse_iso(i["published"]), title, i["url"], i["source"], i["source"]))
    entries.sort(key=lambda e: e[0], reverse=True)
    esc = html.escape
    body = "".join(
        f"<item><title>{esc(t)}</title><link>{esc(u)}</link><guid isPermaLink=\"true\">{esc(u)}</guid>"
        f"<pubDate>{format_datetime(d)}</pubDate><description>{esc(s)}</description></item>"
        for d, t, u, s, src in entries)
    built = format_datetime(entries[0][0] if entries else now_utc())
    self_url = f"{base}/{name or f'feed-{lang}.xml'}"
    return ('<?xml version="1.0" encoding="UTF-8"?>\n'
            '<?xml-stylesheet type="text/css" href="/assets/feed.css"?>\n'
            '<rss version="2.0" xmlns:atom="http://www.w3.org/2005/Atom"><channel>'
            f"<title>{esc(cfg['name'])} ({lang.upper()})</title><link>{base}/{lang}/</link>"
            f'<atom:link href="{self_url}" rel="self" type="application/rss+xml"/>'
            f"<language>{lang}</language><lastBuildDate>{built}</lastBuildDate><ttl>60</ttl>"
            "<description>Black Sea and Baltic shipping, security and trade monitor</description>"
            f"<image><url>{base}/assets/logo-square.png</url><title>{esc(cfg['name'])} ({lang.upper()})</title><link>{base}/{lang}/</link></image>"
            f"{body}"
            # browsers no longer run XSLT; this XHTML script renders a readable page, feed readers ignore it
            '<script xmlns="http://www.w3.org/1999/xhtml" src="/assets/feed.js" defer="defer"></script>'
            "</channel></rss>\n")


def sitemap_xml(cfg, posts, news_updated, only=None, extra=None) -> str:
    """All pages in all languages, with hreflang alternates and last-modified dates."""
    base, langs = cfg["base_url"], cfg["languages"]
    now = news_updated or iso(now_utc())
    pages = [("", now, "hourly", "1.0"), ("news.html", now, "hourly", "0.9"),
             ("stats.html", now, "daily", "0.7"), ("articles/", now, "daily", "0.8"),
             ("about.html", None, "monthly", "0.4"), ("contact.html", None, "yearly", "0.3")]
    pages = [pg + (langs,) for pg in pages]
    # an article is listed only in the languages it actually exists in (untranslated copies are noindex)
    pages += [(f"articles/{p['slug']}.html", p["modified"], "weekly", "0.8",
               [l for l in langs if not p["versions"][l]["untranslated"]]) for p in posts]
    pages += [pg + (langs,) for pg in (extra or [])]
    out = []
    for path, lastmod, freq, prio, have in pages:
        alts = "".join(f'<xhtml:link rel="alternate" hreflang="{l}" href="{base}/{l}/{path}"/>' for l in have)
        alts += f'<xhtml:link rel="alternate" hreflang="x-default" href="{base}/{cfg["default_language"]}/{path}"/>'
        for l in ([only] if only else langs):
            if l not in have:
                continue
            out.append(f"<url><loc>{base}/{l}/{path}</loc>" + (f"<lastmod>{lastmod}</lastmod>" if lastmod else "")
                       + f"<changefreq>{freq}</changefreq><priority>{prio}</priority>{alts}</url>")
    return ('<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9" '
            'xmlns:xhtml="http://www.w3.org/1999/xhtml">' + "".join(out) + "</urlset>\n")


def news_sitemap_xml(cfg, posts, only=None) -> str:
    """Google News sitemap: our own articles from the last 2 days."""
    cutoff = dt.date.today() - dt.timedelta(days=2)
    out = []
    for p in posts:
        if p["date"] < cutoff:
            continue
        for l in ([only] if only else cfg["languages"]):
            v = p["versions"][l]
            if v["untranslated"]:
                continue
            out.append(f"<url><loc>{cfg['base_url']}/{l}/articles/{p['slug']}.html</loc><news:news>"
                       f"<news:publication><news:name>{cfg['name']}</news:name><news:language>{l}</news:language>"
                       f"</news:publication><news:publication_date>{p['date'].isoformat()}</news:publication_date>"
                       f"<news:title>{html.escape(v['title'])}</news:title></news:news></url>")
    return ('<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9" '
            'xmlns:news="http://www.google.com/schemas/sitemap-news/0.9">' + "".join(out) + "</urlset>\n")


if __name__ == "__main__":
    build()
