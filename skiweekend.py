#!/usr/bin/env python3
"""Is it a ski weekend at Mt. Baker?

Pulls forecast + observed data for the Mt. Baker area, scores Saturday and
Sunday, and writes:
  docs/status.json   machine-readable answer (for the orb / Raspberry Pi)
  docs/index.html    the one-word "isitchristmas"-style page

Standard library only, so it runs on GitHub Actions, a Raspberry Pi, anywhere.

Usage:
  python3 skiweekend.py                 # fetch live data, write docs/
  python3 skiweekend.py --out somedir   # write somewhere else
  python3 skiweekend.py --fixture f.json  # score saved inputs (testing)
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import math
import os
import sys
import urllib.request
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

VERSION = "0.1.0"
TZ = ZoneInfo("America/Los_Angeles")
UA = "is-it-a-ski-weekend/0.1 (personal project)"

# Two forecast points: the ski area base and the touring terrain above it.
POINTS = {
    "base":  {"label": "Heather Meadows (4,200 ft)", "lat": 48.857, "lon": -121.678, "elev_m": 1280},
    "upper": {"label": "Table Mtn / Herman Saddle (5,400 ft)", "lat": 48.848, "lon": -121.693, "elev_m": 1650},
}
WEIGHTS = {"upper": 0.6, "base": 0.4}  # backcountry-leaning

# NRCS SNOTEL stations near Baker (observed snowpack).
SNOTEL = {
    "mf_nooksack": {"id": "1011:WA:SNTL", "label": "MF Nooksack SNOTEL (4,970 ft)"},
    "wells_creek": {"id": "909:WA:SNTL", "label": "Wells Creek SNOTEL (4,030 ft)"},
}
NWAC_ZONE_NAMES = ("West Slopes North",)  # NWAC zone that covers Mt. Baker

# Tunables -------------------------------------------------------------------
YES_AT, MAYBE_AT = 60, 40
SKI_HOURS = (9, 15)           # the part of the day that matters
RAIN_EVENT_MM = 2.0           # liquid rain within 12 h that ruins the surface
WARM_C = 3.0                  # sustained above this = melt crust once it refreezes
WARM_HOURS = 6
MIN_BASE_IN = 24              # below this the backcountry is thin
COLORS = {"YES": ("#22c55e", [34, 197, 94]),
          "MAYBE": ("#f59e0b", [245, 158, 11]),
          "NO": ("#ef4444", [239, 68, 68])}


# ---------------------------------------------------------------------------
# Fetching
# ---------------------------------------------------------------------------
def _get(url: str, timeout: int = 30) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "*/*"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def fetch_open_meteo() -> dict:
    lats = ",".join(str(p["lat"]) for p in POINTS.values())
    lons = ",".join(str(p["lon"]) for p in POINTS.values())
    elevs = ",".join(str(p["elev_m"]) for p in POINTS.values())
    url = ("https://api.open-meteo.com/v1/forecast"
           f"?latitude={lats}&longitude={lons}&elevation={elevs}"
           "&hourly=temperature_2m,precipitation,freezing_level_height,wind_gusts_10m,snow_depth"
           "&timezone=America%2FLos_Angeles&past_days=7&forecast_days=9")
    data = json.loads(_get(url))
    if isinstance(data, dict):
        data = [data]
    out = {}
    for key, loc in zip(POINTS, data):
        h = loc["hourly"]
        out[key] = {
            "time": h["time"],
            "temp_c": h["temperature_2m"],
            "precip_mm": h["precipitation"],
            "freezing_level_m": h["freezing_level_height"],
            "gust_kmh": h["wind_gusts_10m"],
            "snow_depth_m": h.get("snow_depth"),
        }
    return out


def fetch_snotel(station_id: str) -> dict | None:
    url = ("https://wcc.sc.egov.usda.gov/reportGenerator/view_csv/customSingleStationReport/daily/"
           f"{station_id}%7Cid=%22%22%7Cname/-7,0/WTEQ::value,SNWD::value")
    text = _get(url).decode("utf-8", "replace")
    rows = [r for r in csv.reader(io.StringIO("\n".join(
        l for l in text.splitlines() if l and not l.startswith("#"))))]
    rows = [r for r in rows[1:] if len(r) >= 3 and r[2].strip()]
    if not rows:
        return None
    depths = [float(r[2]) for r in rows]
    return {"date": rows[-1][0], "depth_in": depths[-1],
            "change_7d_in": depths[-1] - depths[0]}


def fetch_nwac() -> dict | None:
    data = json.loads(_get("https://api.avalanche.org/v2/public/products/map-layer/NWAC"))
    for f in data.get("features", []):
        p = f.get("properties", {})
        if p.get("name") in NWAC_ZONE_NAMES:
            lvl = p.get("danger_level")
            return {"zone": p.get("name"), "level": lvl if isinstance(lvl, int) else None,
                    "label": (p.get("danger") or "").title() or None, "travel_advice": p.get("travel_advice"),
                    "end_date": p.get("end_date"), "link": p.get("link")}
    return None


def gather() -> dict:
    inputs = {"fetched_at": datetime.now(TZ).isoformat(timespec="minutes"), "errors": []}
    inputs["forecast"] = fetch_open_meteo()  # required; let it raise
    inputs["snotel"] = {}
    for key, st in SNOTEL.items():
        try:
            inputs["snotel"][key] = fetch_snotel(st["id"])
        except Exception as e:  # optional source
            inputs["errors"].append(f"snotel {key}: {e}")
    try:
        inputs["nwac"] = fetch_nwac()
    except Exception as e:
        inputs["nwac"] = None
        inputs["errors"].append(f"nwac: {e}")
    return inputs


# ---------------------------------------------------------------------------
# Scoring
# ---------------------------------------------------------------------------
def rain_fraction(t_c: float) -> float:
    """Share of precip falling as rain at the point's elevation."""
    return min(1.0, max(0.0, (t_c + 0.5) / 2.0))  # <=-0.5C all snow, >=1.5C all rain


