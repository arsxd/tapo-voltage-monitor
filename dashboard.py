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

import csv
import json
import time
from datetime import datetime, timedelta
from http.server import HTTPServer, BaseHTTPRequestHandler
from urllib.parse import urlparse, parse_qs

from common import load_config

CFG = load_config()
LOG_FILE = CFG["log_path"]
OUTAGES_FILE = CFG["outages_path"]
PORT = CFG["dashboard_port"]
V_LO, V_HI = CFG["voltage_norm"]

RANGES = {"1h": 3600, "24h": 86400, "7d": 7 * 86400, "all": None}
TARGET_BUCKETS = 500
RAW_LIMIT = 900          # below this many samples per plug, skip bucketing
EVENT_GAP_S = 30         # out-of-norm samples closer than this merge into one event
MAX_EVENTS = 300

# ---------------------------------------------------------------- CSV cache

_cache = {"mtime_size": None, "rows": []}  # rows: (epoch_s, plug, v|None, p)


def read_rows():
    """Incrementally parse the CSV; cheap on the 10s refresh cadence."""
    if not LOG_FILE.exists():
        _cache["mtime_size"] = None
        _cache["rows"] = []
        return _cache["rows"]
    stat = (LOG_FILE.stat().st_mtime_ns, LOG_FILE.stat().st_size)
    if stat == _cache["mtime_size"]:
        return _cache["rows"]
    rows = []
    with open(LOG_FILE, newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            try:
                ts = datetime.fromisoformat(row["timestamp"]).timestamp()
                v = float(row["voltage_V"]) if row["voltage_V"] else None
                rows.append((ts, row["plug_name"], v, float(row["power_W"])))
            except (ValueError, KeyError):
                continue  # skip malformed lines
    _cache["mtime_size"] = stat
    _cache["rows"] = rows
    return rows


# ---------------------------------------------------------------- analytics

def build_payload(range_key):
    rows = read_rows()
    span = RANGES.get(range_key, 86400)
    now = time.time()
    t_from = now - span if span else 0
    rows = [r for r in rows if r[0] >= t_from]

    plugs = {}
    for ts, plug, v, p in rows:
        plugs.setdefault(plug, []).append((ts, v, p))

    out_plugs, all_events = {}, []
    for plug, samples in plugs.items():
        vs = [s[1] for s in samples if s[1] is not None]
        n = len(samples)
        last = samples[-1]
        stats = {
            "n": n, "last_t": last[0], "last_v": last[1], "last_p": last[2],
            "min_v": min(vs) if vs else None,
            "max_v": max(vs) if vs else None,
            "avg_v": sum(vs) / len(vs) if vs else None,
            "out": sum(1 for v in vs if not V_LO <= v <= V_HI),
        }
        # samples 3x the typical cadence apart still belong to one event
        step = (samples[-1][0] - samples[0][0]) / max(1, n - 1)
        gap = max(EVENT_GAP_S, 3 * step)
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
            except (ValueError, KeyError):
                continue
    return rows


def bucketize(samples):
    """[(ts,v,p)] -> {"t":[ms], "v":[avg], "vlo":[min], "vhi":[max], "p":[avg]}"""
    out = {"t": [], "v": [], "vlo": [], "vhi": [], "p": []}
    if not samples:
        return out
    span = samples[-1][0] - samples[0][0]
    if len(samples) <= RAW_LIMIT:
        for ts, v, p in samples:
            out["t"].append(round(ts * 1000))
            out["v"].append(v)
            out["vlo"].append(v)
            out["vhi"].append(v)
            out["p"].append(p)
        return out

    size = max(1.0, span / TARGET_BUCKETS)
    t0 = samples[0][0]
    buckets = {}
    for ts, v, p in samples:
        b = int((ts - t0) / size)
        buckets.setdefault(b, []).append((v, p))
    for b in sorted(buckets):
        chunk = buckets[b]
        vs = [c[0] for c in chunk if c[0] is not None]
        ps = [c[1] for c in chunk]
        out["t"].append(round((t0 + (b + 0.5) * size) * 1000))
        out["v"].append(sum(vs) / len(vs) if vs else None)
        out["vlo"].append(min(vs) if vs else None)
        out["vhi"].append(max(vs) if vs else None)
        out["p"].append(sum(ps) / len(ps))
    return out


def find_events(plug, samples, gap):
    """Group consecutive out-of-norm samples into events."""
    events = []
    cur = None
    for ts, v, _ in samples:
        if v is None:
            continue
        if V_LO <= v <= V_HI:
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


# ---------------------------------------------------------------- HTML page

PAGE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Mains voltage — Tapo plugs</title>
<link rel="icon" href="data:image/svg+xml,<svg xmlns=%22http://www.w3.org/2000/svg%22 viewBox=%220 0 100 100%22><text y=%22.9em%22 font-size=%2290%22>⚡</text></svg>">
<style>
  :root {
    --page: #f9f9f7; --surface: #fcfcfb; --ink: #0b0b0b; --ink2: #52514e;
    --muted: #898781; --grid: #e1e0d9; --baseline: #c3c2b7; --band: #f0efec;
    --border: rgba(11,11,11,0.10); --critical: #d03b3b; --ghost: rgba(11,11,11,0.05);
    --s1: #2a78d6; --s2: #1baf7a; --s3: #eda100; --s4: #4a3aa7;
  }
  @media (prefers-color-scheme: dark) {
    :root {
      --page: #0d0d0d; --surface: #1a1a19; --ink: #ffffff; --ink2: #c3c2b7;
      --muted: #898781; --grid: #2c2c2a; --baseline: #383835; --band: #232322;
      --border: rgba(255,255,255,0.10); --critical: #e66767; --ghost: rgba(255,255,255,0.07);
      --s1: #3987e5; --s2: #199e70; --s3: #c98500; --s4: #9085e9;
    }
  }
  * { box-sizing: border-box; margin: 0; }
  body { background: var(--page); color: var(--ink);
         font-family: system-ui, -apple-system, "Segoe UI", sans-serif;
         padding: 20px; max-width: 1100px; margin: 0 auto; }
  header { display: flex; flex-wrap: wrap; align-items: baseline; gap: 10px 18px; }
  h1 { font-size: 19px; font-weight: 600; }
  .sub { color: var(--ink2); font-size: 13px; }
  .ranges { display: flex; gap: 4px; margin-left: auto; }
  .ranges button { border: 1px solid var(--border); background: var(--surface);
    color: var(--ink2); font: inherit; font-size: 12px; padding: 5px 12px;
    border-radius: 7px; cursor: pointer; }
  .ranges button:hover { background: var(--ghost); }
  .ranges button.on { color: var(--ink); font-weight: 600;
    border-color: var(--baseline); }
  .tiles { display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr));
           gap: 12px; margin: 16px 0; }
  .tile { background: var(--surface); border: 1px solid var(--border);
          border-radius: 10px; padding: 13px 16px; }
  .tile .name { font-size: 12px; color: var(--ink2); display: flex;
                align-items: center; gap: 7px; }
  .tile .dot { width: 9px; height: 9px; border-radius: 50%; flex: none; }
  .tile .big { font-size: 26px; font-weight: 600; margin-top: 5px; }
  .tile .big small { font-size: 13px; font-weight: 400; color: var(--ink2); }
  .tile .rest { font-size: 12px; color: var(--muted); margin-top: 5px;
                font-variant-numeric: tabular-nums; line-height: 1.5; }
  .tile .oor { color: var(--critical); font-weight: 600; }
  .card { background: var(--surface); border: 1px solid var(--border);
          border-radius: 10px; padding: 16px 18px; margin-bottom: 16px; }
  .card h2 { font-size: 14px; font-weight: 600; display: inline; }
  .card .hint { font-size: 12px; color: var(--ink2); margin: 3px 0 8px; }
  .legend { display: flex; flex-wrap: wrap; gap: 14px; font-size: 12px;
            color: var(--ink2); margin-bottom: 4px; }
  .legend span { display: inline-flex; align-items: center; gap: 6px; }
  .legend i { width: 14px; height: 3px; border-radius: 2px; }
  svg { display: block; width: 100%; }
  svg text { font-family: inherit; font-size: 11px; fill: var(--muted); }
  table { width: 100%; border-collapse: collapse; font-size: 13px; }
  th { text-align: left; color: var(--muted); font-weight: 500; font-size: 12px;
       padding: 6px 10px; border-bottom: 1px solid var(--grid); }
  td { padding: 7px 10px; border-bottom: 1px solid var(--grid);
       font-variant-numeric: tabular-nums; }
  tr:last-child td { border-bottom: none; }
  .dir-sag { color: var(--s1); } .dir-surge { color: var(--critical); }
  .dir-outage { color: var(--ink2); font-weight: 600; }
  .outage-total { font-size: 13px; margin-bottom: 8px; }
  .outage-total b { color: var(--critical); }
  .empty { color: var(--muted); font-size: 13px; padding: 10px 0; }
  .tooltip { position: fixed; pointer-events: none; background: var(--surface);
             border: 1px solid var(--border); border-radius: 8px; padding: 8px 10px;
             font-size: 12px; box-shadow: 0 4px 14px rgba(0,0,0,.14);
             display: none; z-index: 10; min-width: 150px; }
  .tooltip .tt-time { color: var(--ink2); margin-bottom: 4px; }
  .tooltip .tt-row { display: flex; align-items: center; gap: 7px;
                     font-variant-numeric: tabular-nums; white-space: nowrap; }
  .tooltip .tt-row b { font-weight: 600; margin-left: auto; }
  footer { color: var(--muted); font-size: 12px; margin-top: 4px; }
