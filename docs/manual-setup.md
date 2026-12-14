# Manual setup

For macOS, start with the [launcher instructions](../README.md#quick-start-on-macos). The Python monitor and dashboard can also be run directly. The Windows helper uses the Python executable on your PATH. The macOS Keychain helper and home Wi-Fi relay are macOS-specific.

1. Create a virtual environment and install `requirements.txt`.
2. Copy `config.json` to `config.local.json`. Replace the example entries under `plugs` with names and LAN IP addresses. The monitor and dashboard use this local file when present.
3. Set `TAPO_EMAIL` and `TAPO_PASSWORD` in the monitor process environment. Use session-only environment variables or your system's credential manager. Keep credentials out of config files and shell history.
4. Run `python monitor.py` in one terminal and `python dashboard.py` in another, using the virtual environment's Python. Open [localhost:8765](http://localhost:8765/) or the port you configured.

`interval_seconds` sets the polling interval. `voltage_norm` sets the reference band displayed by the voltage tools. `log_file` names the measurement CSV. Keep local configuration, raw logs and session data outside public reports.

If the dashboard is empty, check the monitor terminal first for authentication or connection errors. Verify the plug IP in the Tapo app and confirm both processes loaded the same configuration. If watts work but other readings are absent, include the plug model and firmware version in a sanitized issue report.

The [older Russian guide](../README.ru.md) documents the original monitor. Use the current English README for the appliance dashboard and macOS launcher.
