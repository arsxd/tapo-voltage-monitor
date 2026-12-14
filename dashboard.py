"""Local web dashboard for the voltage log.

Run:  python dashboard.py   then open http://localhost:8765

Features:
  - time range switcher (1h / 24h / 7d / all)
  - long ranges are bucketed server-side: average line + min-max envelope,
    so short sags stay visible even when thousands of samples collapse
    into one pixel
  - table of out-of-norm events (grouped consecutive samples)
  - live updates while monitor.py keeps writing
No dependencies beyond the standard library.
"""

from bisect import bisect_left, bisect_right
import csv
import os
import shutil
import json
import time
from datetime import datetime, timedelta
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from threading import Lock
from urllib.parse import urlparse, parse_qs

from pathlib import Path
from uuid import uuid4
from common import load_config
import plug_history

CFG = load_config()
LOG_FILE = CFG["log_path"]
OUTAGES_FILE = CFG["outages_path"]
PORT = CFG["dashboard_port"]
V_LO, V_HI = CFG["voltage_norm"]

RANGES = {"5m": 300, "15m": 900, "1h": 3600, "24h": 86400, "7d": 7 * 86400, "all": None}
TARGET_BUCKETS = 500
RAW_LIMIT = 900          # below this many samples per plug, skip bucketing
MAX_EVENTS = 300

# ---------------------------------------------------------------- CSV cache

_cache = {"identity": None, "position": 0, "rows": []}


def read_rows():
    """Read complete appended records, resetting on log rotation or replacement."""
    if not LOG_FILE.exists():
        _cache.update(identity=None, position=0, rows=[])
        return []
    with LOG_FILE.open("rb") as stream:
        stat = os.fstat(stream.fileno())
        identity = (stat.st_dev, stat.st_ino)
        if _cache["identity"] != identity or stat.st_size < _cache["position"]:
            _cache.update(identity=identity, position=0, rows=[])
        stream.seek(_cache["position"])
        rows = _cache["rows"]
        reorder = False
        for line in stream:
            if not line.endswith(b"\n"):
                break
            _cache["position"] += len(line)
            try:
                fields = next(csv.reader([line.decode()]))
                t = datetime.fromisoformat(fields[0]).timestamp()
                volts = float(fields[2]) if fields[2] else None
                amps = float(fields[4]) if len(fields) > 4 and fields[4] else None
                watts = float(fields[3])
                if rows and t < rows[-1][0]:
                    reorder = True
                rows.append((t, fields[1], volts, watts, amps))
            except (IndexError, ValueError, csv.Error):
                continue
        if reorder:
            rows.sort(key=lambda row: row[0])
        return rows


def daily_usage(rows, now):
    """Split sampled energy across local calendar days at midnight."""
    today = datetime.fromtimestamp(now).replace(hour=0, minute=0, second=0, microsecond=0)
    days = [(today - timedelta(days=i)) for i in reversed(range(7))]
    totals = {plug: {day.date().isoformat(): [0, 0] for day in days} for plug in CFG["plugs"]}
    previous = {}
    first = bisect_left(rows, (days[0].timestamp() - MAX_GAP,))
    boundaries = [(day.timestamp(), day.date().isoformat()) for day in days]
    boundaries.append(((today + timedelta(days=1)).timestamp(), ""))
    day_indices = {}
    for t, plug, _, power, _ in rows[first:]:
        start, p = previous.get(plug, (t, power))
        previous[plug] = (t, power)
        if plug not in totals or not 0 < t - start <= MAX_GAP:
            continue
        day_index = day_indices.get(plug, 0)
        while day_index < 6 and start >= boundaries[day_index + 1][0]:
            day_index += 1
        day_indices[plug] = day_index
        # A sample pair can cross at most one local midnight.
        for index in (day_index, day_index + 1):
            lower, key = boundaries[index]
            if not key or lower >= t:
                break
            a = max(start, lower)
            b = min(t, boundaries[index + 1][0])
            if b <= a:
                continue
            segment = totals[plug][key]
            mean = p + (power - p) * ((a - start) + (b - start)) / (2 * (t - start))
            segment[0] += mean * (b - a) / 3600
            segment[1] += b - a
    return totals


def meter_data():
    try:
        state = json.loads(CFG["state_path"].read_text())
        meters = {key: value.get("meter") for key, value in state.items()}
        status = {key: {"timestamp": value.get("t"),
                        "device_on": value["status"].get("device_on"),
                        "rssi": value["status"].get("rssi")}
                  for key, value in state.items() if value.get("status")}
        return meters, status
    except (OSError, ValueError):
        return {}, {}


# ---------------------------------------------------------------- analytics