</style>
</head>
<body>
<header>
  <h1>Mains voltage — Tapo plugs</h1>
  <span class="sub">gray band = normal range <span id="norm-label"></span></span>
  <nav class="ranges" id="ranges"></nav>
</header>
<div class="tiles" id="tiles"></div>

<div class="card" id="card-v">
  <h2>Voltage</h2>
  <div class="hint">volts; shaded envelope = min–max within each averaged point</div>
  <div class="legend" id="legend-v"></div>
  <svg id="chart-v" height="320"></svg>
</div>

<div class="card">
  <h2>Power</h2>
  <div class="hint">watts</div>
  <div class="legend" id="legend-p"></div>
  <svg id="chart-p" height="240"></svg>
</div>

<div class="card">
  <h2>Out-of-norm events</h2>
  <div class="hint">consecutive out-of-range samples grouped together</div>
  <div id="events"></div>
</div>

<div class="card">
  <h2>Power outages</h2>
  <div class="hint">detected via the plug's uptime counter — even if this computer was off too</div>
  <div id="outages"></div>
</div>

<footer id="status">Loading…</footer>
<div class="tooltip" id="tooltip"></div>

<script>
const COLORS = ['--s1','--s2','--s3','--s4'].map(getCss);
const plugColor = {};          // plug -> color, fixed on first sight
let DATA = null,
    RANGE = new URLSearchParams(location.search).get('range')
            || localStorage.getItem('range') || '24h';
