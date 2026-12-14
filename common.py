"""Shared config loading for monitor.py / dashboard.py / analyze.py."""

import json
from pathlib import Path

BASE = Path(__file__).parent


def load_config():
    local_config = BASE / "config.local.json"
    config_path = local_config if local_config.exists() else BASE / "config.json"
    with config_path.open(encoding="utf-8") as f:
        cfg = json.load(f)
    cfg.setdefault("interval_seconds", 3)
    cfg.setdefault("dashboard_port", 8765)
    cfg.setdefault("voltage_norm", [207, 253])
    cfg.setdefault("log_file", "power_log.csv")
    cfg["log_path"] = BASE / cfg["log_file"]
    cfg["outages_path"] = BASE / "outages.csv"
    cfg["state_path"] = BASE / "monitor_state.json"
    return cfg
