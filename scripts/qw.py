#!/usr/bin/env python3
"""QWeather (和风天气) quick lookup: current conditions, daily and
hourly forecasts as compact JSON.

Uses the v1 coordinate-based API (GET /weather/v1/current|daily|hourly
/{latitude}/{longitude} on the dedicated host; latitude first).

The credential never appears in this script: fetch() comes from a helper
(custom.qweather) that reads it from a local config file
(~/workspace/weather/config.local.json, 0600). The helper prefers JWT
auth (Ed25519; config {"jwt": {"kid", "iss", "sub", "private_key"}},
sent as Authorization: Bearer) and falls back to the API key
({"api_key", "api_host"}, X-QW-Api-Key header) when no JWT is
configured or the gateway rejects the token. QWeather limits daily
API KEY request volume from 2027-01-01, so JWT is the durable path.
If you don't use that helper, replace the fetch import with your own
function that GETs https://<your-api-host>/weather/v1/... with either
auth method and returns the parsed JSON.

QWeather keys usually don't include the geo/city-lookup API, so known
places are mapped to "latitude,longitude" in PLACES below. Keep your
own cities OUT of this script: put them in a JSON object
{name: "latitude,longitude"} at $QWEATHER_PLACES_FILE, or by default
~/workspace/weather/places.local.json — entries there override the
examples below, and that file is yours, never part of the template.

Output shape (temperatures and humidity are JSON numbers):
  now:    {place, time, weather, temp_c, feels_like_c, humidity,
           wind, precip_mm}
  daily:  [{date, day, night, temp_max, temp_min, wind_day,
           precip_mm, humidity}]
  hourly: [{time, weather, temp_c, precip_mm, wind}]

Usage:
    python3 qw.py now 北京
    python3 qw.py daily 北京 7
    python3 qw.py hourly 北京
"""
import json
import os
import sys
from pathlib import Path

_HELPER_DIR = os.environ.get(
    "QWEATHER_HELPER_DIR",
    str(Path.home() / "workspace/custom-connectors/custom.qweather/bin"))
sys.path.insert(0, _HELPER_DIR)
from qweather import fetch  # noqa: E402

# Example places. Values are "latitude,longitude" (latitude first, as
# the v1 path requires). Coordinates: Beijing 39.92,116.41 is the
# QWeather doc example; Shanghai 31.23,121.47 and Guangzhou 23.13,113.26
# are WGS84 city centres (gmap.net city-coordinates table).
PLACES = {
    "北京": "39.92,116.41", "beijing": "39.92,116.41",
    "上海": "31.23,121.47", "shanghai": "31.23,121.47",
    "广州": "23.13,113.26", "guangzhou": "23.13,113.26",
}

# User places override (see docstring): silently ignored when absent.
_PLACES_FILE = os.environ.get(
    "QWEATHER_PLACES_FILE",
    str(Path.home() / "workspace/weather/places.local.json"))
try:
    with open(_PLACES_FILE, encoding="utf-8") as _fh:
        PLACES.update(json.load(_fh))
except (OSError, ValueError):
    pass

# v1 wind compass codes (lowercase) -> Chinese wind direction
# (e.g. "东北风3级").
COMPASS = {
    "n": "北风", "nne": "北东北风", "ne": "东北风", "ene": "东东北风",
    "e": "东风", "ese": "东东南风", "se": "东南风", "sse": "南东南风",
    "s": "南风", "ssw": "南西南风", "sw": "西南风", "wsw": "西西南风",
    "w": "西风", "wnw": "西西北风", "nw": "西北风", "nnw": "北西北风",
    "none": "无持续风向", "vrb": "不定风向",
}


def _latlon(place):
    loc = PLACES.get(place, place)
    lat, sep, lon = loc.partition(",")
    if not sep or not lat.strip() or not lon.strip():
        raise ValueError(
            f"unknown place {place!r}: map it to \"latitude,longitude\" "
            "in PLACES or places.local.json")
    return lat.strip(), lon.strip()