def snow_ratio(t_c: float) -> float:
    """cm of snow per mm of water. PNW snow is dense; colder = fluffier."""
    return 1.4 if t_c <= -6 else 1.2 if t_c <= -3 else 1.0


def hourly_rows(series: dict):
    for i, ts in enumerate(series["time"]):
        t = series["temp_c"][i]
        p = series["precip_mm"][i] or 0.0
        if t is None:
            continue
        fr = rain_fraction(t)
        yield {
            "dt": datetime.fromisoformat(ts),
            "t": t,
            "rain": p * fr,
            "snow_cm": p * (1 - fr) * snow_ratio(t),
            "fl": series["freezing_level_m"][i],
            "gust": series["gust_kmh"][i] or 0.0,
        }


def score_point(rows: list[dict], day_start: datetime) -> dict:
    """Score one elevation for one ski day (day_start = midnight local)."""
    ski_from = day_start + timedelta(hours=SKI_HOURS[0])
    ski_to = day_start + timedelta(hours=SKI_HOURS[1])
    window = [r for r in rows if ski_from - timedelta(days=7) <= r["dt"] < ski_to]

    # Walk forward through the week. Rain events and warm spells reset the
    # "good snow" counter; snow on top rebuilds it. Older snow counts less.
    last_ruin = None
    ruin_kind = None
    ruin_start = ruin_end = None
    warm_run = 0
    for i, r in enumerate(window):
        if r["dt"] >= ski_from:
            break
        rain12 = sum(x["rain"] for x in window[max(0, i - 11): i + 1])
        warm_run = warm_run + 1 if r["t"] > WARM_C else 0
        if rain12 >= RAIN_EVENT_MM:
            recent = [x for x in window[max(0, i - 11): i + 1] if x["rain"] > 0.1]
            last_ruin, ruin_kind = recent[-1]["dt"], "rain"
            # label the event by when the rain started
            if ruin_start is None or recent[0]["dt"] > ruin_end + timedelta(hours=12):
                ruin_start = recent[0]["dt"]
            ruin_end = recent[-1]["dt"]
        elif warm_run >= WARM_HOURS:
            last_ruin, ruin_kind = r["dt"], "warm"
            if warm_run == WARM_HOURS:
                ruin_start = r["dt"] - timedelta(hours=WARM_HOURS - 1)
            ruin_end = r["dt"]

    fresh_raw = fresh_eff = 0.0
    for r in window:
        if r["dt"] >= ski_to or (last_ruin and r["dt"] <= last_ruin):
            continue
        age_h = (ski_from - r["dt"]).total_seconds() / 3600
        w = 1.0 if age_h < 48 else 0.7 if age_h < 96 else 0.45
        fresh_raw += r["snow_cm"]
        fresh_eff += r["snow_cm"] * w

    score = 100 * (1 - math.exp(-fresh_eff / 20))  # 10cm~39, 20cm~63, 35cm~83
    notes = []

    # Crust buried under a little new snow is worse than none at all.
    if last_ruin and fresh_raw < 10:
        score = min(score, 25)

    day = [r for r in window if ski_from <= r["dt"] < ski_to]
    day_rain = sum(r["rain"] for r in day)
    max_gust = max((r["gust"] for r in day), default=0)
    if day_rain >= 5:
        score = min(score, 15); notes.append("rain_on_day_heavy")
    elif day_rain >= 1.5:
        score -= 30; notes.append("rain_on_day")
    if max_gust >= 90:
        score -= 30; notes.append("wind_extreme")
    elif max_gust >= 70:
        score -= 15; notes.append("wind_strong")

    fls = [r["fl"] for r in day if r["fl"] is not None]
    return {
        "score": max(0.0, min(100.0, score)),
        "fresh_cm": round(fresh_raw, 1),
        "fresh_effective_cm": round(fresh_eff, 1),
        "last_ruin": last_ruin.isoformat() if last_ruin else None,
        "ruin_started": ruin_start.isoformat() if last_ruin and ruin_start else None,
        "ruin_kind": ruin_kind,
        "day_rain_mm": round(day_rain, 1),
        "max_gust_kmh": round(max_gust),
        "max_freezing_level_ft": round(max(fls) * 3.281) if fls else None,
        "notes": notes,
    }


