"""Is a set of readings believable?

``problems`` takes the dict that ``protocol.async_fetch`` returns and lists values
that are impossible or contradict each other. Most decoding mistakes (wrong
offset, scale, sign or missing-value marker) show up that way even when each
number looks reasonable alone.

It cannot see a mistake that is consistent with everything else on the console,
such as a wind vane mounted the wrong way round. Only an outside reference can:
see ``direction_offset`` and check_station.py.
"""

from __future__ import annotations

from datetime import datetime
import math

# (lowest, highest) believable value, by exact key or by the start of the key.
TEMP = (-60, 140)
RANGES = {
    "outside_temp": TEMP, "inside_temp": (20, 130), "dew_point": (-80, 90),
    "heat_index": (-60, 180), "wind_chill": (-110, 140), "thsw": (-110, 200),
    "outside_humidity": (1, 100), "inside_humidity": (1, 100),
    "barometer": (25, 32.5), "altimeter": (25, 32.5), "abs_pressure": (16, 32.5),
    "wind_speed": (0, 200), "wind_avg": (0, 200), "wind_gust": (0, 200),
    "uv_index": (0, 16), "solar_radiation": (0, 1800),
    "console_battery_v": (3, 7),
    "latitude": (-90, 90), "longitude": (-180, 180), "elevation_ft": (-1400, 30000),
}
DIRECTIONS = ("wind_dir", "wind_gust_dir")
# Highs and lows kept by the console, and the current reading each one brackets.
HIGHS_AND_LOWS = {
    "outside_temp": 0.5, "inside_temp": 0.5, "dew_point": 1.0, "outside_humidity": 1,
    "inside_humidity": 1, "barometer": 0.02, "wind_speed": 1, "wind_chill": 1.0, "heat_index": 1.0,
}
CLOCK_TOLERANCE = 90  # seconds


def _range_for(key: str) -> tuple[float, float] | None:
    if key.endswith(("_time", "_clicks", "_stamp", "_samples", "_status", "_dir")):
        return None
    name = key.removeprefix("archive_")
    matches = [prefix for prefix in RANGES if name == prefix or name.startswith(prefix + "_")]
    return RANGES[max(matches, key=len)] if matches else None


def dew_point_f(temp_f: float, humidity: float) -> float:
    """Magnus formula, worked out independently of the console."""
    celsius = (temp_f - 32) / 1.8
    gamma = math.log(humidity / 100) + 17.62 * celsius / (243.12 + celsius)
    return 243.12 * gamma / (17.62 - gamma) * 1.8 + 32


def altimeter_inhg(station_inhg: float, elevation_ft: float) -> float:
    """NOAA altimeter setting from the pressure measured at the station."""
    hpa = station_inhg * 33.8639 - 0.3
    height = elevation_ft * 0.3048
    n = 0.190284
    return hpa * (1 + (1013.25**n * 0.0065 / 288) * height / hpa**n) ** (1 / n) / 33.8639