def build_payload(range_key):
    rows = read_rows()
    meters, status = meter_data()
    span = RANGES.get(range_key, 86400)
    now = time.time()
    t_from = now - span if span else 0
    # Sessions and untagged periods are independent of the chart filter.
    tests = session_results(rows)
    low_draw = {}
    daily = daily_usage(rows, now)
    week = datetime.fromtimestamp(now).replace(hour=0,minute=0,second=0,microsecond=0) - timedelta(days=6)
    recent = rows[bisect_left(rows,(week.timestamp(),)):]
    history = {}
    for name in CFG["plugs"]:
        samples = [(t,v,w,a) for t,plug,v,w,a in recent if plug==name]
        low_draw[name] = low_draw_periods(samples, [t for t in tests if t["plug"] == name])
        weekly = plug_history.read(name,week.timestamp(),now,samples,MAX_GAP)
        for key,extra in weekly.get("daily",{}).items():
            daily[name][key][0] += extra
            daily[name][key].append(extra)
    rows = rows[bisect_left(rows, (t_from,)):]

    plugs = {}
    for ts, plug, v, p, current in rows:
        plugs.setdefault(plug, []).append((ts, v, p, current))

    for name in CFG["plugs"]:
        history[name] = plug_history.read(name,t_from,now,plugs.get(name,[]),MAX_GAP)
    out_plugs, all_events = {}, []
    for plug, samples in plugs.items():
        vs = [s[1] for s in samples if s[1] is not None]
        supply = [v for v in vs if v > 0]
        n = len(samples)
        last = samples[-1]
        stats = {
            **measure(samples), "amps": last[3],
            "n": n, "last_t": last[0], "last_v": last[1], "last_p": last[2],
            "min_v": min(supply) if supply else None,
            "max_v": max(supply) if supply else None,
            "distribution": voltage_distribution(vs),
            "supply_v": sum(supply) / len(supply) if supply else None,
            "avg_v": sum(vs) / len(vs) if vs else None,
            "out": sum(1 for v in supply if not V_LO <= v <= V_HI),
        }
        # An offline stretch must not inflate the threshold for joining events.
        gap = MAX_GAP
        out_plugs[plug] = {"stats": stats, "series": bucketize(samples)}
        all_events += find_events(plug, samples, gap)

    outages, outage_s = [], 0
    for start, end, plug in read_outages():
        if end < t_from or start > now:
            continue
        outages.append({"plug": plug, "start": start, "end": end})
        outage_s += min(end, now) - max(start, t_from)
    outages.sort(key=lambda o: o["start"], reverse=True)

    all_events.sort(key=lambda e: e["start"], reverse=True)
    return {
        "plugs": out_plugs,
        "daily": daily,
        "history": history,
        "meters": meters,
        "status": status,
        "devices": list(CFG["plugs"]),
        "interval": CFG["interval_seconds"],
        "sessions": tests,
        "low_draw": low_draw,
        "events": all_events[:MAX_EVENTS],
        "outages": outages[:MAX_EVENTS],
        "outage_seconds": round(outage_s),
        "norm": [V_LO, V_HI],
        "range": range_key,
        "has_voltage": any(p["stats"]["avg_v"] is not None for p in out_plugs.values()),
    }