def target_weekend(now: datetime) -> list[datetime]:
    """Ski days still worth answering for: this Sat/Sun, or next if past."""
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    wd = now.weekday()  # Mon=0 .. Sun=6
    if wd == 5:
        sat = today
    elif wd == 6:
        sat = today - timedelta(days=1)
        if now.hour >= SKI_HOURS[1]:
            sat += timedelta(days=7)
    else:
        sat = today + timedelta(days=5 - wd)
    days = [sat, sat + timedelta(days=1)]
    # Once Saturday's ski window is over, only Sunday is left.
    return [d for d in days if now < d + timedelta(hours=SKI_HOURS[1])]


def evaluate(inputs: dict, now: datetime | None = None) -> dict:
    now = now or datetime.now(TZ)
    now_naive = now.replace(tzinfo=None)
    fc = inputs["forecast"]
    rows = {k: list(hourly_rows(v)) for k, v in fc.items()}

    # Observed base depth: SNOTEL first, model snow depth as fallback.
    snotel = inputs.get("snotel") or {}
    depths = [s["depth_in"] for s in snotel.values() if s]
    base_in = max(depths) if depths else None
    if base_in is None:
        sd = fc["upper"].get("snow_depth_m") or []
        idx = [i for i, t in enumerate(fc["upper"]["time"]) if datetime.fromisoformat(t) <= now_naive]
        if idx and sd and sd[idx[-1]] is not None:
            base_in = round(sd[idx[-1]] * 39.37)

    nwac = inputs.get("nwac")
    avy = nwac.get("level") if nwac else None

    days = []
    for d in target_weekend(now_naive):
        pts = {k: score_point(rows[k], d) for k in POINTS}
        s = sum(WEIGHTS[k] * pts[k]["score"] for k in POINTS)
        flags = []
        if base_in is not None and base_in < MIN_BASE_IN:
            s = min(s, 30 if base_in >= 12 else 10); flags.append("thin_base")
        lead_days = (d - now_naive.replace(hour=0, minute=0)).days
        if avy and lead_days <= 2:
            if avy >= 5:
                s -= 25; flags.append("avy_extreme")
            elif avy >= 4:
                s -= 8; flags.append("avy_high")
        days.append({
            "date": d.date().isoformat(), "day": d.strftime("%A"),
            "score": round(max(0, min(100, s))), "lead_days": lead_days,
            "flags": flags, "points": pts,
        })

    best = max(days, key=lambda x: x["score"])
    answer = "YES" if best["score"] >= YES_AT else "MAYBE" if best["score"] >= MAYBE_AT else "NO"
    lead = min(x["lead_days"] for x in days)
    confidence = "high" if lead <= 2 else "medium" if lead <= 4 else "low"
    hexc, rgb = COLORS[answer]
    upper = best["points"]["upper"]
    return {
        "answer": answer,
        "score": best["score"],
        "best_day": best["day"],
        "why": explain(answer, best, days, base_in, nwac),
        "color": hexc, "rgb": rgb,
        "powder_alert": upper["fresh_effective_cm"] >= 30 and upper["day_rain_mm"] < 1,
        "confidence": confidence,
        "weekend": days,
        "base_depth_in": base_in,
        "avalanche": nwac,
        "updated_at": now.isoformat(timespec="minutes"),
        "data_age_note": inputs.get("errors") or None,
        "version": VERSION,
    }


