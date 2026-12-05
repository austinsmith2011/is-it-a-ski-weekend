#!/usr/bin/env python3
"""Synthetic weather weeks that check the model makes the calls a local would.

Run: python3 test_scenarios.py
"""
import sys
from datetime import datetime, timedelta

import skiweekend as sw

NOW = datetime(2026, 12, 9, 12, 0, tzinfo=sw.TZ)   # a Wednesday
START = datetime(2026, 12, 2)                        # 7 days back
HOURS = 13 * 24


def build(spans, base_depth_in=60, avy=None, default=(-4.0, 0.0, 20)):
    """spans: list of (start 'Dow HH' offset in hours from START, end, upper_temp, mm/h, gust)."""
    up = {"time": [], "temp_c": [], "precip_mm": [], "freezing_level_m": [], "gust_kmh": [], "snow_depth_m": []}
    lo = {k: [] for k in up}
    for h in range(HOURS):
        t, p, g = default
        for s, e, tt, pp, gg in spans:
            if s <= h < e:
                t, p, g = tt, pp, gg
        ts = (START + timedelta(hours=h)).isoformat(timespec="minutes")
        fl = 1650 + t / 0.0065 * 1  # temp at 1650 m -> freezing level
        for d, temp in ((up, t), (lo, t + 2.4)):
            d["time"].append(ts); d["temp_c"].append(temp); d["precip_mm"].append(p)
            d["freezing_level_m"].append(fl); d["gust_kmh"].append(g); d["snow_depth_m"].append(None)
    return {"forecast": {"upper": up, "base": lo},
            "snotel": {"mf": {"date": "x", "depth_in": base_depth_in, "change_7d_in": 0}},
            "nwac": {"zone": "West Slopes North", "level": avy, "label": {3: "Considerable", 4: "High", 5: "Extreme"}.get(avy)} if avy else None,
            "errors": []}


def H(day, hour):  # day index from Wed Dec 2 (0) -> hours offset
    return day * 24 + hour

# Day indexes: Wed2=0 Thu3=1 Fri4=2 Sat5=3 Sun6=4 Mon7=5 Tue8=6 Wed9=7 Thu10=8 Fri11=9 Sat12=10 Sun13=11
SCENARIOS = [
    ("Great Wednesday dump, Friday night rain", "NO",
     build([(H(7, 0), H(8, 12), -5, 2.0, 30),            # ~70 cm Wed-Thu
            (H(9, 18), H(10, 6), 4.0, 3.0, 40),           # Fri night atmospheric river
            (H(10, 6), H(12, 0), 1.0, 0.0, 20)])),        # mild, no new snow
    ("Cold storm Thu-Fri, clear weekend", "YES",
     build([(H(8, 6), H(10, 3), -6, 1.5, 35)])),
    ("Ten days of high pressure, no new snow", "NO",
     build([], default=(-2.0, 0.0, 15))),
    ("Rain Thursday, then a foot+ of cold snow Fri-Sat", "YES",
     build([(H(8, 0), H(8, 18), 3.5, 3.0, 40),
            (H(9, 0), H(10, 8), -4, 1.5, 30)])),
    ("Big dump with HIGH avy danger (resort still good)", "YES",
     build([(H(8, 0), H(10, 6), -5, 2.5, 50)], avy=4)),
    ("Good snow but Saturday soaker, Sunday clears cold", "YES",
     build([(H(7, 0), H(9, 0), -5, 1.5, 30),
            (H(10, 0), H(10, 18), 2.0, 2.5, 50),          # Sat rain at base, mixed up high
            (H(10, 18), H(11, 9), -3, 1.5, 30)])),        # cold snow on top for Sunday
    ("Early season, thin base, fresh snow", "NO",
     build([(H(8, 0), H(10, 0), -5, 1.0, 20)], base_depth_in=8)),
    ("Light refresh (2-3 in) on old snow", "MAYBE|NO",
     build([(H(9, 12), H(10, 0), -4, 0.25, 20)])),
]

def main():
    fails = 0
    for name, expect, inputs in SCENARIOS:
        st = sw.evaluate(inputs, NOW)
        ok = st["answer"] in expect.split("|")
        fails += not ok
        print(f"[{'ok' if ok else 'FAIL'}] {name}\n     -> {st['answer']} {st['score']} ({st['best_day']}): {st['why']}")
    print(f"\n{len(SCENARIOS) - fails}/{len(SCENARIOS)} scenarios match")
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()