if (!['1h','24h','7d','all'].includes(RANGE)) RANGE = '24h';

function getCss(n){ return getComputedStyle(document.documentElement).getPropertyValue(n).trim(); }
function colorFor(p){ if (!(p in plugColor)) plugColor[p] = COLORS[Object.keys(plugColor).length % COLORS.length]; return plugColor[p]; }
const pad2 = n => String(n).padStart(2,'0');
function fmt(ms, withDate){
  const d = new Date(ms);
  const t = pad2(d.getHours()) + ':' + pad2(d.getMinutes()) + ':' + pad2(d.getSeconds());
  return withDate ? pad2(d.getDate()) + '.' + pad2(d.getMonth()+1) + ' ' + t.slice(0,5) : t;
}
function fmtDur(s){
  if (s < 60) return Math.round(s) + ' s';
  if (s < 3600) return Math.round(s/60) + ' min';
  return (s/3600).toFixed(1) + ' h';
}
function niceTicks(lo, hi, n){
  const span = hi - lo || 1, mag = Math.pow(10, Math.floor(Math.log10(span/n)));
  const step = [1,2,2.5,5,10].map(m => m*mag).find(s => span/s <= n) || mag*10;
  const out = [];
  for (let v = Math.ceil(lo/step)*step; v <= hi + 1e-9; v += step) out.push(+v.toFixed(6));
  return out;
}

