#!/usr/bin/env python3
"""Minimal Raspberry Pi poller: fetch status.json and set an RGB light.

Set STATUS_URL to your published page. Replace set_color() with whatever
drives your orb (e.g. rpi_ws281x / neopixel, or a smart bulb API).
"""
import json, time, urllib.request

STATUS_URL = "https://YOUR-USER.github.io/is-it-a-ski-weekend/status.json"
POLL_SECONDS = 15 * 60


def set_color(rgb, pulse=False):
    print("orb ->", rgb, "pulse" if pulse else "")  # swap in your LED code


while True:
    try:
        s = json.load(urllib.request.urlopen(STATUS_URL, timeout=20))
        # dim the light when the forecast is far out and shaky
        dim = {"high": 1.0, "medium": 0.7, "low": 0.4}.get(s.get("confidence"), 1.0)
        set_color([int(c * dim) for c in s["rgb"]], pulse=s.get("powder_alert", False))
    except Exception as e:
        print("poll failed:", e)
    time.sleep(POLL_SECONDS)
