"""Log mains voltage and power from TP-Link Tapo smart plugs to a CSV file.

Voltage comes from the undocumented `get_emeter_data` call (fields
voltage_mv / current_ma / power_mw), which the plug's firmware answers even
though no official API or app exposes it. Verified on Tapo P110 (EU,
hw 1.0, fw 1.4.6); P115 shares the same metering firmware. If a plug does
not answer that call, the script falls back to power-only logging via the
documented `get_energy_usage` and says so clearly.

Setup:
  1. Tapo app -> Me -> Third-Party Services -> enable Third-Party Compatibility
     (power-cycle the plugs afterwards if the first connection is refused).
  2. Set TAPO_EMAIL / TAPO_PASSWORD environment variables (TP-Link account).
  3. Put your plugs' names and IPs in config.json.
"""

import asyncio
import csv
import json
import os
import sys
import time
from datetime import datetime

from kasa import Discover

from common import load_config
from plug_history import sync

CFG = load_config()

# on_time counter drift/latency tolerance for possible interruptions
OUTAGE_MARGIN_S = 60


async def connect(ip, email, password):
    return await Discover.discover_single(ip, username=email, password=password)


async def probe_mode(device):
    """Return "voltage" if get_emeter_data works, else "power-only"."""
    try:
        res = await device.protocol.query({"get_emeter_data": None})
        if "voltage_mv" in res["get_emeter_data"]:
            return "voltage"
    except Exception:
        pass
    return "power-only"


async def read_sample(device, mode):
    """Read power and a small allowlist of relay diagnostics in the same request."""
    method = "get_emeter_data" if mode == "voltage" else "get_energy_usage"
    res = await device.protocol.query({method: None, "get_device_info": None})
    info = res["get_device_info"]
    status = {key: info[key] for key in ("device_on", "rssi") if key in info}
    reading = res[method]
    if mode == "voltage":
        amps = reading.get("current_ma")
        return (reading["voltage_mv"] / 1000, reading["power_mw"] / 1000,
                info.get("on_time"), amps / 1000 if amps is not None else None, status)
    return None, reading["current_power"] / 1000, info.get("on_time"), None, status


def load_state():
    try:
        with open(CFG["state_path"], encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def save_state(state):
    path = CFG["state_path"]
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(state))
    temp.replace(path)


def check_outage(plug, on_time, now_ts, state, status):
    """An on-time reset may also be a relay toggle. Skip known off periods."""
    prev = state.get(plug)
    state[plug] = {**(prev or {}), "t": now_ts, "on_time": on_time, "status": status}
    if (prev is None or on_time is None or prev.get("on_time") is None
            or status.get("device_on") is False
            or prev.get("status", {}).get("device_on") is False):
        return None
    expected = prev["on_time"] + (now_ts - prev["t"])
    if on_time + OUTAGE_MARGIN_S < expected:
        restored = now_ts - on_time
        return prev["t"], max(restored, prev["t"] + 1)
    return None


