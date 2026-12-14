"""Generate a synthetic week of data so you can try the dashboard
without owning the plugs yet.

Usage:  python demo_data.py        (refuses to overwrite an existing log)
Then:   python dashboard.py
"""

import csv
import math
import random
from datetime import datetime, timedelta

from common import load_config

CFG = load_config()
LOG_FILE = CFG["log_path"]

if LOG_FILE.exists() and LOG_FILE.stat().st_size > 0:
    raise SystemExit(f"{LOG_FILE} already exists - refusing to overwrite real data.")

random.seed(7)
start = (datetime.now().astimezone() - timedelta(days=7)).replace(second=0, microsecond=0)
sample_seconds = max(1, min(10, CFG["interval_seconds"] * 3))
samples = 7 * 24 * 3600 // sample_seconds
plugs = list(CFG["plugs"]) or ["living_room", "bedroom"]

# out-of-norm events: (day, hour, minute, duration_min, delta_V)
events = [
    (1, 21, 14, 6, -32),
    (3, 19, 40, 4, -28),
    (4, 3, 22, 2, +26),
    (5, 20, 5, 9, -30),
    (5, 20, 55, 1, +24),
]
# one blackout: (day, hour, minute, duration_min) — no samples at all
outage = (2, 13, 10, 95)


def base_voltage(t):
    h = t.hour + t.minute / 60
    daily = 3.2 * math.cos((h - 4) / 24 * 2 * math.pi)
    evening = -3.5 * math.exp(-((h - 19.5) ** 2) / 4.5)
    return 233.5 + daily + (1.0 if t.weekday() >= 5 else 0.0)


def event_delta(t):
    for day, hh, mm, dur, dv in events:
        t0 = start + timedelta(days=day, hours=hh, minutes=mm)
        if t0 <= t < t0 + timedelta(minutes=dur):
            return dv + random.uniform(-1.5, 1.5)
    return 0.0


with open(LOG_FILE, "w", newline="", encoding="utf-8") as f:
    w = csv.writer(f)
    w.writerow(["timestamp", "plug_name", "voltage_V", "power_W"])
    out_start = start + timedelta(days=outage[0], hours=outage[1], minutes=outage[2])
    out_end = out_start + timedelta(minutes=outage[3])
    drift = 0.0
    for i in range(samples):
        t = start + timedelta(seconds=i * sample_seconds)
        if out_start <= t < out_end:
            continue  # blackout: the plugs are dark, nothing gets logged
        drift = drift * 0.9 + random.uniform(-0.35, 0.35)
        v = base_voltage(t) + drift + event_delta(t)
        for k, plug in enumerate(plugs):
            volt = v - 0.3 * k + random.uniform(-0.25, 0.25)
            power = (150 + 60 * math.sin(i * sample_seconds / (173 * 60)) if k == 0
                     else 0.7 + (35 if t.hour in (7, 22) else 0))
            w.writerow([t.isoformat(timespec="seconds"), plug,
                        f"{volt:.1f}", f"{max(0.0, power + random.uniform(-2, 2)):.1f}"])

outages_file = CFG["outages_path"]
if not outages_file.exists():
    with open(outages_file, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["last_seen", "power_restored", "plug_name"])
        for plug in plugs:
            w.writerow([out_start.isoformat(timespec="seconds"),
                        out_end.isoformat(timespec="seconds"), plug])

print(f"Wrote a synthetic week to {LOG_FILE} (incl. one blackout on day 2).")
print("Run `python dashboard.py` and open the browser to explore it.")
