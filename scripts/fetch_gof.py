"""Gulf of Finland Maritime Risk Monitor: hourly data collection.

Sources: Fintraffic Digitraffic Marine AIS (CC BY 4.0), OpenSanctions maritime export (CC BY-NC 4.0),
GPSJam.org daily interference map, editor-maintained config/gof_vessel_facts.csv.

Working state (90-day tracks) lives in gof_cache/ (kept between runs by actions/cache).
The incident archive and passage log are committed in data/.
Personal data: none. Crew lists are never collected; captain links are URLs to public registry records only.
"""
from __future__ import annotations

import csv
import datetime as dt
import gzip
import io
import json
import os
import statistics
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import CONFIG, DATA, ROOT, load_json, save_json  # noqa: E402
import gof_score as g  # noqa: E402

CACHE = ROOT / "gof_cache"
DT = "https://meri.digitraffic.fi/api/ais/v1"
UA = "BlackSeaWay/1.0 (+https://blackseaway.github.io/)"
DAY = 86400


def log(*a):
    print("[gof]", *a, flush=True)


def get(url, timeout=60, tries=2) -> bytes:
    last = None
    for n in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA, "Digitraffic-User": "BlackSeaWay/1.0",
                                                       "Accept-Encoding": "gzip"})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                data = r.read()
                if r.headers.get("Content-Encoding") == "gzip" or data[:2] == b"\x1f\x8b":
                    data = gzip.decompress(data)
                return data
        except Exception as e:  # noqa: BLE001
            last = e
            time.sleep(3 * (n + 1))
    raise last