def _call(kind, place, extra=None):
    lat, lon = _latlon(place)
    params = {"localTime": "true"}  # v1 defaults to UTC; keep local time
    params.update(extra or {})
    return fetch(f"/weather/v1/{kind}/{lat}/{lon}", params)


def _wind_text(wind):
    if not wind:
        return ""
    direction = COMPASS.get((wind.get("direction") or {}).get("compass", ""), "")
    scale = wind.get("scale")
    return f"{direction}{scale}级" if scale is not None else direction


def _pct(frac):
    """v1 humidity is a 0-1 fraction; output percent."""
    return round(frac * 100) if frac is not None else None


def _amount(precip):
    if not precip:
        return None
    return ((precip.get("amount") or {}).get("value"))


def cmd_now(place):
    d = _call("current", place)
    print(json.dumps({
        "place": place,
        "time": d.get("validTime"),
        "weather": (d.get("condition") or {}).get("text"),
        "temp_c": (d.get("temperature") or {}).get("value"),
        "feels_like_c": (d.get("feelsLike") or {}).get("value"),
        "humidity": _pct(d.get("humidity")),
        "wind": _wind_text(d.get("wind")),
        "precip_mm": _amount(d.get("precipitation")),
    }, ensure_ascii=False))


def _day_precip(d):
    """Daily precipitation total: v1 splits it into daytime/nighttime."""
    total, found = 0.0, False
    for part in ("daytime", "nighttime"):
        v = _amount((d.get(part) or {}).get("precipitation"))
        if v is not None:
            total += v
            found = True
    return round(total, 1) if found else None


def _day_humidity(d):
    """Daily humidity: average of v1 daytime/nighttime fractions, as percent."""
    vals = [(d.get(part) or {}).get("humidity")
            for part in ("daytime", "nighttime")]
    vals = [v for v in vals if v is not None]
    return round(sum(vals) / len(vals) * 100) if vals else None


def cmd_daily(place, days="3"):
    try:
        n = int(days)
    except ValueError:
        n = 3
    n = min(max(n, 1), 10)  # v1 daily: 1-10 days, default 7
    items = _call("daily", place, {"days": str(n)})["days"]
    out = [{
        "date": (d.get("forecastStartTime") or "")[:10],
        "day": ((d.get("daytime") or {}).get("condition") or {}).get("text"),
        "night": ((d.get("nighttime") or {}).get("condition") or {}).get("text"),
        "temp_max": (d.get("temperatureMax") or {}).get("value"),
        "temp_min": (d.get("temperatureMin") or {}).get("value"),
        "wind_day": _wind_text((d.get("daytime") or {}).get("wind")),
        "precip_mm": _day_precip(d),
        "humidity": _day_humidity(d),
    } for d in items]
    print(json.dumps(out, ensure_ascii=False))


def cmd_hourly(place):
    items = _call("hourly", place, {"hours": "24"})["hours"]
    out = [{
        "time": (h.get("forecastTime") or "")[11:16],
        "weather": (h.get("condition") or {}).get("text"),
        "temp_c": (h.get("temperature") or {}).get("value"),
        "precip_mm": _amount(h.get("precipitation")),
        "wind": _wind_text(h.get("wind")),
    } for h in items]
    print(json.dumps(out, ensure_ascii=False))


def main():
    if len(sys.argv) < 3:
        print("usage: qw.py [now|daily|hourly] <place> [days]", file=sys.stderr)
        return 2
    cmd, place = sys.argv[1], sys.argv[2]
    try:
        if cmd == "now":
            cmd_now(place)
        elif cmd == "daily":
            cmd_daily(place, sys.argv[3] if len(sys.argv) > 3 else "3")
        elif cmd == "hourly":
            cmd_hourly(place)
        else:
            print(f"unknown command {cmd}", file=sys.stderr)
            return 2
    except Exception as e:
        print(json.dumps({"ok": False, "error": str(e)[:150]}, ensure_ascii=False))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