def problems(data: dict, *, click_in: float = 0.01, now: datetime | None = None) -> list[str]:
    """Everything wrong with ``data``; an empty list means it all hangs together."""
    out: list[str] = []
    get = data.get

    def at_most(low_key: str, high_key: str, slack: float = 0) -> None:
        low, high = get(low_key), get(high_key)
        if low is not None and high is not None and low > high + slack:
            out.append(f"{low_key} ({low}) is above {high_key} ({high})")

    for key, value in data.items():
        if value is None or isinstance(value, (str, list, datetime)):
            continue
        if bounds := _range_for(key):
            if not bounds[0] <= value <= bounds[1]:
                out.append(f"{key} = {value} is outside {bounds[0]}..{bounds[1]}")
        if (key in DIRECTIONS or key.endswith("_dir")) and not 0 <= value <= 360:
            out.append(f"{key} = {value} is not a compass direction")
        if key.startswith("rx_") or key.endswith("_clicks"):
            if value < 0:
                out.append(f"{key} = {value} is a negative count")

    # Highs and lows bracket the current reading and widen from day to month to year.
    for metric, slack in HIGHS_AND_LOWS.items():
        at_most(metric, f"{metric}_hi_day", slack)
        at_most(f"{metric}_lo_day", metric, slack)
        for shorter, longer in (("day", "month"), ("month", "year")):
            at_most(f"{metric}_hi_{shorter}", f"{metric}_hi_{longer}", slack)
            at_most(f"{metric}_lo_{longer}", f"{metric}_lo_{shorter}", slack)

    # A gust cannot be weaker than the average over the same ten minutes.
    at_most("wind_avg_10min", "wind_gust_10min", 0.5)

    at_most("rain_15min_clicks", "rain_1h_clicks")
    at_most("rain_1h_clicks", "rain_24h_clicks")
    at_most("rain_day_clicks", "rain_24h_clicks", 1)
    at_most("rain_day_clicks", "rain_month_clicks")
    at_most("rain_month_clicks", "rain_year_clicks")
    # The console reports storm rain in inches whatever the collector.
    if get("storm_rain_in") is not None and get("rain_year_clicks") is not None:
        if get("storm_rain_in") > get("rain_year_clicks") * click_in + 0.05:
            out.append(f"storm_rain_in ({get('storm_rain_in')}) is more than the year's rain")

    at_most("dew_point", "outside_temp", 1)
    if get("outside_temp") is not None and get("outside_humidity"):
        expected = dew_point_f(get("outside_temp"), get("outside_humidity"))
        if get("dew_point") is not None and abs(get("dew_point") - expected) > 3:
            out.append(f"dew_point ({get('dew_point')}) should be about {expected:.0f} for this temperature and humidity")
    at_most("wind_chill", "outside_temp", 1)

    if get("altimeter") and get("abs_pressure") and get("elevation_ft") is not None:
        expected = altimeter_inhg(get("abs_pressure"), get("elevation_ft"))
        if abs(get("altimeter") - expected) > 0.05:
            out.append(f"altimeter ({get('altimeter')}) should be about {expected:.3f} for this pressure and elevation")
    if get("altimeter") and get("barometer") and abs(get("altimeter") - get("barometer")) > 0.5:
        out.append(f"altimeter ({get('altimeter')}) and barometer ({get('barometer')}) disagree")

    at_most("sunrise", "sunset")
    at_most("archive_outside_temp_lo", "archive_outside_temp", 0.5)
    at_most("archive_outside_temp", "archive_outside_temp_hi", 0.5)
    at_most("archive_wind_avg", "archive_wind_hi", 1)

    if now and get("console_clock"):
        drift = (get("console_clock") - now).total_seconds()
        if abs(drift) > CLOCK_TOLERANCE:
            out.append(f"console clock is {abs(drift) / 60:.0f} min {'fast' if drift > 0 else 'slow'}")
    return out


def direction_offset(pairs: list[tuple[float, float]]) -> tuple[float, float]:
    """How far the station's wind directions are turned from a reference.

    ``pairs`` holds (station, reference) directions for windy moments. Returns the
    mean difference in -180..180 degrees and how consistent it is, from 0 (random)
    to 1 (every pair differs by the same amount).
    """
    if not pairs:
        return 0.0, 0.0
    sin = sum(math.sin(math.radians(s - r)) for s, r in pairs) / len(pairs)
    cos = sum(math.cos(math.radians(s - r)) for s, r in pairs) / len(pairs)
    return math.degrees(math.atan2(sin, cos)), math.hypot(sin, cos)


def vane_looks_turned(pairs: list[tuple[float, float]]) -> bool | None:
    """True or False once there is enough consistent wind to judge, otherwise None."""
    offset, consistency = direction_offset(pairs)
    if len(pairs) < 6 or consistency < 0.5:
        return None
    return abs(offset) > 60