def record_outage(plug, last_seen_ts, restored_ts):
    path = CFG["outages_path"]
    new = not path.exists() or path.stat().st_size == 0
    iso = lambda ts: datetime.fromtimestamp(ts).astimezone().isoformat(timespec="seconds")
    with open(path, "a", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        if new:
            w.writerow(["last_seen", "power_restored", "plug_name"])
        w.writerow([iso(last_seen_ts), iso(restored_ts), plug])


async def close_quietly(device):
    try:
        await device.protocol.close()
    except Exception:
        pass


async def main():
    email = os.environ.get("TAPO_EMAIL")
    password = os.environ.get("TAPO_PASSWORD")
    if not email or not password:
        print("ERROR: set TAPO_EMAIL and TAPO_PASSWORD environment variables "
              "(your TP-Link account credentials).")
        sys.exit(1)

    devices = {}
    jobs = {}
    try:
        await collect(devices, email, password, jobs)
    finally:
        for job in jobs.values():
            job.cancel()
        await asyncio.gather(*jobs.values(), return_exceptions=True)
        for device in devices.values():
            await close_quietly(device)


async def collect(devices, email, password, jobs):
    plugs = CFG["plugs"]
    interval = CFG["interval_seconds"]
    log_path = CFG["log_path"]

    modes = {}
    print(f"Probing {len(plugs)} plug(s)...")
    for name, ip in plugs.items():
        try:
            devices[name] = await connect(ip, email, password)
            modes[name] = await probe_mode(devices[name])
            print(f"  {name} ({ip}): {modes[name]}")
        except Exception as e:
            print(f"  {name} ({ip}): connection failed ({type(e).__name__}: {e}) "
                  f"- will keep retrying")

    if modes and all(m == "power-only" for m in modes.values()):
        print("\nNOTE: none of your plugs answered get_emeter_data - this "
              "firmware does not expose voltage. Logging power only; the "
              "voltage column will stay empty.")

    write_header = not log_path.exists() or log_path.stat().st_size == 0
    if not write_header:
        # Extend legacy files once, preserving a backup and blank historical amps.
        import shutil
        with log_path.open() as existing:
            header = next(csv.reader(existing))
            if header == ["timestamp", "plug_name", "voltage_V", "power_W"]:
                backup = log_path.with_suffix(".legacy.csv")
                if not backup.exists():
                    shutil.copyfile(log_path, backup)
                temp = log_path.with_suffix(".tmp")
                with temp.open("w", newline="") as output:
                    writer = csv.writer(output)
                    writer.writerow(header + ["current_A"])
                    for row in csv.reader(existing):
                        writer.writerow(row + [""])
                temp.replace(log_path)
    state = load_state()
    print(f"\nLogging every {interval}s -> {log_path} (Ctrl+C to stop)")

    loop = asyncio.get_running_loop()
    next_meter_update = {}
    last_sync, next_sync, previous_sample = {}, {}, {}

    async def recover(device, name, started):
        try:
            if await sync(device, name, last_sync.get(name)):
                last_sync[name] = started
                next_sync[name] = started + 300
            else:
                next_sync[name] = started + 60
        except Exception as error:
            next_sync[name] = started + 60
            print(f"{name}: history retry pending ({type(error).__name__})")

    while True:
        cycle_start = loop.time()
        rows = []
        for name, ip in plugs.items():
            try:
                if name not in devices:
                    devices[name] = await connect(ip, email, password)
                    modes[name] = await probe_mode(devices[name])
                voltage, power, on_time, amps, status = await read_sample(devices[name], modes[name])
                now_ts = time.time()
                # Wall time advances through macOS sleep even when loop.time() pauses.
                if now_ts - previous_sample.get(name, now_ts) > max(10, interval*3):
                    next_sync[name] = 0
                previous_sample[name] = now_ts
                if now_ts >= next_sync.get(name, 0) and (name not in jobs or jobs[name].done()):
                    jobs[name] = asyncio.create_task(recover(devices[name], name, now_ts))
                outage = check_outage(name, on_time, now_ts, state, status)
                if cycle_start >= next_meter_update.get(name, 0):
                    next_meter_update[name] = cycle_start + 60
                    try:
                        reply = await asyncio.wait_for(
                            devices[name].protocol.query({"get_energy_usage": None}), 3)
                        energy = reply["get_energy_usage"]
                        state[name]["meter"] = {
                            "timestamp": now_ts,
                            "today": energy.get("today_energy"),
                            "month": energy.get("month_energy"),
                        }
                    except Exception as error:
                        print(f"{name}: energy counters unavailable ({type(error).__name__})")
                if outage:
                    record_outage(name, *outage)
                    print(f"*** Possible interruption on '{name}': on-time reset "
                          f"after {datetime.fromtimestamp(outage[0]):%Y-%m-%d %H:%M:%S}, "
                          f"on again around {datetime.fromtimestamp(outage[1]):%Y-%m-%d %H:%M:%S}")
                ts = datetime.fromtimestamp(now_ts).astimezone().isoformat(timespec="seconds")
                v_str = f"{voltage:.1f}" if voltage is not None else ""
                rows.append([ts, name, v_str, f"{power:.3f}", amps])
                v_disp = f"{voltage:6.1f} V" if voltage is not None else "   -   "
                print(f"[{ts}] {name:12s} {v_disp}  {power:7.1f} W")
            except Exception as e:
                dead = devices.pop(name, None)
                if dead is not None:
                    await close_quietly(dead)
                print(f"[{datetime.now().isoformat(timespec='seconds')}] "
                      f"{name}: ERROR {type(e).__name__}: {e}")

        if rows:
            with open(log_path, "a", newline="", encoding="utf-8") as f:
                writer = csv.writer(f)
                if write_header:
                    writer.writerow(["timestamp", "plug_name", "voltage_V", "power_W", "current_A"])
                    write_header = False
                writer.writerows(rows)
            save_state(state)

        # fixed cadence: subtract the time spent querying the plugs
        await asyncio.sleep(max(0.5, interval - (loop.time() - cycle_start)))


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\nStopped.")
