"""Gulf of Finland monitor: geometry helpers and the risk scoring engine (pure functions, no I/O)."""
from __future__ import annotations

import math

R_KM = 6371.0
KN_PER_KMH = 1 / 1.852

# MMSI country codes (MID) -> ISO country, for the flags most often seen in the Baltic and in the shadow fleet
MID = {
    "201": "AL", "205": "BE", "209": "CY", "210": "CY", "212": "CY", "211": "DE", "218": "DE", "219": "DK", "220": "DK",
    "215": "MT", "229": "MT", "248": "MT", "249": "MT", "256": "MT", "224": "ES", "225": "ES", "226": "FR", "227": "FR",
    "228": "FR", "230": "FI", "232": "GB", "233": "GB", "234": "GB", "235": "GB", "236": "GI", "237": "GR", "239": "GR",
    "240": "GR", "241": "GR", "244": "NL", "245": "NL", "246": "NL", "247": "IT", "255": "PT", "263": "PT", "257": "NO",
    "258": "NO", "259": "NO", "261": "PL", "265": "SE", "266": "SE", "271": "TR", "273": "RU", "275": "LV", "276": "EE",
    "277": "LT", "304": "AG", "305": "AG", "308": "BS", "309": "BS", "311": "BS", "312": "BZ", "314": "BB", "334": "HN",
    "341": "KN", "351": "PA", "352": "PA", "353": "PA", "354": "PA", "355": "PA", "356": "PA", "357": "PA", "370": "PA",
    "371": "PA", "372": "PA", "373": "PA", "374": "PA", "375": "VC", "376": "VC", "377": "VC", "412": "CN", "413": "CN",
    "414": "CN", "419": "IN", "422": "IR", "457": "MN", "470": "AE", "471": "AE", "477": "HK", "511": "PW", "518": "CK",
    "538": "MH", "563": "SG", "564": "SG", "565": "SG", "566": "SG", "576": "VU", "577": "VU", "610": "BJ", "613": "CM",
    "616": "KM", "621": "DJ", "626": "GA", "629": "GM", "630": "GW", "631": "GQ", "636": "LR", "637": "LR", "655": "MW",
    "667": "SL", "668": "ST", "669": "SZ", "671": "TG", "674": "TZ", "677": "TZ",
}


def flag_from_mmsi(mmsi) -> tuple[str, str]:
    """Returns (mid, ISO country or '')."""
    s = str(mmsi or "")
    mid = s[:3] if len(s) == 9 and s[0] in "234567" else ""
    return mid, MID.get(mid, "")


def km(a, b) -> float:
    """Great-circle distance between [lon, lat] points."""
    lon1, lat1, lon2, lat2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 2 * R_KM * math.asin(min(1.0, math.sqrt(h)))


def _xy(p, lat0):
    return (p[0] * 111.32 * math.cos(math.radians(lat0)), p[1] * 110.57)


def dist_to_line_km(p, line) -> float:
    """Distance (km) from point p to a polyline (local flat projection, fine at Gulf of Finland scale)."""
    lat0 = p[1]
    px, py = _xy(p, lat0)
    best = float("inf")
    for a, b in zip(line, line[1:]):
        ax, ay = _xy(a, lat0)
        bx, by = _xy(b, lat0)
        dx, dy = bx - ax, by - ay
        L = dx * dx + dy * dy
        t = 0 if L == 0 else max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / L))
        best = min(best, math.hypot(px - ax - t * dx, py - ay - t * dy))
    return best


def _ccw(a, b, c):
    return (c[1] - a[1]) * (b[0] - a[0]) - (b[1] - a[1]) * (c[0] - a[0])


def segments_cross(p1, p2, q1, q2) -> bool:
    d1, d2 = _ccw(q1, q2, p1), _ccw(q1, q2, p2)
    d3, d4 = _ccw(p1, p2, q1), _ccw(p1, p2, q2)
    return (d1 > 0) != (d2 > 0) and (d3 > 0) != (d4 > 0)


