#!/usr/bin/env python3
"""Show the charging fields of the real TeslaFi feed.

Read-only: only requests the latest data, and never sends a command to the car.
The output leaves out the token, the VIN and the location.
"""

from __future__ import annotations

import json
from pathlib import Path
import sys
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from check_secrets import read_env

URL = "https://www.teslafi.com/feed.php"
SHOW = ("Date", "carState", "charging_state", "chargeNumber", "fast_charger_present")
SHOW_MATCHING = ("energy", "kwh", "charger_")
PRESENCE_ONLY = ("vin", "latitude", "longitude", "location")


def fetch(token: str, command: str) -> dict:
    """Request a feed. Errors must not include the response, which may be private."""
    request = Request(
        f"{URL}?{urlencode({'command': command})}",
        headers={"Authorization": f"Bearer {token}", "User-Agent": "ha-teslafi"},
    )
    try:
        with urlopen(request, timeout=15) as response:
            data = json.load(response)
    except HTTPError as err:
        sys.exit(f"TeslaFi returned HTTP {err.code}")
    except URLError as err:
        sys.exit(f"Could not reach TeslaFi: {err.reason}")
    except ValueError:
        sys.exit("TeslaFi did not return JSON: check the token")
    if not isinstance(data, dict) or "vin" not in data:
        sys.exit("TeslaFi returned no vehicle data: check the token")
    return data


def main() -> None:
    """Print a redacted summary of both feeds the integration uses."""
    env = read_env(Path(__file__).parent.parent / ".env")
    token = env.get("TESLAFI_API_TOKEN")
    if not token:
        sys.exit("Set TESLAFI_API_TOKEN in .env first")

    for title, command in (("current", ""), ("lastGood", "lastGood")):
        data = fetch(token, command)
        print(f"== {title} ({len(data)} fields)")
        for key in sorted(data):
            if key in SHOW or any(part in key.lower() for part in SHOW_MATCHING):
                print(f"{key} = {data[key]!r}")
        for key in PRESENCE_ONLY:
            print(f"{key}: {'present' if data.get(key) else 'empty'}")


if __name__ == "__main__":
    main()