def _fmt_day(iso: str | None) -> str:
    if not iso:
        return ""
    dt = datetime.fromisoformat(iso)
    if dt.hour < 5:
        dt -= timedelta(hours=6)  # 2am Saturday reads as "Friday night"
    part = "night" if dt.hour >= 18 else "morning" if dt.hour < 12 else "afternoon"
    return f"{dt.strftime('%A')} {part}"


def explain(answer, best, days, base_in, nwac) -> str:
    up = best["points"]["upper"]
    lo = best["points"]["base"]
    inches = round(up["fresh_cm"] / 2.54)
    day = best["day"]
    bits = []
    if "thin_base" in best["flags"]:
        return f"Not enough snow on the ground yet ({base_in:.0f}\" at the SNOTEL)."
    if up["notes"] and "rain_on_day_heavy" in up["notes"]:
        bits.append(f"rain forecast on {day} even up high")
    elif lo["notes"] and any(n.startswith("rain_on_day") for n in lo["notes"]):
        bits.append(f"rain at the base on {day}")
    if up["last_ruin"] and up["fresh_cm"] < 10:
        what = "rain" if up["ruin_kind"] == "rain" else "a warm spell"
        bits.append(f"{what} {_fmt_day(up['ruin_started'] or up['last_ruin'])} crusts the snow with little new on top")
    elif inches >= 2:
        since = f"since the {_fmt_day(up['last_ruin'])} crust" if up["last_ruin"] else "this week"
        bits.append(f"about {inches}\" of new snow up high {since}")
    else:
        bits.append("no meaningful new snow")
    if up["max_freezing_level_ft"] and answer != "NO" and up["max_freezing_level_ft"] < 4000:
        bits.append(f"cold, freezing level near {round(up['max_freezing_level_ft'], -2):,} ft")
    if "wind_extreme" in up["notes"] or "wind_strong" in up["notes"]:
        bits.append(f"gusts to {round(up['max_gust_kmh'] / 1.609)} mph")
    if nwac and nwac.get("level") and nwac["level"] >= 4:
        bits.append(f"NWAC danger is {nwac.get('label') or 'high'}, so stick to the resort")
    elif nwac and nwac.get("level") == 3 and answer == "YES":
        bits.append("avy danger Considerable, pick terrain carefully")
    lead = f"{day} looks best: " if answer != "NO" and len(days) > 1 else ""
    s = lead + "; ".join(bits)
    return s[0].upper() + s[1:] + "."


