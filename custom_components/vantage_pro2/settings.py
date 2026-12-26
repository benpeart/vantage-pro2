"""Console settings: decoding the EEPROM, encoding changes, and automatic upkeep.

Addresses are from section XIII of Davis's Serial Communication Reference Manual
2.6.1. No Home Assistant dependency, so it can be tested on its own.

Deliberately not offered, because they erase data or can cut off the sensors:
archive interval (SETPER), the CLR... commands, transmitter IDs and baud rate.
"""

from __future__ import annotations

from datetime import datetime, timedelta
import struct

EEPROM_LENGTH = 0x80

LATITUDE, LONGITUDE, ELEVATION = 0x0B, 0x0D, 0x0F
TIME_ZONE, DST_MANUAL, DST_ON, GMT_OFFSET, GMT_OR_ZONE = 0x11, 0x12, 0x13, 0x14, 0x16
UNIT_BITS, SETUP_BITS, RAIN_SEASON_START, ARCHIVE_PERIOD = 0x29, 0x2B, 0x2C, 0x2D
TEMP_IN_CAL, TEMP_OUT_CAL, HUM_IN_CAL, HUM_OUT_CAL, DIR_CAL = 0x32, 0x34, 0x44, 0x45, 0x4D

# Standard-time offset, in minutes from UTC, of each time zone on the setup screen.
ZONE_OFFSETS = [
    -720, -660, -600, -540, -480, -420, -360, -360, -360, -300, -300, -240, -240, -210, -180, -180,
    -120, -60, 0, 0, 60, 60, 60, 120, 120, 120, 120, 120, 180, 180, 210, 240, 270, 300, 330, 360,
    420, 480, 480, 540, 570, 570, 600, 600, 660, 720, 720,
]

# name: (address, first bit, number of bits, choices in the console's order)
CHOICES = {
    "barometer_unit": (UNIT_BITS, 0, 2, ("inHg", "mmHg", "hPa", "mbar")),
    "temperature_unit": (UNIT_BITS, 2, 2, ("°F", "°F (tenths)", "°C", "°C (tenths)")),
    "elevation_unit": (UNIT_BITS, 4, 1, ("feet", "metres")),
    "rain_unit": (UNIT_BITS, 5, 1, ("inches", "mm")),
    "wind_unit": (UNIT_BITS, 6, 2, ("mph", "m/s", "km/h", "knots")),
    "clock_format": (SETUP_BITS, 0, 1, ("12 hour", "24 hour")),
    "date_format": (SETUP_BITS, 2, 1, ("month/day", "day/month")),
    "rain_collector_setting": (SETUP_BITS, 4, 2, ("0.01 in", "0.2 mm", "0.1 mm")),
}

# name: (address, raw units per displayed unit, has a one's complement byte after it)
CALIBRATIONS = {
    "temp_in_cal": (TEMP_IN_CAL, 10, True),
    "temp_out_cal": (TEMP_OUT_CAL, 10, False),
    "hum_in_cal": (HUM_IN_CAL, 1, False),
    "hum_out_cal": (HUM_OUT_CAL, 1, False),
}

# How daylight saving is chosen: automatically, or held on or off.
DST_AUTOMATIC, DST_HELD_ON, DST_HELD_OFF = "automatic", "on", "off"
# Time zones whose daylight saving dates the console knows by itself.
CONSOLE_DST_REGIONS = ("America/", "US/", "Canada/", "Europe/")

CLOCK_TOLERANCE = 30  # seconds of drift before the clock is set again
MIDNIGHT_GUARD = 3  # minutes; the console rolls daily totals over at midnight
ELEVATION_TOLERANCE = 100  # feet; smaller differences are not worth recalibrating


def decode(e: bytes) -> dict:
    """The settings held in the first 128 bytes of EEPROM."""
    zone = e[TIME_ZONE]
    out = {
        "latitude": struct.unpack_from("<h", e, LATITUDE)[0] / 10,
        "longitude": struct.unpack_from("<h", e, LONGITUDE)[0] / 10,
        "elevation_ft": struct.unpack_from("<h", e, ELEVATION)[0],
        "rain_season_start_month": e[RAIN_SEASON_START],
        "archive_interval": e[ARCHIVE_PERIOD],
        "dst_manual": bool(e[DST_MANUAL]),
        "dst_on": bool(e[DST_ON]),
        "utc_offset_min": None,
        "wind_dir_cal": struct.unpack_from("<h", e, DIR_CAL)[0],
    }
    if e[GMT_OR_ZONE]:
        hhmm = struct.unpack_from("<h", e, GMT_OFFSET)[0]
        hours, minutes = divmod(abs(hhmm), 100)
        out["utc_offset_min"] = (hours * 60 + minutes) * (-1 if hhmm < 0 else 1)
    elif zone < len(ZONE_OFFSETS):
        out["utc_offset_min"] = ZONE_OFFSETS[zone]
    for name, (address, shift, bits, choices) in CHOICES.items():
        value = (e[address] >> shift) & ((1 << bits) - 1)
        out[name] = choices[value] if value < len(choices) else None
    for name, (address, scale, _) in CALIBRATIONS.items():
        raw = struct.unpack_from("<b", e, address)[0]
        out[name] = raw / scale if scale != 1 else raw
    return out


def _signed(value: float, low: int, high: int, name: str) -> int:
    raw = round(value)
    if not low <= raw <= high:
        raise ValueError(f"{name} is out of range: {value}")
    return raw


