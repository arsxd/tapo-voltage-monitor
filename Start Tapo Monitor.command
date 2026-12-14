#!/bin/zsh
set -eu
unsetopt BG_NICE

cd -- "${0:A:h}"
python="$PWD/.venv/bin/python"

if [[ ! -x "$python" ]]; then
    print -u2 'Create the project virtual environment and install dependencies using the README.'
    exit 1
fi

saved_ip=$("$python" - <<'CONFIG'
import json
from pathlib import Path

path = Path("config.local.json")
if path.exists():
    config = json.loads(path.read_text())
    print(config.get("plugs", {}).get("P110", ""))
CONFIG
)

if [[ -n "$saved_ip" ]]; then
    read -r "plug_ip?P110 IP address [$saved_ip] (Return to reuse): "
    plug_ip=${plug_ip:-$saved_ip}
else
    read -r 'plug_ip?P110 IP address (Tapo app → plug → gear → Device Info): '
fi

"$python" - "$plug_ip" <<'PY'
import ipaddress
import json
from pathlib import Path
import sys

try:
    address = ipaddress.IPv4Address(sys.argv[1].strip())
except ipaddress.AddressValueError:
    sys.exit("Enter the IPv4 address shown in the Tapo app.")

config_path = Path("config.local.json")
template = config_path if config_path.exists() else Path("config.json")
config = json.loads(template.read_text())
config["plugs"] = {"P110": str(address)}
config_path.write_text(json.dumps(config, indent=2) + "\n")
PY

keychain="$PWD/.venv/bin/tapo-keychain"
saved_login=""
if [[ -x "$keychain" && "${1:-}" != "--change-login" ]]; then
    saved_login=$("$keychain" read) || saved_login=""
fi

if [[ "$saved_login" == *$'\n'* ]]; then
    TAPO_EMAIL=${saved_login%%$'\n'*}
    TAPO_PASSWORD=${saved_login#*$'\n'}
else
    read -r 'TAPO_EMAIL?TP-Link account email: '
    read -rs 'TAPO_PASSWORD?TP-Link account password (hidden): '
    print
    if [[ -z "$TAPO_EMAIL" || -z "$TAPO_PASSWORD" ]]; then
        print -u2 'Both the account email and password are required.'
        exit 1
    fi
    if [[ -x "$keychain" ]]; then
        read -r 'remember_login?Remember this login in macOS Keychain? [y/N] '
        if [[ "$remember_login" == [yY] ]] && ! printf '%s\n%s' "$TAPO_EMAIL" "$TAPO_PASSWORD" | "$keychain" save; then
            print -u2 'Could not save the login. Continuing for this run.'
        fi
    fi
fi
unset saved_login

"$python" dashboard.py &
dashboard_pid=$!
trap 'kill "$dashboard_pid" 2>/dev/null || true' EXIT
trap 'exit 130' INT TERM

for attempt in {1..20}; do
    if ! kill -0 "$dashboard_pid" 2>/dev/null; then
        print -u2 'The dashboard could not start. Check the error above.'
        exit 1
    fi
    if /usr/bin/curl --silent --fail --max-time 1 http://127.0.0.1:8765/ >/dev/null; then
        break
    fi
    sleep 0.2
done
"$python" mobile.py "$dashboard_pid" &
mobile_pid=$!
trap 'kill "$mobile_pid" "$dashboard_pid" 2>/dev/null || true' EXIT
open http://localhost:8765/
print 'Keep this Terminal window open to record readings. Press Ctrl+C to stop.'
TAPO_EMAIL="$TAPO_EMAIL" TAPO_PASSWORD="$TAPO_PASSWORD" "$python" monitor.py
