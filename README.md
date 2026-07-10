# tapo-voltage-monitor

**Log and visualize mains voltage using TP-Link Tapo P110/P115 smart plugs — no extra hardware.**

[Русская версия](README.ru.md)

Officially, Tapo plugs don't report voltage: the app shows watts only, and the
known API calls (`get_current_power`, `get_energy_usage`) carry no voltage
field. But the metering chip inside measures volts and amps anyway (it has to,
to compute watts), and the firmware answers an undocumented local call —
`get_emeter_data` — that returns them:

```json
{"current_ma": 744, "voltage_mv": 234120, "power_mw": 141916, "energy_wh": 124}
```

This project polls that call every few seconds, logs to CSV, and serves a
local web dashboard. Useful when appliances keep dying and you suspect your
mains is sagging or surging — a week of data is a solid argument for your
utility company.

![dashboard](screenshots/dashboard.png)

## Features

- **Voltage + power logging** from any number of plugs to a plain CSV
- **Web dashboard** (`localhost:8765`): live tiles, voltage chart with the
  normal-range band, power chart, time ranges (1h / 24h / 7d / all), dark mode
- **Sags stay visible at any zoom**: long ranges are averaged into ~500
  points, but each point keeps its min–max envelope, and out-of-norm extremes
  are marked red
- **Out-of-norm events table**: consecutive bad samples grouped into events
  with start, duration and the extreme value — ready for a complaint
- **Offline report** (`analyze.py`): per-plug min/avg/max, every excursion,
  and a PNG chart
- **Graceful fallback**: if your firmware doesn't answer `get_emeter_data`,
  it logs power only and tells you so — it never fakes data
- No cloud, no external services: everything stays on your machine.
  Dashboard has zero dependencies (stdlib only); the logger needs `python-kasa`.

## Requirements

- TP-Link **Tapo P110 or P115** plug (verified on P110 EU, hw 1.0,
  fw 1.4.6; P110M should work too). P100/P105 have no metering chip.
- A TP-Link (Tapo) account, with **Third-Party Compatibility enabled**:
  Tapo app → Me → Third-Party Services → Third-Party Compatibility.
  If the plug still refuses connections, toggle it off/on and power-cycle
  the plug.
- Python 3.10+

## Quick start

```bash
git clone https://github.com/olehzhelyapov/tapo-voltage-monitor
cd tapo-voltage-monitor
pip install -r requirements.txt
```

1. Edit `config.json` — your plugs' names and IPs:

   ```json
   {
     "plugs": { "living_room": "192.168.1.135", "bedroom": "192.168.1.129" },
     "interval_seconds": 3,
     "dashboard_port": 8765,
     "voltage_norm": [207, 253]
   }
   ```

   Tip: reserve the plugs' IPs in your router (DHCP reservation), otherwise
   they will change one day and the monitor will lose them.
   `voltage_norm` is `[207, 253]` for 230 V countries (±10 %); use
   `[114, 126]` for 120 V regions.

2. Set your TP-Link account credentials as environment variables
   (they are never written to any file):

   ```bash
   # Linux / macOS
   export TAPO_EMAIL="you@example.com" TAPO_PASSWORD="..."
   # Windows (persists for future sessions)
   setx TAPO_EMAIL "you@example.com"
   setx TAPO_PASSWORD "..."
   ```

3. Run:

   ```bash
   python monitor.py      # starts logging to power_log.csv
   python dashboard.py    # serves http://localhost:8765
   ```

   On Windows, `start.bat` launches both and opens the browser.

**No plugs yet?** `python demo_data.py` writes a synthetic week of data so
you can explore the dashboard first.

## CSV format

```csv
timestamp,plug_name,voltage_V,power_W
2026-07-10T18:50:14+03:00,living_room,234.3,169.9
```

Append-only; safe to stop and restart the monitor at any time.

## Accuracy & limitations

- The plug's meter is not a calibrated voltmeter: expect **±1–2 V** absolute
  error. Trends, sags and surges are what it's good at.
- One sample every ~3 s (the chip itself updates about once a second).
  Events shorter than a few seconds — and especially microsecond transients,
  the classic electronics killer — are invisible to any smart plug. If your
  log looks clean but devices still die, suspect transients and get a surge
  protector / UPS.
- `get_emeter_data` is undocumented. TP-Link may remove it in a future
  firmware — if that happens the monitor drops to power-only logging and
  says so.

## Troubleshooting

| Symptom | Fix |
|---|---|
| `Unauthorized / FORBIDDEN` on connect | Enable Third-Party Compatibility (see above), then power-cycle the plug; give it a few minutes |
| `discover_single` times out | Wrong IP, or the plug is on another subnet/VLAN; check the router's client list |
| Voltage column empty | Your firmware doesn't answer `get_emeter_data` — update the firmware in the Tapo app and restart the monitor |
| Dashboard empty | Is `monitor.py` running? Does `power_log.csv` grow? |

## How it works

`monitor.py` connects locally (KLAP protocol) via
[python-kasa](https://github.com/python-kasa/python-kasa) and issues a raw
`{"get_emeter_data": null}` query — the same transport the Tapo app uses,
just a call the app never makes. Nothing goes through the TP-Link cloud
except the initial handshake credentials check. The trick was found by
comparing device dumps collected by the python-kasa community.

## License

MIT. Not affiliated with TP-Link. Use at your own risk.