def encode(changes: dict, eeprom: bytes) -> list[tuple[int, bytes]]:
    """The EEPROM writes that make ``changes``; bytes that already match are skipped."""
    image = bytearray(eeprom[:EEPROM_LENGTH])
    spans: list[tuple[int, int]] = []

    def put(address: int, data: bytes) -> None:
        image[address : address + len(data)] = data
        spans.append((address, len(data)))

    for name, value in changes.items():
        if name in ("latitude", "longitude"):
            limit = 900 if name == "latitude" else 1800
            raw = _signed(value * 10, -limit, limit, name)
            put(LATITUDE if name == "latitude" else LONGITUDE, struct.pack("<h", raw))
            # The setup bits hold the hemisphere as well as the sign.
            bit = 0x40 if name == "latitude" else 0x80
            put(SETUP_BITS, bytes([(image[SETUP_BITS] & ~bit) | (bit if raw >= 0 else 0)]))
        elif name in CHOICES:
            address, shift, bits, choices = CHOICES[name]
            mask = ((1 << bits) - 1) << shift
            byte = (image[address] & ~mask & 0xFF) | (choices.index(value) << shift)
            put(address, bytes([byte, byte ^ 0xFF]) if address == UNIT_BITS else bytes([byte]))
        elif name in CALIBRATIONS:
            address, scale, complemented = CALIBRATIONS[name]
            byte = _signed(value * scale, -128, 127, name) & 0xFF
            put(address, bytes([byte, byte ^ 0xFF]) if complemented else bytes([byte]))
        elif name == "wind_dir_cal":
            put(DIR_CAL, struct.pack("<h", _signed(value, -359, 359, name)))
        elif name == "rain_season_start_month":
            put(RAIN_SEASON_START, bytes([_signed(value - 1, 0, 11, name) + 1]))
        elif name == "utc_offset_min":
            minutes = _signed(value, -720, 840, name)
            hours, rest = divmod(abs(minutes), 60)
            put(GMT_OFFSET, struct.pack("<h", (hours * 100 + rest) * (-1 if minutes < 0 else 1)))
            put(GMT_OR_ZONE, b"\x01")
        elif name in ("dst_manual", "dst_on"):
            put(DST_MANUAL if name == "dst_manual" else DST_ON, bytes([bool(value)]))
        else:
            raise ValueError(f"Unknown setting {name}")

    writes: dict[int, bytes] = {}
    for address, length in spans:
        data = bytes(image[address : address + length])
        if data != eeprom[address : address + length]:
            writes[address] = data
    return sorted(writes.items())


# Settings the console only picks up after NEWSETUP.
NEEDS_NEWSETUP = {LATITUDE, LONGITUDE, SETUP_BITS, UNIT_BITS, DST_MANUAL, DST_ON, GMT_OFFSET, GMT_OR_ZONE}


def time_zone_facts(now: datetime) -> tuple[int, bool, bool]:
    """For the zone of ``now``: standard offset in minutes, whether daylight saving is in
    force, and whether the console can switch it by itself."""
    january = now.replace(month=1, day=1).utcoffset()
    july = now.replace(month=7, day=1).utcoffset()
    standard = min(january, july)
    name = getattr(now.tzinfo, "key", "")
    console_knows = january != july and name.startswith(CONSOLE_DST_REGIONS)
    return standard // timedelta(minutes=1), now.utcoffset() > standard, console_knows


def dst_settings(mode: str, now: datetime) -> dict:
    """The console's two daylight saving bits for the chosen mode."""
    if mode == DST_AUTOMATIC:
        _, in_force, console_knows = time_zone_facts(now)
        return {"dst_manual": False} if console_knows else {"dst_manual": True, "dst_on": in_force}
    return {"dst_manual": True, "dst_on": mode == DST_HELD_ON}


def plan_upkeep(
    console: dict,
    now: datetime,
    *,
    clock_drift: float | None,
    auto_time: bool,
    dst_mode: str,
    auto_location: bool,
    home: tuple[float, float, float] | None,
) -> dict:
    """What to change so the console matches Home Assistant.

    ``console`` is the latest reading, ``now`` the time in Home Assistant's zone,
    ``clock_drift`` how many seconds fast the console's clock was when last read and
    ``home`` the (latitude, longitude, elevation in metres). The result holds
    setting names for ``encode``, plus ``clock`` and ``elevation_ft``.
    """
    out: dict = {}
    if "utc_offset_min" not in console:  # settings not read yet
        return out
    offset = time_zone_facts(now)[0]
    if auto_time and console["utc_offset_min"] != offset:
        out["utc_offset_min"] = offset
    dst_changes = {k: v for k, v in dst_settings(dst_mode, now).items() if console[k] != v}
    out |= dst_changes

    into_day = now.hour * 60 + now.minute
    if auto_time and clock_drift is not None and MIDNIGHT_GUARD <= into_day < 24 * 60 - MIDNIGHT_GUARD:
        # A daylight saving change may move the console's clock, so set it again.
        if abs(clock_drift) > CLOCK_TOLERANCE or dst_changes:
            out["clock"] = True

    # (0, 0) means Home Assistant has no location set.
    if auto_location and home and (home[0] or home[1]):
        latitude, longitude, metres = home
        for name, value in (("latitude", latitude), ("longitude", longitude)):
            if round(console[name] * 10) != round(value * 10):
                out[name] = round(value * 10) / 10
        feet = round(metres / 0.3048)
        # Elevation changes the barometer, so leave a hand-calibrated one alone.
        if metres and not console.get("bar_offset") and abs(console["elevation_ft"] - feet) > ELEVATION_TOLERANCE:
            out["elevation_ft"] = feet
    return out