def gate_crossing(prev, cur, gate) -> str | None:
    """'in' when moving east across the entry line, 'out' when moving west, else None."""
    if not prev or not cur:
        return None
    for a, b in zip(gate, gate[1:]):
        if segments_cross(prev, cur, a, b):
            return "in" if cur[0] > prev[0] else "out"
    return None


def implied_speed_kn(p1, t1, p2, t2) -> float:
    hours = abs(t2 - t1) / 3600
    if hours < 1 / 60:
        return 0.0
    return km(p1, p2) / hours * KN_PER_KMH


def in_bbox(p, bbox) -> bool:
    return bbox["lon_min"] <= p[0] <= bbox["lon_max"] and bbox["lat_min"] <= p[1] <= bbox["lat_max"]


def port_zone(p, ports) -> str | None:
    for z in ports:
        if km(p, z["center"]) <= z["radius_km"]:
            return z["id"]
    return None


def destination_port(dest: str, ports) -> str | None:
    d = (dest or "").upper().replace("_", " ")
    for z in ports:
        if any(m in d for m in z["match"]):
            return z["id"]
    return None


SANCTIONED_FLOOR = 60
LISTED_FLOOR = 30


def tier(score: int) -> str:
    return "red" if score >= 60 else "yellow" if score >= 30 else "green"


def score_vessel(v: dict, cfg: dict, month: int, year: int) -> tuple[int, list[dict]]:
    """Risk score 0-100 and the itemised breakdown.

    v keys used: sanctions / sanctions_ever (program labels), sanction_history, false_flag (bool), ig_pi (True/False/None),
    build_year, ice_class (str or ''/None = unknown, 'none' = confirmed none), owner_manager_sanctioned (bool),
    captain_links (list), ais_gaps_30d (int), ship_type (int).
    Unknown facts never add points; they are listed with points 0 and status 'unknown'.
    """
    w = cfg["weights"]
    th = cfg["thresholds"]
    out = []

    def add(key, hit, detail="", unknown=False):
        out.append({"key": key, "points": w[key] if hit else 0, "status": "unknown" if unknown else ("yes" if hit else "no"),
                    "detail": detail})

    # any sanctions list, now or in the past: a ship once listed stays marked
    all_sanc = sorted(set(v.get("sanctions_ever") or []) | set(v.get("sanctions") or []))
    hist = {h["p"]: h for h in (v.get("sanction_history") or [])}

    def label(p):
        h = hist.get(p) or {}
        out_ = p + (f" since {h['since']}" if h.get("since") else "")
        return out_ + (f" (ended {h['until']})" if h.get("until") else "")
    add("sanctioned", bool(all_sanc), "; ".join(label(p) for p in all_sanc))
    add("false_flag", bool(v.get("false_flag")), v.get("false_flag_reason", ""))
    ig = v.get("ig_pi")
    # False = checked and not entered in any of the 12 International Group P&I clubs; None = not checked yet
    add("no_ig_pi", ig is False, "checked: not in IG P&I" if ig is False else ("IG P&I member" if ig else ""),
        unknown=ig is None)
    by = v.get("build_year")
    is_tanker = 80 <= int(v.get("ship_type") or 0) <= 89
    age = (year - int(by)) if by else None
    add("old_tanker", bool(age is not None and is_tanker and age > th["tanker_age_years"]),
        f"{age} years" if age is not None else "", unknown=age is None)
    ice = (v.get("ice_class") or "").strip()
    winter = month in th["winter_months"]
    add("no_ice_class_winter", winter and ice.lower() == "none",
        ice if ice else "", unknown=not ice)
    add("sanctioned_owner_manager", bool(v.get("owner_manager_sanctioned")))
    add("sanctioned_captain_link", bool(v.get("captain_links")))
    gaps = int(v.get("ais_gaps_30d") or 0)
    add("ais_gaps", gaps >= 1, f"{gaps} in 30 days")
    total = min(100, sum(i["points"] for i in out))
    if all_sanc:
        # on any sanctions list now or before: always critical
        total = max(total, SANCTIONED_FLOOR)
    return total, out