function drawChart(svgId, legendId, opts){
  const svg = document.getElementById(svgId);
  const W = Math.max(320, svg.parentNode.clientWidth - 36);
  const H = +svg.getAttribute('height');
  svg.setAttribute('viewBox', `0 0 ${W} ${H}`);
  svg.setAttribute('width', W);
  const M = {l: 44, r: 12, t: 10, b: 24};
  const plugs = Object.keys(DATA.plugs).filter(p => DATA.plugs[p].series.t.length);
  if (!plugs.length){ svg.innerHTML = ''; return; }

  let tMin = Infinity, tMax = -Infinity, yMin = Infinity, yMax = -Infinity;
  for (const p of plugs){
    const s = DATA.plugs[p].series;
    tMin = Math.min(tMin, s.t[0]); tMax = Math.max(tMax, s.t[s.t.length-1]);
    for (let i = 0; i < s.t.length; i++){
      const lo = opts.voltage ? s.vlo[i] : s.p[i], hi = opts.voltage ? s.vhi[i] : s.p[i];
      if (lo == null) continue;
      yMin = Math.min(yMin, lo); yMax = Math.max(yMax, hi);
    }
  }
  if (yMin === Infinity){ svg.innerHTML = ''; return; }
  const pad = (yMax - yMin) * 0.12 || 1;
  yMin -= pad; yMax += pad;
  if (!opts.voltage) yMin = Math.max(0, yMin);
  const X = t => M.l + (t - tMin) / Math.max(1, tMax - tMin) * (W - M.l - M.r);
  const Y = v => H - M.b - (v - yMin) / (yMax - yMin) * (H - M.t - M.b);

  let g = '';
  if (opts.voltage){
    const [b0, b1] = DATA.norm, y0 = Math.max(yMin, b0), y1 = Math.min(yMax, b1);
    if (y1 > y0) g += `<rect x="${M.l}" y="${Y(y1)}" width="${W-M.l-M.r}" height="${Y(y0)-Y(y1)}" fill="var(--band)"/>`;
    for (const v of [b0, b1]) if (v > yMin && v < yMax)
      g += `<line x1="${M.l}" x2="${W-M.r}" y1="${Y(v)}" y2="${Y(v)}" stroke="var(--baseline)" stroke-dasharray="4 4" stroke-width="1"/>`;
  }
  for (const v of niceTicks(yMin, yMax, 5))
    g += `<line x1="${M.l}" x2="${W-M.r}" y1="${Y(v)}" y2="${Y(v)}" stroke="var(--grid)"/>
          <text x="${M.l-8}" y="${Y(v)+4}" text-anchor="end">${v}</text>`;
  const withDate = (tMax - tMin) > 86400e3;
  const nx = Math.min(7, Math.max(3, Math.floor(W / 130)));
  for (let i = 0; i <= nx; i++){
    const t = tMin + (tMax - tMin) * i / nx;
    g += `<text x="${X(t)}" y="${H-7}" text-anchor="${i===0?'start':i===nx?'end':'middle'}">${fmt(t, withDate).slice(0, withDate?11:5)}</text>`;
  }
  g += `<line x1="${M.l}" x2="${W-M.r}" y1="${H-M.b}" y2="${H-M.b}" stroke="var(--baseline)"/>`;

  for (const p of plugs){
    const s = DATA.plugs[p].series, c = colorFor(p);
    const ys = opts.voltage ? s.v : s.p;
    if (opts.voltage){
      // min-max envelope (only where it differs from the line)
      let area = '', back = '';
      for (let i = 0; i < s.t.length; i++){
        if (s.vlo[i] == null) continue;
        area += (area ? 'L' : 'M') + X(s.t[i]).toFixed(1) + ' ' + Y(s.vhi[i]).toFixed(1);
        back = `L${X(s.t[i]).toFixed(1)} ${Y(s.vlo[i]).toFixed(1)}` + back;
      }
      if (area) g += `<path d="${area}${back}Z" fill="${c}" opacity="0.16"/>`;
    }
    let d = '', pen = false;
    for (let i = 0; i < s.t.length; i++){
      if (ys[i] == null){ pen = false; continue; }
      d += (pen ? 'L' : 'M') + X(s.t[i]).toFixed(1) + ' ' + Y(ys[i]).toFixed(1);
      pen = true;
    }
    g += `<path d="${d}" fill="none" stroke="${c}" stroke-width="2" stroke-linejoin="round"/>`;
    if (opts.voltage){
      const [b0, b1] = DATA.norm;
      for (let i = 0; i < s.t.length; i++){
        if (s.vlo[i] == null) continue;
        if (s.vlo[i] < b0) g += `<circle cx="${X(s.t[i])}" cy="${Y(s.vlo[i])}" r="3" fill="var(--critical)" stroke="var(--surface)" stroke-width="1.5"/>`;
        if (s.vhi[i] > b1) g += `<circle cx="${X(s.t[i])}" cy="${Y(s.vhi[i])}" r="3" fill="var(--critical)" stroke="var(--surface)" stroke-width="1.5"/>`;
      }
    }
  }
  g += `<line id="${svgId}-x" y1="${M.t}" y2="${H-M.b}" stroke="var(--baseline)" style="display:none"/>`;
  svg.innerHTML = g;

  document.getElementById(legendId).innerHTML = plugs.map(p =>
    `<span><i style="background:${colorFor(p)}"></i>${p}</span>`).join('');

  const tip = document.getElementById('tooltip');
  svg.onmousemove = e => {
    const r = svg.getBoundingClientRect();
    const t = tMin + (e.clientX - r.left) / r.width * (tMax - tMin);
    let html = '', xPix = null, tShow = t;
    for (const p of plugs){
      const s = DATA.plugs[p].series;
      let lo = 0, hi = s.t.length - 1;
      while (hi - lo > 1){ const m = (lo + hi) >> 1; (s.t[m] < t ? lo = m : hi = m); }
      const i = (t - s.t[lo] < s.t[hi] - t) ? lo : hi;
      const val = opts.voltage ? s.v[i] : s.p[i];
      if (val == null) continue;
      const extra = opts.voltage && s.vlo[i] !== s.vhi[i]
        ? ` <span style="color:var(--muted)">(${s.vlo[i].toFixed(1)}–${s.vhi[i].toFixed(1)})</span>` : '';
      html += `<div class="tt-row"><span style="color:${colorFor(p)}">●</span><span>${p}</span><b>${val.toFixed(1)} ${opts.unit}${extra}</b></div>`;
      xPix = X(s.t[i]); tShow = s.t[i];
    }
    if (!html){ tip.style.display = 'none'; return; }
    tip.innerHTML = `<div class="tt-time">${fmt(tShow, withDate)}</div>` + html;
    tip.style.display = 'block';
    tip.style.left = Math.min(e.clientX + 14, innerWidth - 200) + 'px';
    tip.style.top = (e.clientY + 14) + 'px';
    const x = document.getElementById(svgId + '-x');
    x.style.display = ''; x.setAttribute('x1', xPix); x.setAttribute('x2', xPix);
  };
  svg.onmouseleave = () => { tip.style.display = 'none';
    const x = document.getElementById(svgId + '-x'); if (x) x.style.display = 'none'; };
}

