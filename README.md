# Tapo Voltage Monitor

[![Tests](https://github.com/arsxd/tapo-voltage-monitor/actions/workflows/tests.yml/badge.svg)](https://github.com/arsxd/tapo-voltage-monitor/actions/workflows/tests.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue)](LICENSE)

A local energy dashboard for the TP-Link Tapo P110. Track live power, voltage and current, compare appliance tests, and estimate running costs using a flat rate or Kerala's KSEB domestic tariff.

### Home dashboard

![Home dashboard with live readings, appliance list and power chart](screenshots/home-light.png)

### Appliance cost planner

![Appliance cost planner with a selected recording and monthly and yearly estimates](screenshots/appliance-costs.png)

Screenshots show the running app with synthetic readings.

## Quick start on macOS

You need Python 3, a P110 configured in the Tapo app, the plug's LAN IPv4 address and your TP-Link login. Keep your Mac and plug on the same home network. If the Tapo app offers **Third-Party Compatibility**, check that setting if the plug refuses local access.

```sh
git clone https://github.com/arsxd/tapo-voltage-monitor
cd tapo-voltage-monitor
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
"./Start Tapo Monitor.command"
```

Enter the address listed in the plug's **Device Info** and follow the login prompts. The launcher opens [the dashboard](http://localhost:8765/). Keep its Terminal window open while recording and press Ctrl+C to stop.

For optional Keychain support, install the macOS command-line developer tools and run `swiftc tapo-keychain.swift -o .venv/bin/tapo-keychain` before launching. Use `"./Start Tapo Monitor.command" --change-login` to enter a different login.

## Try it without a plug

From a **fresh clone** with dependencies installed, run these commands, then open [localhost:8765](http://localhost:8765/). Stop any other dashboard using that port first. The demo generates a week of synthetic readings in the configured log and refuses to overwrite a populated log.

```sh
.venv/bin/python demo_data.py
.venv/bin/python dashboard.py
```

Choose **7d** to see the full sample period. For a manual launch, custom configuration or multiple plugs, see [manual setup](docs/manual-setup.md).

## Use the dashboard

| Task | Where to start |
| --- | --- |
| Monitor a plug | **Live** shows readings and charts. Voltage and current depend on what the plug exposes. |
| Measure an appliance | **Start test** records a named run. Drag on the chart to tag an earlier interval. |
| Compare operating costs | **Appliance costs** lets you pick a recorded run or average eligible tests and enter expected monthly use. |
| Measure idle use | Record a separate standby test with the appliance powered but unused. |
| Estimate your household bill | Under **Pricing**, add cumulative readings from your main electricity meter and an expected bill date. |
| Recover supported plug history | See [plug history and file import](HISTORY.md) for the available readings and how they are combined with the local log. |

## Data and limitations

- Live logging, the dashboard and phone access require the host computer to be running. Some P110 firmware exposes stored history that can fill gaps after reconnecting.
- A P110 measures the connected load. Household forecasts use manually entered main-meter readings and assume the observed daily usage continues. KSEB estimates use the configured tariff assumptions and can differ from the utility bill.
- The desktop dashboard listens on loopback. The optional PIN-paired phone relay is for trusted home Wi-Fi and uses HTTP. Keep it off public networks and do not forward the port through your router.
- Plug configuration and logs stay in the project directory. Pricing preferences, usage settings and manual meter readings stay in the browser that entered them.

## Development

See [Contributing](CONTRIBUTING.md) for tests, file layout and reporting bugs. Report security issues through the [security policy](SECURITY.md).

## Credits and license

Based on [Oleh Zhelyapov’s Tapo Voltage Monitor](https://github.com/KartoshaHv/tapo-voltage-monitor). The dashboard bundles [Bilal Abdullah Gürşen’s Liquid Glass engine](https://github.com/bilalgursen/liquid-glass), which credits [Kelvin Zhang’s Glisse](https://github.com/0kzh/glisse) for its bezel optics. See the [MIT license](LICENSE) and [third-party notices](THIRD_PARTY_NOTICES.md).

This project is independent of TP-Link and KSEB.
