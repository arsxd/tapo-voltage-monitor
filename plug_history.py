"""P110 history is separate from raw samples. All stored timestamps are epoch seconds."""
import asyncio
import math
import sqlite3
import time
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path

DB = Path(__file__).with_name("plug_history.sqlite3")
POWER = "get_power_data"
ENERGY = "get_energy_data"


def save(plug, rows, source="plug"):
    now = int(time.time())
    with closing(sqlite3.connect(DB)) as db, db:
        db.execute("""CREATE TABLE IF NOT EXISTS history (
            plug TEXT, step INTEGER, start INTEGER, value REAL, source TEXT, updated INTEGER,
            PRIMARY KEY(plug,step,start))""")
        db.executemany("""INSERT INTO history VALUES (?,?,?,?,?,?)
            ON CONFLICT(plug,step,start) DO UPDATE SET value=excluded.value,
            updated=excluded.updated, source=excluded.source
            WHERE excluded.source='plug' OR history.source!='plug'""",
            [(plug, step, start, value, source, now) for step, start, value in rows])


def parse(reply, method, start, end, now):
    step = 300 if method == POWER else 3600
    if (reply["interval"] * 60 != step or reply["start_timestamp"] != start
            or not isinstance(reply["data"], list)):
        raise ValueError("Unexpected historical interval")
    if method == ENERGY:
        clock = datetime.fromisoformat(reply["local_time"]).timestamp()
        if abs(clock-now) > 300:
            raise ValueError("Check plug and Mac time zones")
        now = min(now, clock)
    limit = min(now, end + (method == ENERGY))
    rows = []
    for i, value in enumerate(reply["data"]):
        timestamp = start + i*step
        if timestamp+step > limit:
            break
        if type(value) in (int,float) and math.isfinite(value) and value >= 0:
            rows.append((step, timestamp, value))
    return rows


async def sync(device, plug, last=None):
    now = int(time.time())
    midnight = datetime.fromtimestamp(now).replace(hour=0,minute=0,second=0,microsecond=0)
    # The P110 indexes energy by local day, power by five-minute UTC boundary.
    first = max(midnight-timedelta(days=6), datetime.fromtimestamp(last)-timedelta(hours=1)) if last else midnight-timedelta(days=6)
    first = first.replace(hour=0,minute=0,second=0,microsecond=0)
    jobs = [(ENERGY,int(first.timestamp()),int((midnight+timedelta(days=1)).timestamp())-1)]
    end = now//300*300
    floor = max(end-86400, (int(last)//300-2)*300) if last else end-86400
    while end>floor:
        start = max(floor,end-43200)
        jobs.append((POWER,start,end))
        end = start
    errors = 0
    for method,start,end in jobs:
        try:
            params = dict(start_timestamp=start,end_timestamp=end,interval=5 if method==POWER else 60)
            result = await asyncio.wait_for(device.protocol.query({method:params}),5)
            rows = parse(result[method],method,start,end,time.time())
            save(plug,rows)
            if last is None:
                print(f"{plug}: {len(rows)} {method} records synced")
        except Exception as exc:
            print(f"{plug}: history {method} unavailable ({type(exc).__name__})")
            errors += 1
        await asyncio.sleep(.2)
    return not errors


def read(plug, start, end, samples, max_gap):
    """Reconcile complete clock hours once. Never allocate an hour to a partial test."""
    if not DB.exists():
        return {}
    try:
        with closing(sqlite3.connect(DB,timeout=.2)) as db:
            rows = db.execute("""SELECT step,start,value,updated FROM history
                WHERE plug=? AND start>=? AND start+step<=? ORDER BY start""",
                (plug,start,end)).fetchall()
    except sqlite3.Error:
        return {}
    if not rows:
        return {}
    hours = {ts:val for step,ts,val,_ in rows if step==3600}
    # Live intervals always win in the trace. Suppress history near real samples.
    points = []
    i = 0
    for step,ts,value,_ in rows:
        if step != 300:
            continue
        while i<len(samples) and samples[i][0]<ts-max_gap:
            i += 1
        if i==len(samples) or samples[i][0]>ts+max_gap:
            points.append([ts*1000,value])
    # Replace only the overlapping live portion of hours with gaps.
    live = {}
    hour = next(iter(hours),0)
    for a,b in zip(samples,samples[1:]):
        if not hours:
            break
        delta = b[0]-a[0]
        if not 0<delta<=max_gap:
            continue
        hour += int((a[0]-hour)//3600)*3600
        for h in (hour,hour+3600):
            if h not in hours:
                continue
            lo,hi = max(h,a[0]),min(h+3600,b[0])
            if hi<=lo:
                continue
            seconds,wh = live.get(h,(0,0))
            mean = a[2]+(b[2]-a[2])*((lo-a[0])+(hi-a[0]))/(2*delta)
            live[h] = seconds+hi-lo,wh+mean*(hi-lo)/3600
    daily = {}
    added = recovered = used = 0
    for h,wh in hours.items():
        seconds,logged = live.get(h,(0,0))
        # Whole-Wh rounding must not remove measured low loads.
        if seconds>=3600-max_gap or wh<=logged:
            continue
        key = datetime.fromtimestamp(h).date().isoformat()
        daily[key] = daily.get(key,0)+wh-logged
        added += wh-logged
        recovered += 3600-seconds
        used += 1
    return dict(points=points, daily=daily, hours=len(hours), used=used, added_wh=added,
                recovered_s=recovered, updated=max(r[3] for r in rows))


async def initial_sync():
    import subprocess
    import monitor
    credentials = subprocess.check_output([".venv/bin/tapo-keychain","read"],text=True)
    email,password = credentials.rstrip("\n").split("\n",1)
    for name,ip in monitor.CFG["plugs"].items():
        device = await monitor.connect(ip,email,password)
        try:
            await sync(device,name)
        finally:
            await monitor.close_quietly(device)


if __name__ == "__main__":
    asyncio.run(initial_sync())