function drawTiles(){
  document.getElementById('tiles').innerHTML = Object.entries(DATA.plugs).map(([p, d]) => {
    const s = d.stats;
    const v = s.last_v != null ? s.last_v.toFixed(1) + ' <small>V</small>&nbsp; ' : '';
    const range = s.avg_v != null
      ? `min ${s.min_v.toFixed(1)} · avg ${s.avg_v.toFixed(1)} · max ${s.max_v.toFixed(1)} V<br>`
      : 'voltage not exposed by this firmware<br>';
    const oor = s.out ? `<span class="oor">out of norm: ${s.out}</span>` : 'out of norm: 0';
    return `<div class="tile">
      <div class="name"><span class="dot" style="background:${colorFor(p)}"></span>${p}</div>
      <div class="big">${v}<small>${s.last_p.toFixed(1)} W</small></div>
      <div class="rest">${range}samples: ${s.n} · ${oor}</div></div>`;
  }).join('');
}

function drawEvents(){
  const el = document.getElementById('events');
  if (!DATA.events.length){
    el.innerHTML = '<div class="empty">None in the selected range 🎉</div>';
    return;
  }
  el.innerHTML =
    `<table><tr><th>Start</th><th>Duration</th><th>Plug</th><th>Type</th><th>Extreme</th></tr>` +
    DATA.events.map(e => `<tr>
      <td>${fmt(e.start * 1000, true)}</td>
      <td>${fmtDur(e.end - e.start + 3)}</td>
      <td>${e.plug}</td>
      <td class="dir-${e.dir}">${e.dir === 'sag' ? '▼ sag' : '▲ surge'}</td>
      <td><b>${e.extreme.toFixed(1)} V</b></td></tr>`).join('') + '</table>';
}

