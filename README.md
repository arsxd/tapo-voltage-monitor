# tapo-voltage-monitor

A local dashboard for the TP-Link Tapo P110. Watch power, voltage and current, record appliance and standby tests, and estimate running costs. The dashboard also supports Kerala KSEB domestic tariff estimates and an optional household forecast from manually entered main-meter readings.

## Screenshots

The home dashboard in Chrome with demo readings.

### Light theme

![Light-theme home dashboard with live readings, appliance list and power chart](screenshots/home-light.png)

### Dark theme

![Dark-theme home dashboard with live readings, appliance list and power chart](screenshots/dashboard.png)

[View the appliance cost planner](screenshots/appliance-costs.png)

## Quick start on macOS

```sh
git clone https://github.com/arsxd/tapo-voltage-monitor
cd tapo-voltage-monitor
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
"./Start Tapo Monitor.command"
```

Enter the plug's IPv4 address and your TP-Link account login when prompted. Keep Terminal open while recording. Open [the local dashboard](http://localhost:8765/) if it does not open automatically.

To enable optional Keychain storage, run `swiftc tapo-keychain.swift -o .venv/bin/tapo-keychain` before launching. This requires the macOS command-line developer tools.

Use **Appliance costs** to select a representative test and enter monthly usage. Configure rates under **Electricity pricing**. Household forecasts use cumulative readings from the main meter. Usage settings and manual readings are stored in the current browser. See [plug history](HISTORY.md) for backfill and import behavior.

