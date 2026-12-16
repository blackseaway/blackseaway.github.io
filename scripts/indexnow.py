"""Tell search engines (Bing, Yandex, Seznam, Naver, Yep via IndexNow) which pages are new or changed.

Runs after each deploy. It reads the live sitemap, compares every page's <lastmod> with what
was sent before (data/indexnow_state.json) and submits only new or changed pages.
Pages that change every hour (home, news) are re-sent at most once every RESEND_HOURS.
The key is public by design: search engines check it at https://<site>/<key>.txt.
"""
import datetime as dt
import json
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STATE = ROOT / "data" / "indexnow_state.json"
CFG = json.loads((ROOT / "config" / "site.json").read_text(encoding="utf-8"))
KEY = CFG["indexnow_key"]
ENDPOINT = "https://api.indexnow.org/indexnow"
RESEND_HOURS = 12
BATCH = 10000  # IndexNow limit per request


def parse_sitemap(xml: str) -> dict:
    """url -> lastmod ('' when the page has none)."""
    out = {}
    for block in re.findall(r"<url>(.*?)</url>", xml, re.S):
        loc = re.search(r"<loc>(.*?)</loc>", block)
        if loc:
            mod = re.search(r"<lastmod>(.*?)</lastmod>", block)
            out[loc.group(1).strip()] = mod.group(1).strip() if mod else ""
    return out


def pick(pages: dict, state: dict, now: dt.datetime) -> list:
    """Pages that are new, or whose lastmod changed and were not sent in the last RESEND_HOURS."""
    due = []
    for url, mod in pages.items():
        old = state.get(url)
        if old is None:
            due.append(url)
        elif old.get("lastmod") != mod:
            sent = dt.datetime.fromisoformat(old["sent"])
            if now - sent >= dt.timedelta(hours=RESEND_HOURS):
                due.append(url)
    return due


def main() -> int:
    base = CFG["base_url"]
    with urllib.request.urlopen(f"{base}/sitemap.xml", timeout=30) as r:
        pages = parse_sitemap(r.read().decode("utf-8"))
    if not pages:
        print("[indexnow] empty sitemap, nothing to do")
        return 0
    state = json.loads(STATE.read_text(encoding="utf-8")) if STATE.exists() else {}
    now = dt.datetime.now(dt.timezone.utc).replace(microsecond=0)
    due = pick(pages, state, now)
    if not due:
        print("[indexnow] nothing new or changed")
        return 0
    host = re.sub(r"^https?://", "", base).split("/")[0]
    for i in range(0, len(due), BATCH):
        chunk = due[i:i + BATCH]
        body = json.dumps({"host": host, "key": KEY, "keyLocation": f"{base}/{KEY}.txt",
                           "urlList": chunk}).encode("utf-8")
        req = urllib.request.Request(ENDPOINT, data=body, method="POST",
                                     headers={"Content-Type": "application/json; charset=utf-8"})
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                code = r.status
        except urllib.error.HTTPError as e:
            code = e.code
        print(f"[indexnow] sent {len(chunk)} urls -> HTTP {code}")
        if code not in (200, 202):
            # 403: key not found yet (site not deployed), 422: urls do not match host, 429: too many requests
            return 0
        for url in chunk:
            state[url] = {"lastmod": pages[url], "sent": now.isoformat()}
    # forget pages that left the sitemap
    state = {u: v for u, v in state.items() if u in pages}
    STATE.write_text(json.dumps(state, indent=0, sort_keys=True) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