def iso(ts: float) -> str:
    return dt.datetime.fromtimestamp(ts, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ---------- reference data ----------

def load_facts() -> dict:
    out = {}
    p = CONFIG / "gof_vessel_facts.csv"
    if not p.exists():
        return out
    with open(p, encoding="utf-8") as f:
        for r in csv.DictReader(f):
            imo = (r.get("imo") or "").strip()
            if not imo:
                continue
            yn = lambda s: True if (s or "").strip().lower() in ("yes", "true", "1") else (False if (s or "").strip().lower() in ("no", "false", "0") else None)  # noqa: E731
            out[imo] = {
                "build_year": int(r["build_year"]) if (r.get("build_year") or "").strip().isdigit() else None,
                "deadweight_t": int(r["deadweight_t"]) if (r.get("deadweight_t") or "").strip().isdigit() else None,
                "ice_class": (r.get("ice_class") or "").strip(),
                "ig_pi": yn(r.get("ig_pi")),
                "owner_manager_sanctioned": yn(r.get("owner_manager_sanctioned")) is True,
                "captain_links": [u for u in (r.get("captain_registry_url") or "").split() if u.startswith("http")],
                "source_url": (r.get("source_url") or "").strip(),
                "note": (r.get("note") or "").strip(),
                "photo_url": (r.get("photo_url") or "").strip(),
                "photo_credit": (r.get("photo_credit") or "").strip(),
            }
    return out


PROGRAMS = {"eu_": "EU", "gb_": "UK", "us_": "US", "ua_": "UA", "ca_": "CA", "ch_": "CH", "au_": "AU", "nz_": "NZ", "jp_": "JP"}


def merge_rec(old: dict | None, new: dict) -> dict:
    """The export can hold several rows for one IMO/MMSI (e.g. a sanctions entry and a plain registry entry).
    Keep everything: union of programs and risk topics, and the sanctioned row's name, URL and flag."""
    if not old:
        return new
    main, other = (old, new) if (old["programs"] or not new["programs"]) else (new, old)
    risk = ";".join(sorted({t for x in (old["risk"], new["risk"]) for t in x.split(";") if t}))
    progs = sorted(set(old["programs"]) | set(new["programs"]))
    if len(progs) > 1 and "other" in progs:
        progs.remove("other")
    return dict(main, risk=risk, programs=progs, gur=old["gur"] or new["gur"], flag=main["flag"] or other["flag"],
                aliases=(main["aliases"] or other["aliases"])[:200])


def load_sanctions(now: float) -> dict:
    """{'imo': {...}, 'mmsi': {...}} from the OpenSanctions maritime export, refreshed once a day."""
    path = CACHE / "sanctions.json"
    cached = load_json(path, {}) or {}
    if cached.get("fetched", 0) > now - DAY and cached.get("imo") and cached.get("v") == 2:
        return cached
    cfg = load_json(CONFIG / "gof.json")
    try:
        idx = json.loads(get(cfg["sanctions_source"]))
        url = next(r["url"] for r in idx.get("resources", []) if r.get("name", "").endswith("maritime.csv"))
        raw = get(url, timeout=120).decode("utf-8", "replace")
    except Exception as e:  # noqa: BLE001
        log("sanctions download failed:", e, "- using cached copy" if cached else "")
        return cached or {"imo": {}, "mmsi": {}}
    by_imo, by_mmsi, risks = {}, {}, {}
    for r in csv.DictReader(io.StringIO(raw)):
        if (r.get("type") or "").upper() != "VESSEL":
            continue
        risk = (r.get("risk") or "").strip()
        risks[risk] = risks.get(risk, 0) + 1
        ds = [d.strip() for d in (r.get("datasets") or "").replace(",", ";").split(";") if d.strip()]
        # programs count only for real sanctions; detention or watchlist mentions are shown but not scored
        progs = sorted({lab for d in ds for pre, lab in PROGRAMS.items() if d.startswith(pre)}) if "sanction" in risk else []
        if "sanction" in risk and not progs:
            progs = ["other"]
        rec = {"name": r.get("caption", ""), "risk": risk, "programs": progs, "flag": (r.get("flag") or "").upper(),
               "url": r.get("url", ""), "gur": any(d.startswith("ua_war_sanctions") for d in ds),
               "aliases": (r.get("aliases") or "")[:200]}
        imo = "".join(ch for ch in (r.get("imo") or "") if ch.isdigit())
        if len(imo) == 7:
            by_imo[imo] = merge_rec(by_imo.get(imo), rec)
        for m in (r.get("mmsi") or "").replace(",", ";").split(";"):
            m = m.strip()
            if m.isdigit():
                by_mmsi[m] = merge_rec(by_mmsi.get(m), rec)
    log(f"sanctions: {len(by_imo)} vessels with IMO, {len(by_mmsi)} with MMSI; risk values {risks}")
    out = {"v": 2, "fetched": now, "source": url, "imo": by_imo, "mmsi": by_mmsi}
    save_json(path, out)
    return out



DATE_DATASETS = ["eu_journal_sanctions", "gb_fcdo_sanctions", "us_ofac_sdn", "ca_dfatd_sema_sanctions", "ch_seco_sanctions",
                 "au_dfat_sanctions", "nz_russia_sanctions", "jp_mof_sanctions", "ua_war_sanctions"]


def _imo(x: str) -> str:
    d = "".join(ch for ch in str(x) if ch.isdigit())
    return d if len(d) == 7 else ""


def load_sanction_dates(now: float) -> dict:
    """{'imo': {imo: {program: {'since', 'until'}}}, 'mmsi': {...}}: listing dates from each list's OpenSanctions
    export (targets.nested.json), refreshed once a day. 'until' is set only when the list itself gives an end date."""
    path = CACHE / "sanction_dates.json"
    cached = load_json(path, {}) or {}
    if cached.get("fetched", 0) > now - DAY and cached.get("imo"):
        return cached
    cfg = load_json(CONFIG / "gof.json")
    base = cfg["sanctions_source"].split("/maritime/")[0]
    by_imo, by_mmsi, ok = {}, {}, 0

    def put(store, key, prog, since, until):
        cur = store.setdefault(key, {}).get(prog)
        if not cur:
            store[key][prog] = {"since": since, "until": until}
            return
        if since and (not cur["since"] or since < cur["since"]):
            cur["since"] = since
        # still listed by any record -> no end date
        cur["until"] = None if (cur["until"] is None or until is None) else max(cur["until"], until)

    for ds in cfg.get("sanction_date_datasets", DATE_DATASETS):
        prog = next((lab for pre, lab in PROGRAMS.items() if ds.startswith(pre)), "other")
        try:
            idx = json.loads(get(f"{base}/{ds}/index.json"))
            url = next(r["url"] for r in idx.get("resources", []) if r.get("name") == "targets.nested.json")
            raw = get(url, timeout=300)
        except Exception as e:  # noqa: BLE001
            log(f"sanction dates: {ds} unavailable: {e}")
            continue
        ok += 1
        for line in raw.splitlines():
            if b'"Vessel"' not in line:
                continue
            try:
                e = json.loads(line)
            except ValueError:
                continue
            if e.get("schema") != "Vessel":
                continue
            pr = e.get("properties", {})
            dates, ends = [], []
            for sn in pr.get("sanctions", []) or []:
                sp = sn.get("properties", {}) if isinstance(sn, dict) else {}
                dates += [d[:10] for d in (sp.get("startDate", []) + sp.get("listingDate", [])) if d]
                ends += [d[:10] for d in sp.get("endDate", []) if d]
            since = min(dates) if dates else (e.get("first_seen") or "")[:10] or None
            until = max(ends) if ends and len(ends) >= len(pr.get("sanctions", []) or []) else None
            for x in pr.get("imoNumber", []) or []:
                if _imo(x):
                    put(by_imo, _imo(x), prog, since, until)
            for m in pr.get("mmsi", []) or []:
                if str(m).isdigit():
                    put(by_mmsi, str(m), prog, since, until)
    if not ok:
        return cached or {"imo": {}, "mmsi": {}}
    log(f"sanction dates: {ok} lists, {len(by_imo)} vessels with IMO")
    out = {"fetched": now, "imo": by_imo, "mmsi": by_mmsi}
    save_json(path, out)
    return out


def update_sanction_history(sanctions: dict, dates: dict, now: float) -> dict:
    """data/gof_sanction_history.json keeps every ship ever seen on a sanctions list, so a ship that was delisted
    (or dropped from an export) is still marked. Keyed by IMO, or 'mmsi:<n>' when there is no IMO."""
    path = DATA / "gof_sanction_history.json"
    hist = load_json(path, {}) or {}
    ships = hist.setdefault("ships", {})
    today = iso(now)[:10]
    fresh = sanctions.get("fetched", 0) > now - 3600  # the lists were downloaded in this run
    current = {}
    for kind, src in (("imo", sanctions.get("imo", {})), ("mmsi", sanctions.get("mmsi", {}))):
        for k, rec in src.items():
            if rec.get("programs"):
                key = k if kind == "imo" else f"mmsi:{k}"
                current[key] = rec
    # lists that publish ended listings: those ships were sanctioned too
    for kind, src in (("imo", dates.get("imo", {})), ("mmsi", dates.get("mmsi", {}))):
        for k, progs in src.items():
            key = k if kind == "imo" else f"mmsi:{k}"
            if key not in current and key not in ships:
                current[key] = {"name": "", "programs": [], "_dates_only": True}
    for key, rec in current.items():
        h = ships.setdefault(key, {"name": rec.get("name", ""), "programs": {}})
        dd = (dates.get("imo", {}).get(key) if not key.startswith("mmsi:") else dates.get("mmsi", {}).get(key[5:])) or {}
        if rec.get("_dates_only"):
            for p, d in dd.items():
                h["programs"].setdefault(p, {"since": d.get("since"), "until": d.get("until"), "noted": today})
            continue
        for p in rec["programs"]:
            e = h["programs"].setdefault(p, {"since": None, "until": None, "noted": today})
            d = dd.get(p) or {}
            if d.get("since") and (not e["since"] or d["since"] < e["since"]):
                e["since"] = d["since"]
            e["until"] = d.get("until")
            e.pop("delisted", None)
        # lists that name the ship by IMO in their own export, even if the merged CSV row lacks the IMO
        for p, d in dd.items():
            if p not in rec["programs"]:
                h["programs"].setdefault(p, {"since": d.get("since"), "until": d.get("until"), "noted": today})
    if fresh:
        for key, h in ships.items():
            if (current.get(key) or {}).get("_dates_only"):
                continue
            dd = (dates.get("imo", {}).get(key) if not key.startswith("mmsi:") else dates.get("mmsi", {}).get(key[5:])) or {}
            cur = set((current.get(key) or {}).get("programs", [])) | {p for p, d in dd.items() if not d.get("until")}
            for p, e in h["programs"].items():
                if p not in cur and not e.get("until") and not e.get("delisted"):
                    e["delisted"] = today
    hist.update({"updated": today, "note": "Every vessel ever seen on a sanctions list (OpenSanctions). "
                 "since = listing date given by the list; until = end date given by the list; "
                 "delisted = date the ship disappeared from the list in our daily check."})
    save_json(path, hist)
    return ships


def sanction_history_for(ships: dict, imo: str, mmsi: str) -> list[dict]:
    h = ships.get(imo) if imo else None
    h = h or ships.get(f"mmsi:{mmsi}") or {}
    out = [{"p": p, "since": e.get("since"), "until": e.get("until") or e.get("delisted")} for p, e in h.get("programs", {}).items()]
    return sorted(out, key=lambda x: (x["since"] or "9999", x["p"]))

def load_jamming(now: float, bbox: dict) -> dict:
    """GPSJam.org daily hexes (H3 res 4) inside the bbox with >2% of aircraft reporting bad navigation."""
    path = CACHE / "jamming.json"
    cached = load_json(path, {}) or {}
    day = (dt.datetime.fromtimestamp(now, dt.timezone.utc).date() - dt.timedelta(days=1)).isoformat()
    if cached.get("date") == day:
        return cached
    try:
        import h3  # noqa: PLC0415
    except ImportError:
        log("h3 not installed: GPS jamming layer skipped")
        return cached
    try:
        raw = get(f"https://gpsjam.org/data/{day}-h3_4.csv", timeout=60).decode()
    except Exception as e:  # noqa: BLE001
        log("gpsjam download failed:", e)
        return cached
    cells = []
    for r in csv.DictReader(io.StringIO(raw)):
        try:
            good, bad = int(r["count_good_aircraft"]), int(r["count_bad_aircraft"])
            lat, lon = h3.cell_to_latlng(r["hex"])
        except Exception:  # noqa: BLE001
            continue
        if not (bbox["lat_min"] - 1 <= lat <= bbox["lat_max"] + 1 and bbox["lon_min"] - 1 <= lon <= bbox["lon_max"] + 1):
            continue
        share = bad / max(1, good + bad)
        if share > 0.02 and good + bad >= 3:
            cells.append({"share": round(share, 3), "poly": [[round(a, 3), round(b, 3)] for a, b in h3.cell_to_boundary(r["hex"])]})
    out = {"date": day, "cells": cells}
    save_json(path, out)
    log(f"gpsjam {day}: {len(cells)} hexes with interference")
    return out


# ---------- main ----------

def main():
    cfg = load_json(CONFIG / "gof.json")
    th, bbox = cfg["thresholds"], cfg["bbox"]
    ports, cables = cfg["russian_ports"], cfg["cables"]
    now = time.time()
    today = dt.datetime.fromtimestamp(now, dt.timezone.utc)
    CACHE.mkdir(exist_ok=True)

    state = load_json(CACHE / "state.json", {}) or {}
    first_run = not state.get("vessels")
    vessels = state.setdefault("vessels", {})
    archive = load_json(DATA / "gof_incidents.json", {"items": []}) or {"items": []}
    passages = load_json(DATA / "gof_passages.json", {"items": []}) or {"items": []}
    known_ids = {i["id"] for i in archive["items"]}
    new_incidents = []

    facts = load_facts()
    sanctions = load_sanctions(now)
    sanc_dates = load_sanction_dates(now)
    sanc_hist = update_sanction_history(sanctions, sanc_dates, now)
    watch = {}
    for w in cfg.get("watchlist", []):
        for k in ("imo", "mmsi"):
            if w.get(k):
                watch[str(w[k])] = w.get("note", "")
    jamming = load_jamming(now, bbox)

    try:
        locs = json.loads(get(f"{DT}/locations"))["features"]
        meta = {m["mmsi"]: m for m in json.loads(get(f"{DT}/vessels", timeout=120))}
    except Exception as e:  # noqa: BLE001
        log("Digitraffic AIS unavailable:", e)
        state["feed"] = {"ok": False, "checked": iso(now), "error": str(e)[:200]}
        save_json(CACHE / "state.json", state)
        write_public(cfg, state, archive, passages, jamming, now)
        return
    log(f"digitraffic: {len(locs)} positions, {len(meta)} vessel records")

    # feed health: freshness of everything we hear inside the box
    ages = [(now - f["properties"]["timestampExternal"] / 1000) / 60 for f in locs
            if g.in_bbox(f["geometry"]["coordinates"], bbox)]
    med_age = statistics.median(ages) if ages else 999
    feed_ok = len(ages) > 50 and med_age < 20
    state["feed"] = {"ok": feed_ok, "checked": iso(now), "median_age_min": round(med_age, 1), "heard": len(ages)}

    def incident(kind, v, detail="", alert=True, key=None, t=None):
        t = t or now
        iid = f"{kind}-{v['mmsi']}-{key or int(t // 3600)}"
        if iid in known_ids:
            return
        known_ids.add(iid)
        rec = {"id": iid, "type": kind, "t": iso(t), "mmsi": v["mmsi"], "imo": v.get("imo") or "", "name": v.get("name") or "",
               "score": v.get("score", 0), "tier": v.get("tier", "green"), "lon": v["pos"][0], "lat": v["pos"][1],
               "detail": detail, "alert": alert}
        archive["items"].append(rec)
        new_incidents.append(rec)

    spoof_count = 0
    seen = set()
    for f in locs:
        p = f["properties"]
        mmsi = str(f.get("mmsi") or p.get("mmsi"))
        lon, lat = f["geometry"]["coordinates"][:2]
        ts = p["timestampExternal"] / 1000
        if not g.in_bbox([lon, lat], bbox) or now - ts > 6 * 3600:
            continue
        m = meta.get(int(mmsi), {})
        imo = str(m.get("imo") or "") if m.get("imo") else ""
        stype = int(m.get("shipType") or 0)
        sanc = sanctions.get("imo", {}).get(imo) or sanctions.get("mmsi", {}).get(mmsi)
        on_watch = imo in watch or mmsi in watch
        ever = bool(imo and imo in sanc_hist) or f"mmsi:{mmsi}" in sanc_hist
        if not (80 <= stype <= 89 or on_watch or sanc or ever or mmsi in vessels):
            continue
        seen.add(mmsi)
        v = vessels.setdefault(mmsi, {"mmsi": mmsi, "first_seen": iso(ts), "track": [], "gaps": [], "open": {}})
        mid, flag = g.flag_from_mmsi(mmsi)
        dr = m.get("draught")
        v.update({"imo": imo, "name": (m.get("name") or v.get("name") or "").strip(), "callsign": m.get("callSign") or "",
                  "ship_type": stype, "flag": flag, "mid": mid, "destination": (m.get("destination") or "").strip(),
                  "draught": round(dr / 10, 1) if dr else v.get("draught"), "watch": watch.get(imo) or watch.get(mmsi) or "",
                  "sog": p.get("sog"), "cog": p.get("cog"), "heading": p.get("heading") if p.get("heading") not in (None, 511) else None,
                  "nav_stat": p.get("navStat"), "last_seen": iso(ts)})
        v["sanctions"] = (sanc or {}).get("programs", [])
        v["sanction_history"] = sanction_history_for(sanc_hist, imo, mmsi)
        # current = in the merged list now, or named by a list's own export with no end date
        v["sanctions"] = sorted(set(v["sanctions"]) | {h["p"] for h in v["sanction_history"] if not h["until"]})
        v["sanctions_ever"] = sorted(set(v["sanctions"]) | {h["p"] for h in v["sanction_history"]})
        v["sanction_rec"] = {k: sanc.get(k) for k in ("name", "risk", "url", "flag", "gur", "aliases")} if sanc else None
        fx = facts.get(imo, {})
        v["facts"] = fx
        reasons = []
        if mid in cfg.get("false_flag_mids", {}):
            reasons.append(f"MMSI country code {mid} ({cfg['false_flag_mids'][mid]}) has no open ship register")
        v["false_flag"], v["false_flag_reason"] = bool(reasons), "; ".join(reasons)
        # flag change is a warning only (registry data can lag behind a legal re-flagging)
        rf = (sanc or {}).get("flag", "")[:2].upper()
        v["flag_warning"] = f"AIS flag {flag} differs from the flag in sanctions records ({rf})" if rf and flag and rf != flag else ""
        risk = (sanc or {}).get("risk", "")
        v["tags"] = [t for t, hit in (("shadow_fleet", "mare.shadow" in risk), ("detained", "mare.detained" in risk),
                                      ("watchlist", "reg.warn" in risk or "poi" in risk)) if hit]

        # anti-spoofing and track
        last = next((pt for pt in reversed(v["track"]) if not pt[5]), None)
        prev_t = v["track"][-1][0] if v["track"] else None
        spoof = 0
        prv = v["track"][-1] if v["track"] else None
        lim = th["spoof_speed_kn"]
        if last and ts > last[0] and g.implied_speed_kn([last[1], last[2]], last[0], [lon, lat], ts) > lim \
                and not (prv and prv[5] and ts > prv[0] and g.implied_speed_kn([prv[1], prv[2]], prv[0], [lon, lat], ts) <= lim):
            # a jump is spoofing unless the new point agrees with the previous (flagged) one: then the ship really moved
            spoof = 1
            spoof_count += 1
        if prev_t is None or ts > prev_t:
            v["track"].append([int(ts), round(lon, 4), round(lat, 4), p.get("sog"), p.get("cog"), spoof])
        prev_pos = [last[1], last[2]] if last else None
        if not spoof:
            v["pos"] = [round(lon, 4), round(lat, 4)]
            v["ts"] = int(ts)
        else:
            v.setdefault("pos", [round(lon, 4), round(lat, 4)])
            v.setdefault("ts", int(ts))

        # gap closed: AIS back after a dark period
        if v["open"].get("dark"):
            gap_h = (ts - v["open"]["dark"]) / 3600
            v["open"].pop("dark")
            if gap_h >= th["ais_gap_hours"]:
                v["gaps"].append(int(ts))
            incident("AIS_RESTORED", v, f"AIS back after {gap_h:.1f} h", alert=False, key=int(ts))
        elif prev_t and ts - prev_t > th["ais_gap_hours"] * 3600 and last and coverage_ok(cfg, [last[1], last[2]]):
            v["gaps"].append(int(ts))

        # risk score
        score_in = dict(v, **{k: fx.get(k) for k in ("build_year", "ice_class", "ig_pi", "owner_manager_sanctioned", "captain_links")})
        score_in["ais_gaps_30d"] = sum(1 for t in v["gaps"] if t > now - 30 * DAY)
        prev_tier = v.get("tier")
        v["score"], v["breakdown"] = g.score_vessel(score_in, cfg, today.month, today.year)
        v["tier"] = g.tier(v["score"])
        risky = v["score"] >= th["alert_tier_min"]

        if spoof:
            incident("SPOOFING", v, f"position jump implies > {th['spoof_speed_kn']} kn", alert=False, key=int(ts // (6 * 3600)))

        # gate crossing: entry / exit
        cross = g.gate_crossing(prev_pos, [lon, lat], cfg["gate"]["line"]) if not spoof else None
        if cross == "in":
            v["entry"] = {"t": int(ts), "draught": v.get("draught")}
            v["exit_noted"] = False
            v["visited_port"] = None
            v["laden"] = False
            v["open"].pop("course_ru", None)
            eta = eta_hours(cfg, v)
            passages["items"].append({"t": iso(ts), "dir": "in", "mmsi": mmsi, "imo": imo, "name": v["name"], "score": v["score"], "tier": v["tier"]})
            if v["tier"] == "red":
                incident("ENTRY_RED", v, f"entered the Gulf; ETA Helsinki–Tallinn line ~{eta:.0f} h" if eta else "entered the Gulf", key=int(ts))
        elif cross == "out":
            ent = v.get("entry") or {}
            laden = bool(ent.get("draught") and v.get("draught") and v["draught"] - ent["draught"] > th["laden_draught_increase_m"])
            passages["items"].append({"t": iso(ts), "dir": "out", "mmsi": mmsi, "imo": imo, "name": v["name"], "score": v["score"],
                                      "tier": v["tier"], "laden": laden, "port": v.get("visited_port"),
                                      "ig_pi": fx.get("ig_pi"), "dwt": fx.get("deadweight_t")})
            v["entry"] = None
            v["exit_noted"] = True
        elif not v.get("entry") and not v.get("exit_noted"):
            v["entry"] = {"t": int(ts), "draught": v.get("draught"), "partial": True}

        zone = g.port_zone([lon, lat], ports)
        if zone:
            v["visited_port"] = zone
        ent = v.get("entry") or {}
        v["laden"] = bool(ent.get("draught") and v.get("draught") and v["draught"] - ent["draught"] > th["laden_draught_increase_m"])
        v["inferred_destination"] = infer_destination(v, ports, zone)

        if risky and not v["open"].get("course_ru") and v["inferred_destination"].get("russian"):
            v["open"]["course_ru"] = int(ts)
            incident("COURSE_RU", v, f"heading for {v['inferred_destination']['name']}", key=int(ts // DAY))
        # a ship that turns red only because an old listing was found (data fix, history) is not news
        old_listing = any(h["since"] and h["since"] < iso(now - 7 * DAY)[:10] for h in v.get("sanction_history", []))
        if risky and prev_tier and prev_tier != "red" and v["tier"] == "red" and not old_listing:
            incident("TIER_RED", v, "risk score rose to critical", key=int(ts // DAY))

        sog = p.get("sog") or 0
        near = next((c for c in cables if g.dist_to_line_km([lon, lat], c["line"]) <= c["buffer_km"]), None)
        if risky and near and sog < th["loiter_speed_kn"] and not zone:
            if not v["open"].get("loiter"):
                v["open"]["loiter"] = int(ts)
                incident("CABLE_LOITER", v, f"{sog:.1f} kn over {near['name']}", key=int(ts))
        else:
            v["open"].pop("loiter", None)
        fc = cfg["ferry_corridor"]
        if risky and g.dist_to_line_km([lon, lat], fc["line"]) <= fc["buffer_km"]:
            incident("FERRY_CORRIDOR", v, f"crossing the {fc['name']}", key=int(ts // (12 * 3600)))

    # dark vessels: tracked, risky, last heard inside coverage, nothing for > 90 min while the feed is healthy
    for mmsi, v in vessels.items():
        if mmsi in seen or not v.get("ts") or v.get("open", {}).get("dark"):
            continue
        age_min = (now - v["ts"]) / 60
        if feed_ok and v.get("score", 0) >= th["alert_tier_min"] and age_min > th["dark_minutes"] and age_min < 12 * 60 \
                and coverage_ok(cfg, v["pos"]) and not g.port_zone(v["pos"], ports) and (v.get("sog") or 0) > 0.5:
            v["open"]["dark"] = v["ts"]
            incident("DARK_VESSEL", v, f"no AIS for {age_min:.0f} min", key=v["ts"])

    if spoof_count >= 3:
        incident("SPOOFING_SPIKE", {"mmsi": "all", "pos": [26.0, 59.9]}, f"{spoof_count} impossible position jumps this hour", key=int(now // 3600))

    # prune: 90-day tracks, forget vessels unseen for 90 days
    keep = now - th["track_days"] * DAY
    for mmsi in list(vessels):
        v = vessels[mmsi]
        v["track"] = [pt for pt in v["track"] if pt[0] >= keep]
        v["gaps"] = [t for t in v["gaps"] if t >= keep]
        if not v["track"]:
            vessels.pop(mmsi)
    passages["items"] = [x for x in passages["items"] if x["t"] >= iso(now - 400 * DAY)]

    update_weeks(vessels, seen, now)
    state["updated"] = iso(now)
    save_json(CACHE / "state.json", state)
    archive["items"].sort(key=lambda x: x["t"])
    save_json(DATA / "gof_incidents.json", archive)
    save_json(DATA / "gof_passages.json", passages)
    write_public(cfg, state, archive, passages, jamming, now)
    log(f"tracked {len(seen)} vessels in the Gulf now ({sum(1 for m in seen if vessels[m]['tier'] == 'red')} red), "
        f"{len(new_incidents)} new incidents, feed ok={feed_ok} (median age {med_age:.1f} min)")
    if not first_run:
        notify([i for i in new_incidents if i["alert"]], cfg)


def week_id(ts: float) -> str:
    y, w, _ = dt.datetime.fromtimestamp(ts, dt.timezone.utc).isocalendar()
    return f"{y}-W{w:02d}"


def update_weeks(vessels, seen, now):
    """data/gof_weeks.json: every tracked ship seen in each ISO week (last 12 weeks)."""
    path = DATA / "gof_weeks.json"
    weeks = load_json(path, {}) or {}
    wk = weeks.setdefault(week_id(now), {})
    for m in seen:
        v = vessels[m]
        rec = wk.get(m) or {"first": iso(now)}
        d = v.get("inferred_destination") or {}
        rec.update({"name": v.get("name"), "imo": v.get("imo"), "flag": v.get("flag"), "score": v.get("score"),
                    "tier": v.get("tier"), "sanctions": v.get("sanctions"), "sanctions_ever": v.get("sanctions_ever"), "tags": v.get("tags", []),
                    "dest": d.get("name") if d.get("russian") else rec.get("dest"), "last": iso(now),
                    "laden": bool(v.get("laden")) or rec.get("laden", False)})
        wk[m] = rec
    for k in sorted(weeks)[:-12]:
        weeks.pop(k)
    save_json(path, weeks)


def coverage_ok(cfg, pos) -> bool:
    c = cfg["coverage"]
    return c["lon_min"] <= pos[0] <= c["lon_max"]


def eta_hours(cfg, v):
    ref = cfg["eta_reference"]["lon"]
    sog = v.get("sog") or 0
    if sog < 2 or v["pos"][0] >= ref:
        return None
    return g.km(v["pos"], [ref, v["pos"][1]]) / (sog * 1.852)


def infer_destination(v, ports, zone) -> dict:
    by_id = {p["id"]: p for p in ports}
    if zone:
        return {"name": by_id[zone]["name"], "russian": True, "how": "in port area"}
    dp = g.destination_port(v.get("destination"), ports)
    if dp:
        return {"name": by_id[dp]["name"], "russian": True, "how": "AIS destination"}
    cog, sog, pos = v.get("cog") or 0, v.get("sog") or 0, v.get("pos") or [0, 0]
    if pos[0] > 26.0 and sog > 3 and 30 <= cog <= 150:
        near = min(ports, key=lambda p: g.km(pos, p["center"]))
        return {"name": near["name"], "russian": True, "how": "course and position"}
    if v.get("visited_port") and 200 <= cog <= 330:
        return {"name": f"outbound from {by_id[v['visited_port']]['name']}", "russian": False, "how": "track"}
    return {"name": v.get("destination") or "?", "russian": False, "how": "AIS destination"}


def write_public(cfg, state, archive, passages, jamming, now):
    """Small JSON files the monitor page reads; copied into _site by build.py."""
    vessels = state.get("vessels", {})
    cur = []
    for v in vessels.values():
        if not v.get("ts") or now - v["ts"] > 12 * 3600 or not g.in_bbox(v["pos"], cfg["bbox"]):
            continue
        fx = v.get("facts") or {}
        cur.append({k: v.get(k) for k in ("mmsi", "imo", "name", "callsign", "ship_type", "flag", "destination", "draught",
                                           "sog", "cog", "heading", "pos", "ts", "score", "tier", "breakdown", "sanctions", "sanctions_ever", "sanction_history",
                                           "sanction_rec", "false_flag_reason", "flag_warning", "tags", "watch", "laden", "visited_port",
                                           "inferred_destination", "first_seen")}
                   | {"dark": bool(v.get("open", {}).get("dark")), "facts": fx,
                      "entry": v.get("entry"), "gaps_30d": sum(1 for t in v.get("gaps", []) if t > now - 30 * DAY)})
    cur.sort(key=lambda x: -(x.get("score") or 0))
    inc = [i for i in archive["items"] if i["t"] >= iso(now - 90 * DAY)][-600:]

    def window(days):
        lo = iso(now - days * DAY)
        ins = [p for p in passages["items"] if p["t"] >= lo and p["dir"] == "in"]
        outs = [p for p in passages["items"] if p["t"] >= lo and p["dir"] == "out"]
        laden_unins = [p for p in outs if p.get("laden") and p.get("ig_pi") is not True]
        red_ships = sum(1 for v in vessels.values() if v.get("tier") == "red" and (v.get("last_seen") or "") >= lo)
        return {"red_ships": red_ships, "laden": sum(1 for p in outs if p.get("laden")), "entries": len(ins), "entries_risky": sum(1 for p in ins if p["score"] >= 30),
                "entries_red": sum(1 for p in ins if p["tier"] == "red"),
                "laden_uninsured": len(laden_unins),
                "laden_uninsured_t": sum(int(p["dwt"] * 0.9) for p in laden_unins if p.get("dwt")),
                "dark": sum(1 for i in archive["items"] if i["t"] >= lo and i["type"] == "DARK_VESSEL"),
                "cable": sum(1 for i in archive["items"] if i["t"] >= lo and i["type"] == "CABLE_LOITER")}

    pub = {"updated": iso(now), "feed": state.get("feed", {}), "since": min((v.get("first_seen") for v in vessels.values()), default=None),
           "vessels": cur, "incidents": inc, "stats": {"week": window(7), "month": window(30)},
           "layers": {"gate": cfg["gate"], "ferry": cfg["ferry_corridor"], "cables": cfg["cables"],
                      "ports": cfg["russian_ports"], "jamming": jamming}, "bbox": cfg["bbox"],
           "telegram": cfg.get("telegram_channel", "")}
    tracks = {}
    for v in vessels.values():
        if (v.get("score") or 0) >= 30 or (v.get("ts") and now - v["ts"] < 12 * 3600):
            tracks[v["mmsi"]] = [[p[0], p[1], p[2], p[5]] for p in v["track"]]
    out = CACHE / "public"
    out.mkdir(parents=True, exist_ok=True)
    (out / "gof.json").write_text(json.dumps(pub, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    (out / "gof-tracks.json").write_text(json.dumps(tracks, separators=(",", ":")), encoding="utf-8")


LABEL = {"ENTRY_RED": "🔴 Critical-risk vessel entered the Gulf of Finland", "COURSE_RU": "➡️ Risk vessel heading for a Russian port",
         "CABLE_LOITER": "⚠️ Slow movement over undersea infrastructure", "DARK_VESSEL": "⚫ Dark vessel: AIS signal lost",
         "SPOOFING_SPIKE": "📡 GPS spoofing spike", "TIER_RED": "🔴 Vessel moved to critical risk",
         "FERRY_CORRIDOR": "⛴ Risk vessel in the Helsinki–Tallinn ferry corridor"}


def notify(items, cfg):
    if not items:
        return
    page = "https://blackseaway.github.io/en/gulf-of-finland.html"
    tok, chat = os.environ.get("TELEGRAM_BOT_TOKEN"), os.environ.get("TELEGRAM_CHAT_ID")
    if tok and chat:
        for i in items[:10]:
            text = (f"<b>{LABEL.get(i['type'], i['type'])}</b>\n{i['name'] or 'MMSI ' + str(i['mmsi'])}"
                    f"{' · IMO ' + i['imo'] if i['imo'] else ''}\nRisk {i['score']}/100 ({i['tier']})\n{i['detail']}\n"
                    f"<a href=\"{page}?{'imo=' + i['imo'] if i['imo'] else 'mmsi=' + str(i['mmsi'])}\">Map and dossier</a>")
            try:
                data = urllib.parse.urlencode({"chat_id": chat, "text": text, "parse_mode": "HTML",
                                               "disable_web_page_preview": "true"}).encode()
                urllib.request.urlopen(f"https://api.telegram.org/bot{tok}/sendMessage", data, timeout=20).read()
            except Exception as e:  # noqa: BLE001
                log("telegram failed:", e)
    hook = os.environ.get("GOF_WEBHOOK_URL")
    if hook:
        try:
            req = urllib.request.Request(hook, json.dumps({"source": "blackseaway-gof", "incidents": items}).encode(),
                                         {"Content-Type": "application/json"})
            urllib.request.urlopen(req, timeout=20).read()
        except Exception as e:  # noqa: BLE001
            log("webhook failed:", e)


if __name__ == "__main__":
    main()