The launcher offers phone access over your home Wi-Fi. Keep the Mac running while using the dashboard. Local configuration, logs and appliance recordings are ignored by Git. The original project is [KartoshaHv/tapo-voltage-monitor](https://github.com/KartoshaHv/tapo-voltage-monitor).

## Tests

Run `.venv/bin/python -m unittest test_dashboard test_plug_history` from the project directory.

## Manual setup and background


**Watch the voltage in your wall outlets using a TP-Link Tapo smart plug — no voltmeter needed.**

[Русская версия](README.ru.md)

## Why

A power supply, router or other gadget died at home — and you suspect bad
electricity? You can check that with a Tapo P110 or P115 smart plug you may
already own.

The Tapo app only shows watts. But the chip inside the plug actually measures
voltage too — TP-Link just never shows it anywhere. This program knows how to
get it out.

It records the voltage every few seconds and shows a friendly page in your
browser: a chart, live numbers, and a list of every moment the voltage went
outside the safe range. It also detects **blackouts**: the plug has an
internal "seconds since power came back" counter, and when that counter
resets, the tool knows the power was out — even if your computer was off
during the outage. A week of such records is solid evidence for a
conversation with your utility company.

## What the numbers mean

In 230 V countries the standard allows **207 to 253 V** — that's the gray
band on the chart. As long as the line stays inside it, all is well. When the
voltage strays outside, that's trouble: the program marks the moment in red
and adds it to the events table — when it happened, how long it lasted and
how far it went. (Live in a 120 V country? Set `voltage_norm` to
`[114, 126]` in the config.)

## What you need

- **A TP-Link Tapo P110 or P115 smart plug.** The cheaper P100/P105 won't
  work — they have no metering chip. The plug must be set up in the Tapo app
  and connected to your Wi-Fi.
- **A computer to do the recording** (any Windows / Mac / Linux machine on
  the same home network). While it's off or asleep, recording pauses.
- **Python** — a free runtime this program runs on. Download it from
  [python.org/downloads](https://www.python.org/downloads/) and make sure to
  tick **"Add Python to PATH"** during installation.

## Setup (once, ~10 minutes)

### Step 1. Allow access to the plug

In the Tapo app on your phone: **Me → Third-Party Services → Third-Party
Compatibility → enable**. Without this the plug refuses to talk to the
program. If connections still fail later, toggle the setting off and on
again and unplug the plug from the wall for 10 seconds.

### Step 2. Find the plug's address

Every device on your home network has an address like `192.168.1.135`.
You can see it in the Tapo app: open the plug → gear icon → **Device Info**
→ the IP line.

It's a good idea to "pin" that address in your router settings (the feature
is usually called DHCP reservation or "static IP") — otherwise the router
may hand the plug a different address one day and the program will lose it.
Don't know how? No problem — just re-check the address if things stop working.

### Step 3. Download and install the program

Open a terminal (on Windows: press Start, type `powershell`, Enter) and run
these one by one:

```
git clone https://github.com/arsxd/tapo-voltage-monitor
cd tapo-voltage-monitor
pip install -r requirements.txt
```

No `git`? Even simpler: on the project's GitHub page press the green
**Code → Download ZIP** button, unpack it anywhere, open a terminal in that
folder and run just `pip install -r requirements.txt`.

### Step 4. Enter your plugs

Open `config.json` with any text editor and put in your own addresses.
Name the plugs whatever feels natural:

```json
{
  "plugs": { "living_room": "192.168.1.135", "bedroom": "192.168.1.129" },
  "interval_seconds": 3,
  "dashboard_port": 8765,
  "voltage_norm": [207, 253]
}
```

One plug is fine too — just keep a single line.

### Step 5. Give the program your Tapo login

The program connects to the plugs with your Tapo app email and password.
To keep the password out of the files, it's stored in your system's
environment. In the terminal run (with your own values):

```
# Windows — then CLOSE the terminal and open a new one
setx TAPO_EMAIL "you@example.com"
setx TAPO_PASSWORD "your_password"

# Mac / Linux
export TAPO_EMAIL="you@example.com" TAPO_PASSWORD="your_password"
```

## Using it

On Windows, double-click **start.bat** in the program folder. Two black
windows appear (the data collector and the mini-site with the charts — don't
close them, minimizing is fine) and your browser opens with the dashboard.

If the browser didn't open, type **http://localhost:8765** in the address bar.

The buttons in the top-right corner switch the period: hour, day, week, all
time. The page refreshes itself every 10 seconds.

On Mac and Linux run `python monitor.py` and `python dashboard.py` in two
terminals instead of start.bat.

**Want a preview before buying anything?** Run `python demo_data.py` — it
invents a plausible week of data so you can explore the dashboard with no
plugs at all.

To gather useful evidence, let the computer run for at least a day — ideally
a week — and disable sleep mode (Settings → System → Power → Sleep: never),
or the recording will keep pausing.

## Honest limitations

- The plug is not a professional instrument: readings can be off by 1–2 V.
  But sags and surges — the interesting part — show up perfectly.
- One reading every 3 seconds. Very short spikes (fractions of a second) are
  physically invisible to any smart plug. If your chart looks perfectly calm
  but devices keep dying, the likely culprit is exactly such micro-spikes —
  and the cure is a good surge protector or a UPS, not more measuring.
- The way we read voltage is unofficial (TP-Link doesn't document it). A
  future firmware update could remove it — in that case the program tells
  you honestly and keeps logging at least the power.
- Blackout detection can't tell a real outage from someone unplugging the
  plug — for the plug those are the same event. And if the power went out
  several times within one gap, it's counted as one outage (the counter
  only remembers the last time power came back).

## Something's not working?

| What happened | What to do |
|---|---|
| `FORBIDDEN` or `Unauthorized` error | Step 1 wasn't done or hasn't reached the plug yet: toggle Third-Party Compatibility off/on, unplug the plug for 10 seconds, wait a couple of minutes |
| The plug can't be found | Check the address (step 2) — the router may have changed it. The computer and the plug must be on the same network |
| Voltage column is empty | Your firmware doesn't expose voltage — update the plug in the Tapo app (gear icon → Firmware Update) and restart the program |
| Dashboard is empty / "No data" | Make sure the monitor.py window is open and printing numbers |
| `python is not recognized...` | Python was installed without the "Add Python to PATH" checkbox — reinstall with it ticked |

## For the curious: how it works

Everything is written to a plain `power_log.csv` file — you can open it in
Excel. The program talks to the plug directly over your home network
(nothing is sent to the internet) using the
[python-kasa](https://github.com/python-kasa/python-kasa) library, and asks
it an undocumented command — `get_emeter_data` — the one where the firmware
reveals volts and amps:

```json
{"current_ma": 744, "voltage_mv": 234120, "power_mw": 141916}
```

The trick was found by comparing device dumps collected by the python-kasa
community. There's also `analyze.py` — it produces a text report and a chart
image without the browser.

## Credits and license

This project builds on [Oleh Zhelyapov’s Tapo Voltage Monitor](https://github.com/KartoshaHv/tapo-voltage-monitor). The dashboard uses [Bilal Abdullah Gürşen’s Liquid Glass engine](https://github.com/bilalgursen/liquid-glass), which credits [Kelvin Zhang’s Glisse](https://github.com/0kzh/glisse) for its bezel optics. See [LICENSE](LICENSE) and [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) for the MIT terms.

MIT — use it freely. Not affiliated with TP-Link. We take no responsibility
for burned-out electronics — though saving them is the whole point :)