def read_outages():
    """outages.csv -> [(last_seen_ts, restored_ts, plug)]"""
    rows = []
    if not OUTAGES_FILE.exists():
        return rows
    with open(OUTAGES_FILE, newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            try:
                rows.append((datetime.fromisoformat(row["last_seen"]).timestamp(),
                             datetime.fromisoformat(row["power_restored"]).timestamp(),
                             row["plug_name"]))
            except (ValueError, KeyError, TypeError):
                continue
    return rows


def bucketize(samples):
    """[(ts,v,p)] -> {"t":[ms], "v":[avg], "vlo":[min], "vhi":[max], "p":[avg]}"""
    out = {"t": [], "v": [], "vlo": [], "vhi": [], "p": [], "a": []}
    if not samples:
        return out
    span = samples[-1][0] - samples[0][0]
    if len(samples) <= RAW_LIMIT:
        for ts, v, p, amps in samples:
            out["t"].append(round(ts * 1000))
            v = v if v and v > 0 else None
            out["v"].append(v)
            out["vlo"].append(v)
            out["vhi"].append(v)
            out["p"].append(p)
            out["a"].append(amps)
        return out

    size = max(1.0, span / TARGET_BUCKETS)
    t0 = samples[0][0]
    buckets = {}
    for ts, v, p, amps in samples:
        b = int((ts - t0) / size)
        buckets.setdefault(b, []).append((v, p, amps))
    out["averaged"] = True
    for b in sorted(buckets):
        chunk = buckets[b]
        vs = [c[0] for c in chunk if c[0] is not None and c[0]>0]
        ps = [c[1] for c in chunk]
        amps = [c[2] for c in chunk if c[2] is not None]
        out["a"].append(sum(amps) / len(amps) if amps else None)
        out["t"].append(round(min(samples[-1][0], t0 + (b + 0.5) * size) * 1000))
        out["v"].append(sum(vs) / len(vs) if vs else None)
        out["vlo"].append(min(vs) if vs else None)
        out["vhi"].append(max(vs) if vs else None)
        out["p"].append(sum(ps) / len(ps))
    return out


def voltage_distribution(values):
    """Nearest-rank percentiles over positive raw readings, before chart bucketing."""
    raw = [v for v in values if v is not None]
    values = sorted(v for v in raw if v > 0)
    n = len(values)
    if not n:
        return None
    return dict(count=n, excluded=len(raw)-n, low=sum(v < V_LO for v in values),
                high=sum(v > V_HI for v in values),
                percentiles=[values[(n*p-1)//100] for p in (5, 50, 95)])


def low_draw_periods(samples, tests):
    """Suggest only continuous, unlabelled intervals. No appliance inference."""
    intervals = sorted((t["start"], t["end"] or float("inf")) for t in tests)
    found = []
    first = None
    index = 0

    def finish(stop):
        if first is None or samples[stop-1][0] - samples[first][0] < 7200:
            return
        stats = measure(samples[first:stop])
        if stats["wh"] > 0:
            found.append(dict(start=samples[first][0], end=samples[stop-1][0],
                              mean=stats["mean"], wh=stats["wh"]))

    for i,(ts,_,watts,_) in enumerate(samples):
        while index < len(intervals) and intervals[index][1] < ts:
            index += 1
        tagged = index < len(intervals) and intervals[index][0] <= ts
        interrupted = first is not None and not 0 < ts-samples[i-1][0] <= MAX_GAP
        if tagged or not 0 <= watts <= 10 or interrupted:
            finish(i)
            first = None
        if not tagged and 0 <= watts <= 10 and first is None:
            first = i
    finish(len(samples))
    return found[::-1]


def find_events(plug, samples, gap):
    """Group consecutive out-of-norm samples into events."""
    events = []
    cur = None
    for ts, v, _, _ in samples:
        if v is None or v <= 0 or V_LO <= v <= V_HI:
            cur = None
            continue
        if cur and ts - cur["end"] <= gap and cur["dir"] == ("sag" if v < V_LO else "surge"):
            cur["end"] = ts
            cur["extreme"] = min(cur["extreme"], v) if cur["dir"] == "sag" else max(cur["extreme"], v)
            cur["n"] += 1
        else:
            cur = {"plug": plug, "start": ts, "end": ts, "n": 1,
                   "dir": "sag" if v < V_LO else "surge", "extreme": v}
            events.append(cur)
    return events


SESSION_FILE = Path(__file__).with_name("sessions.json")
MAX_GAP = max(10, CFG["interval_seconds"] * 3)


def measure(samples):
    seconds = watt_seconds = 0
    for previous, current in zip(samples, samples[1:]):
        dt = current[0] - previous[0]
        if 0 < dt <= MAX_GAP:
            seconds += dt
            watt_seconds += dt * (previous[2] + current[2]) / 2
    return dict(seconds=seconds, wh=watt_seconds / 3600 if seconds else None,
                mean=watt_seconds / seconds if seconds else None,
                peak=max((s[2] for s in samples), default=None),
                span=samples[-1][0] - samples[0][0] if samples else 0)


def sessions():
    return json.loads(SESSION_FILE.read_text()) if SESSION_FILE.exists() else []


def session_results(rows=None):
    results = []
    if rows is None:
        rows = read_rows()
    for test in sessions():
        end = test["end"] or time.time()
        first = bisect_left(rows, (test["start"],))
        last = bisect_right(rows, (end + 1,))
        samples = [(t, v, w, a) for t, plug, v, w, a in rows[first:last]
                   if plug == test["plug"] and t <= end]
        measurement = measure(samples)
        measurement["distribution"] = voltage_distribution(s[1] for s in samples)
        history = {}
        if measurement["seconds"] + MAX_GAP < end-test["start"]:
            history = plug_history.read(test["plug"],test["start"],end,samples,MAX_GAP)
        results.append({**test, **measurement, "history":history, "elapsed": end - test["start"]})
    return results


def update_session(data):
    tests = sessions()
    action = data["action"]
    now = int(time.time())
    if action == "add":
        name = data["name"].strip()
        plug = data["plug"]
        start = int(data["start"])
        end = int(data["end"]) if data["end"] is not None else None
        if not name or len(name) > 80 or plug not in CFG["plugs"]:
            raise ValueError("Choose a configured plug and enter an appliance name.")
        if start <= 0 or start > now or (end is not None and not start < end <= now):
            raise ValueError("Choose a valid time range in the past.")
        if end is not None and not any(
                start <= row[0] <= end and row[1] == plug for row in read_rows()):
            raise ValueError("No samples in this interval. Choose a recorded period.")
        if any(t["plug"] == plug and (end or float("inf")) > t["start"]
               and start < (t["end"] or float("inf")) for t in tests):
            raise ValueError("This period overlaps another test on this plug.")
        tests.insert(0, dict(id=uuid4().hex, name=name, plug=plug, start=start, end=end))
    else:
        test = next((t for t in tests if t["id"] == data["id"]), None)
        if not test:
            raise ValueError("Test already removed.")
        if action == "stop" and test["end"] is None:
            test["end"] = now
        elif action == "delete":
            tests.remove(test)
        elif action == "rename" and 0 < len(data["name"].strip()) <= 80:
            test["name"] = data["name"].strip()
        else:
            raise ValueError("Check the test name or refresh the page.")
    temp = SESSION_FILE.with_suffix(".tmp")
    temp.write_text(json.dumps(tests, indent=2))
    temp.replace(SESSION_FILE)


# Protect the mutable CSV cache and session read-modify-write sequence.
# Never hold the lock during socket I/O. Share recent results across clients.
data_lock = Lock()
responses = {}


def payload_bytes(key):
    with data_lock:
        version = []
        for path in (LOG_FILE, SESSION_FILE, CFG["state_path"], OUTAGES_FILE, plug_history.DB):
            try:
                stat = path.stat()
                version.append((stat.st_ino, stat.st_size, stat.st_mtime_ns))
            except FileNotFoundError:
                version.append(None)
        now = time.monotonic()
        cached = responses.get(key)
        if cached and cached[0] == version and now - cached[1] < 2:
            return cached[2]
        body = json.dumps(build_payload(key)).encode()
        responses[key] = (version, now, body)
        return body


class Handler(BaseHTTPRequestHandler):
    def setup(self):
        super().setup()
        self.connection.settimeout(15)

    def do_POST(self):
        if (self.path != "/sessions" or self.headers.get("Content-Type") != "application/json"
                or self.headers.get("Origin") not in (f"http://localhost:{PORT}", f"http://127.0.0.1:{PORT}")):
            self.send_error(403)
            return
        try:
            length = int(self.headers["Content-Length"])
            if not 0 < length <= 4096:
                raise ValueError("Invalid request size.")
            payload = json.loads(self.rfile.read(length))
            with data_lock:
                update_session(payload)
                responses.clear()
        except (KeyError, TypeError, ValueError, AttributeError) as error:
            self.send_response(400)
            self.end_headers()
            self.wfile.write(str(error).encode())
            return
        self.send_response(204)
        self.end_headers()


    def send_tagged(self):
        """Stream only finished test intervals, once per matching sample."""
        import io
        with data_lock:
            rows = read_rows().copy()
            intervals = sorted((test["start"], test["end"]) for test in sessions() if test["end"])
        buffer = io.StringIO()
        writer = csv.writer(buffer)
        previous_stop = 0
        for start, end in intervals:
            first = max(previous_stop, bisect_left(rows, (start,)))
            previous_stop = max(previous_stop, bisect_left(rows, (end + 1,)))
            for i in range(first, previous_stop):
                ts, name, volts, watts, amps = rows[i]
                writer.writerow([datetime.fromtimestamp(ts).astimezone().isoformat(),
                                 name, volts, watts, amps])
                if buffer.tell() >= 65536:
                    self.wfile.write(buffer.getvalue().encode())
                    buffer.seek(0)
                    buffer.truncate()
        self.wfile.write(buffer.getvalue().encode())

    def do_GET(self):
        url = urlparse(self.path)
        if url.path == "/data.json":
            q = parse_qs(url.query)
            range_key = (q.get("range") or ["24h"])[0]
            if range_key not in RANGES:
                range_key = "24h"
            body = payload_bytes(range_key)
            ctype = "application/json"
        elif url.path == "/readings.csv":
            if not LOG_FILE.exists():
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/csv")
            self.send_header("Content-Disposition", "attachment; filename=tapo-readings.csv")
            self.end_headers()
            if parse_qs(url.query).get("tagged") == ["1"]:
                self.send_tagged()
                return
            with LOG_FILE.open("rb") as source:
                shutil.copyfileobj(source, self.wfile)
            return
        elif url.path in ("/", "/index.html"):
            body = Path(__file__).with_name("index.html").read_bytes()
            ctype = "text/html; charset=utf-8"
        else:
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    print(f"Dashboard: http://localhost:{PORT}  (Ctrl+C to stop)")
    ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