function drawOutages(){
  const el = document.getElementById('outages');
  if (!DATA.outages.length){
    el.innerHTML = '<div class="empty">None in the selected range 🎉</div>';
    return;
  }
  el.innerHTML =
    `<div class="outage-total">Total time without power in this range: <b>${fmtDur(DATA.outage_seconds)}</b></div>` +
    `<table><tr><th>Went dark after</th><th>Power restored</th><th>Duration</th><th>Plug</th></tr>` +
    DATA.outages.map(o => `<tr>
      <td>${fmt(o.start * 1000, true)}</td>
      <td>${fmt(o.end * 1000, true)}</td>
      <td>≤ ${fmtDur(o.end - o.start)}</td>
      <td>${o.plug}</td></tr>`).join('') + '</table>';
}

function drawRanges(){
  document.getElementById('ranges').innerHTML = ['1h','24h','7d','all'].map(r =>
    `<button class="${r === RANGE ? 'on' : ''}" onclick="setRange('${r}')">${r}</button>`).join('');
}
function setRange(r){ RANGE = r; localStorage.setItem('range', r); drawRanges(); refresh(); }

function redraw(){
  if (!DATA) return;
  drawTiles();
  document.getElementById('card-v').style.display = DATA.has_voltage ? '' : 'none';
  if (DATA.has_voltage) drawChart('chart-v', 'legend-v', {voltage: true, unit: 'V'});
  drawChart('chart-p', 'legend-p', {voltage: false, unit: 'W'});
  drawEvents();
  drawOutages();
}

async function refresh(){
  try {
    const res = await fetch('/data.json?range=' + RANGE, {cache: 'no-store'});
    DATA = await res.json();
    document.getElementById('norm-label').textContent = DATA.norm[0] + '–' + DATA.norm[1] + ' V';
    if (!Object.keys(DATA.plugs).length){
      document.getElementById('status').textContent = 'No data in this range yet — is monitor.py running?';
      redraw(); return;
    }
    redraw();
    const last = Math.max(...Object.values(DATA.plugs).map(p => p.stats.last_t));
    document.getElementById('status').textContent =
      'Last sample: ' + fmt(last * 1000, true) + ' · auto-refreshes every 10 s';
  } catch (e){
    document.getElementById('status').textContent = 'Failed to load data: ' + e;
  }
}
let resizeT;
addEventListener('resize', () => { clearTimeout(resizeT); resizeT = setTimeout(redraw, 150); });
drawRanges();
refresh();
setInterval(refresh, 10000);
</script>
</body>
</html>
"""


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        url = urlparse(self.path)
        if url.path == "/data.json":
            q = parse_qs(url.query)
            range_key = (q.get("range") or ["24h"])[0]
            if range_key not in RANGES:
                range_key = "24h"
            body = json.dumps(build_payload(range_key)).encode()
            ctype = "application/json"
        elif url.path in ("/", "/index.html"):
            body = PAGE.encode()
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
    HTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
