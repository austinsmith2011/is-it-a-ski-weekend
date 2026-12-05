# Is it a ski weekend at Mt. Baker?

One question, one word: **YES / MAYBE / NO**, plus a one-line "why", a 0–100 score, and a color for an orb light.

## What it reads

| Source | What for | Account? |
|---|---|---|
| [Open-Meteo](https://open-meteo.com/en/docs) forecast API, two points: Heather Meadows (4,200 ft) and Table Mtn/Herman Saddle (5,400 ft) | Hourly temperature, precipitation, freezing level, wind gusts, 7 days back and 9 ahead | No (free, non-commercial) |
| NRCS SNOTEL: MF Nooksack #1011 (4,970 ft) and Wells Creek #909 (4,030 ft) | Measured snow depth, so early season / thin base can't say YES | No |
| NWAC via the avalanche.org public map layer, zone "West Slopes North" | Avalanche danger, a nudge not a veto | No |

Bellingham weather is never used. Everything is at ski elevations.

## How it decides

For each remaining weekend day (Sat, Sun), at each elevation:

1. **Split precip into rain vs snow** from the temperature at that elevation (all snow at or below -0.5 °C, all rain at or above 1.5 °C, mixed in between). Snow is roughly 1 cm per mm of water, a bit fluffier when it's colder.
2. **Walk through the past 7 days and the forecast up to 9 AM on the ski day.** A *ruin event* is ≥2 mm of rain within 12 hours, or 6+ hours above 3 °C (melt crust). Each one resets the "good snow" counter to zero. Snow that falls *after* it rebuilds the counter. That's what makes "great Wednesday, Friday night rain" come out as NO, and "rain Thursday, a foot of snow Friday" come out as YES.
3. **Age the fresh snow:** full weight for the last 48 h, 70% for 2 to 4 days old, 45% older.
4. **Score:** `100 × (1 − e^(−fresh/20 cm))`, so about 10 cm gives 39, 20 cm gives 63, and 35 cm gives 83. A crust with less than 10 cm on top is capped at 25.
5. **Ski-day penalties (9 AM to 3 PM):** rain ≥1.5 mm costs 30 points and ≥5 mm caps the day at 15. Gusts ≥70 km/h cost 15 and ≥90 km/h cost 30.
6. **Blend** 60% upper and 40% base, because touring terrain matters most.
7. **Snowpack check:** SNOTEL depth under 24" caps the day at 30, and under 12" caps it at 10.
8. **Avalanche danger**, only when the forecast covers the day: High costs 8, Extreme costs 25. High danger still allows a YES, because the resort is still an option, and the "why" says to stick to the resort.

Weekend answer = best day. **YES ≥ 60, MAYBE 40–59, NO < 40.** Confidence is high when the day is 0–2 days out, medium at 3–4, and low at 5 or more.

Which weekend: Monday–Friday looks at the coming weekend. On Saturday it looks at the rest of Saturday and Sunday. After 3 PM Sunday it rolls to next weekend.

All thresholds live at the top of `skiweekend.py` under "Tunables".

## Output

`docs/status.json` (for the Pi):

```json
{
  "answer": "YES",
  "score": 82,
  "best_day": "Saturday",
  "why": "Saturday looks best: about 14\" of new snow up high since the Tuesday night crust; cold, freezing level near 3,400 ft.",
  "color": "#22c55e",
  "rgb": [34, 197, 94],
  "powder_alert": true,
  "confidence": "medium",
  "weekend": [ ...per-day details... ],
  "base_depth_in": 61,
  "avalanche": { "zone": "West Slopes North", "level": 3, "label": "Considerable" },
  "updated_at": "2026-12-09T12:17-08:00"
}
```

`docs/index.html` is the big-word page.

## Run it

```
python3 skiweekend.py            # live fetch, writes docs/
python3 test_scenarios.py        # 8 synthetic weeks that must make the right call
```

Python 3.9+ standard library only.

## Hosting

`.github/workflows/update.yml` runs every 3 hours on GitHub Actions and commits `docs/`. Turn on GitHub Pages from the `docs/` folder and the page plus JSON are live at `https://<user>.github.io/<repo>/`. This costs nothing on a public repo.

The Pi side is in `pi/orb.py`. It polls `status.json`, dims the light when confidence is low, and pulses on `powder_alert`.

## Ideas for v2

- Average several models (ECMWF, GFS, GEM/HRDPS through Open-Meteo `models=`) and lower confidence when they disagree.
- Read the NWS Seattle Area Forecast Discussion and NWAC mountain weather text with an LLM to write a better "why" and catch convective/convergence-zone surprises.
- Add NWAC telemetry (Heather Meadows / Pan Dome) for observed rain-vs-snow, and the Mt. Baker Ski Area report for open/closed.
- Check the SR-542 road status.
- Log every call and your actual ski-day verdicts, then tune thresholds to your taste.