# ---------------------------------------------------------------------------
# Output
# ---------------------------------------------------------------------------
PAGE = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Is it a ski weekend at Baker?</title>
<style>
 html,body{{margin:0;height:100%;font-family:-apple-system,system-ui,sans-serif;background:#0b1220;color:#e5e7eb}}
 main{{min-height:100%;display:flex;flex-direction:column;align-items:center;justify-content:center;text-align:center;padding:2rem;box-sizing:border-box}}
 h1{{font-size:1rem;font-weight:500;color:#94a3b8;margin:0 0 1rem}}
 .ans{{font-size:clamp(5rem,22vw,14rem);font-weight:800;line-height:1;color:{color}}}
 .why{{max-width:38rem;font-size:1.15rem;margin:1.5rem 0 .5rem;line-height:1.45}}
 .meta{{font-size:.85rem;color:#64748b}}
 details{{margin-top:2rem;font-size:.85rem;color:#94a3b8;max-width:40rem;text-align:left}}
 pre{{white-space:pre-wrap}}
</style></head><body><main>
<h1>Is this a good ski weekend at Mt.&nbsp;Baker?</h1>
<div class="ans">{answer}</div>
<p class="why">{why}</p>
<p class="meta">Score {score}/100 · {confidence} confidence · updated {updated}</p>
<details><summary>Details</summary><pre>{details}</pre>
<p><a href="status.json" style="color:#94a3b8">status.json</a></p></details>
</main></body></html>
"""


def render(status: dict, out_dir: str) -> None:
    os.makedirs(out_dir, exist_ok=True)
    with open(os.path.join(out_dir, "status.json"), "w") as f:
        json.dump(status, f, indent=2)
    lines = []
    for d in status["weekend"]:
        u, b = d["points"]["upper"], d["points"]["base"]
        lines.append(f"{d['day']} {d['date']}: {d['score']}/100 {' '.join(d['flags'])}")
        lines.append(f"  up high: {u['fresh_cm']} cm new, rain that day {u['day_rain_mm']} mm, "
                     f"gusts {u['max_gust_kmh']} km/h, freezing level to {u['max_freezing_level_ft']} ft")
        lines.append(f"  at base: {b['fresh_cm']} cm new, rain that day {b['day_rain_mm']} mm")
    if status["base_depth_in"] is not None:
        lines.append(f"Snow depth: {status['base_depth_in']:.0f} in")
    av = status.get("avalanche")
    if av:
        lines.append(f"NWAC {av.get('zone')}: {av.get('label')}")
    upd = datetime.fromisoformat(status["updated_at"]).strftime("%a %b %-d, %-I:%M %p")
    from html import escape
    html = PAGE.format(color=status["color"], answer=status["answer"], why=escape(status["why"]),
                       score=status["score"], confidence=status["confidence"], updated=upd,
                       details=escape("\n".join(lines)))
    with open(os.path.join(out_dir, "index.html"), "w") as f:
        f.write(html)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="docs")
    ap.add_argument("--fixture", help="score a saved inputs JSON instead of fetching")
    ap.add_argument("--now", help="pretend it is this local time (ISO), for testing")
    ap.add_argument("--save-inputs", help="also write the raw inputs here")
    a = ap.parse_args(argv)
    if a.fixture:
        with open(a.fixture) as f:
            inputs = json.load(f)
    else:
        inputs = gather()
    if a.save_inputs:
        with open(a.save_inputs, "w") as f:
            json.dump(inputs, f)
    now = datetime.fromisoformat(a.now).replace(tzinfo=TZ) if a.now else None
    status = evaluate(inputs, now)
    render(status, a.out)
    print(f"{status['answer']} ({status['score']}) - {status['why']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
