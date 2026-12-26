"""Davis Vantage Pro2 serial protocol over TCP (WeatherLink IP, port 22222).

Reading uses only wake-up, NVER, LPS, HILOWS, RXCHECK, EEBRD, GETTIME and DMPAFT,
none of which changes anything. ``async_configure`` changes settings, with only
EEBWR, NEWSETUP, SETTIME, BAR= and LAMPS; none of them erases recorded data.
Packet layouts are from Davis's "Serial Communication Reference Manual" 2.6.1.
This module has no Home Assistant dependency so it can be tested on its own.

Keys ending in ``_clicks`` are rain-collector tip counts and keys ending in
``_time`` are hhmm integers; the coordinator converts both.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from datetime import date, datetime, timedelta
import logging
import struct
import time
from typing import Any

if __package__:
    from . import settings
else:  # loaded on its own by the tests and tools
    import importlib.util
    import pathlib

    _spec = importlib.util.spec_from_file_location("vp2_settings", pathlib.Path(__file__).with_name("settings.py"))
    settings = importlib.util.module_from_spec(_spec)
    _spec.loader.exec_module(settings)

_LOGGER = logging.getLogger(__name__)

ACK = 0x06
ESC = b"\x1b"
PACKET_LEN = 99
HILOWS_LEN = 438  # 436 bytes of data and a CRC
ARCHIVE_PAGE_LEN = 267
ARCHIVE_RECORD_LEN = 52
MAX_ARCHIVE_PAGES = 3  # more means the console ignored our start time
EXTRA_TIMEOUT = 5.0  # for each command after the current readings
DRAIN_QUIET = 0.3  # silence that ends a failed reply before retrying
WAKE_ATTEMPTS = 3
WAKE_TIMEOUT = 1.5
LOOP_TIMEOUT = 6.0  # LOOP1 + LOOP2 arrive ~2 s apart

BAR_TRENDS = {
    -60: "Falling rapidly",
    -20: "Falling slowly",
    0: "Steady",
    20: "Rising slowly",
    60: "Rising rapidly",
}

# Forecast icon is a bit mask.
_RAIN, _CLOUD, _PARTLY, _SUN, _SNOW = 1, 2, 4, 8, 16
FORECASTS = {
    _SUN: "Mostly clear",
    _CLOUD | _PARTLY: "Partly cloudy",
    _CLOUD: "Mostly cloudy",
    _CLOUD | _RAIN: "Mostly cloudy, rain within 12 hours",
    _CLOUD | _SNOW: "Mostly cloudy, snow within 12 hours",
    _CLOUD | _RAIN | _SNOW: "Mostly cloudy, rain or snow within 12 hours",
    _CLOUD | _PARTLY | _RAIN: "Partly cloudy, rain within 12 hours",
    _CLOUD | _PARTLY | _SNOW: "Partly cloudy, snow within 12 hours",
    _CLOUD | _PARTLY | _RAIN | _SNOW: "Partly cloudy, rain or snow within 12 hours",
}


class VantageError(Exception):
    """Base error."""


class VantageConnectionError(VantageError):
    """Could not connect to, or lost the connection to, the logger."""


class VantageProtocolError(VantageError):
    """The console sent something unexpected or corrupt."""


def crc16(data: bytes) -> int:
    """CRC-16/CCITT (XMODEM); a packet including its CRC bytes yields 0."""
    crc = 0
    for b in data:
        crc ^= b << 8
        for _ in range(8):
            crc = ((crc << 1) ^ 0x1021) & 0xFFFF if crc & 0x8000 else (crc << 1) & 0xFFFF
    return crc


def _u16(p: bytes, o: int) -> int:
    return struct.unpack_from("<H", p, o)[0]


def _i16(p: bytes, o: int) -> int:
    return struct.unpack_from("<h", p, o)[0]


def _temp10(p: bytes, o: int) -> float | None:
    v = _i16(p, o)
    return None if v == 0x7FFF else v / 10


def _temp1(p: bytes, o: int) -> int | None:
    v = _i16(p, o)
    return None if v in (255, 0x7FFF) else v


def _byte(p: bytes, o: int) -> int | None:
    return None if p[o] == 255 else p[o]


def _wind10(p: bytes, o: int) -> float | None:
    """LOOP2 wind average, sent in 0.1 mph."""
    v = _u16(p, o)
    return None if v in (0x7FFF, 0xFFFF) else v / 10


def _gust(p: bytes, o: int) -> int | None:
    """LOOP2 10 minute gust. Unlike the averages this is sent in whole mph."""
    v = _u16(p, o)
    return None if v in (0xFF, 0x7FFF, 0xFFFF) else v


def _dir(p: bytes, o: int) -> int | None:
    v = _u16(p, o)
    return None if v == 0 or v > 360 else v


def _rain_rate(p: bytes, o: int) -> int | None:
    v = _u16(p, o)
    return None if v == 0xFFFF else v


def _extras(p: bytes) -> dict[str, Any]:
    """Optional extra sensors; each is None when the channel has no data (0xFF)."""

    def temp(o: int) -> int | None:
        return None if p[o] == 255 else p[o] - 90

    out: dict[str, Any] = {}
    for i in range(7):
        out[f"extra_temp_{i + 1}"] = temp(18 + i)
    for i in range(4):
        out[f"soil_temp_{i + 1}"] = temp(25 + i)
        out[f"leaf_temp_{i + 1}"] = temp(29 + i)
        out[f"soil_moisture_{i + 1}"] = _byte(p, 62 + i)  # centibars
        out[f"leaf_wetness_{i + 1}"] = _byte(p, 66 + i)  # 0 (dry) to 15
    for i in range(7):
        out[f"extra_humidity_{i + 1}"] = _byte(p, 34 + i)
    return out


def _storm_date(value: int) -> date | None:
    """Bits 15-12 month, 11-7 day, 6-0 years since 2000; 0xFFFF means no storm."""
    if value in (0, 0xFFFF):
        return None
    try:
        return date(2000 + (value & 0x7F), value >> 12, (value >> 7) & 0x1F)
    except ValueError:
        return None


_INSIDE_ALARMS = (
    "Falling barometer trend", "Rising barometer trend", "Low inside temperature",
    "High inside temperature", "Low inside humidity", "High inside humidity", "Time",
)
_RAIN_ALARMS = ("High rain rate", "15 minute rain (flash flood)", "24 hour rain", "Storm rain", "Daily ET")
_OUTSIDE_ALARMS = (
    "Low outside temperature", "High outside temperature", "Wind speed", "10 minute average wind speed",
    "Low dew point", "High dew point", "High heat index", "Low wind chill",
    "High THSW", "High solar radiation", "High UV", "UV dose",
)
_SOIL_LEAF_ALARMS = (
    "Low leaf wetness", "High leaf wetness", "Low soil moisture", "High soil moisture",
    "Low leaf temperature", "High leaf temperature", "Low soil temperature", "High soil temperature",
)


def _alarms(p: bytes) -> list[str]:
    """Names of the alarms that are active in a LOOP packet (bytes 70-85)."""

    def bits(value: int, names, suffix: str = "") -> list[str]:
        return [f"{name}{suffix}" for bit, name in enumerate(names) if value & (1 << bit)]

    active = bits(p[70], _INSIDE_ALARMS) + bits(p[71], _RAIN_ALARMS)
    active += bits(p[72] | (p[73] << 8), _OUTSIDE_ALARMS)
    active += bits(p[74] >> 2, ("Low outside humidity", "High outside humidity"))
    for i in range(7):
        active += bits(
            p[75 + i], ("Low temperature", "High temperature", "Low humidity", "High humidity"),
            f", extra station {i + 1}",
        )
    for i in range(4):
        active += bits(p[82 + i], _SOIL_LEAF_ALARMS, f" {i + 1}")
    return active


def parse_loop1(p: bytes) -> dict[str, Any]:
    """Decode a LOOP (type 0) packet. Rain values are in rain-collector clicks."""
    barometer = _u16(p, 7)
    solar = _u16(p, 44)
    return _extras(p) | {
        "bar_trend": struct.unpack_from("<b", p, 3)[0],
        "next_record": _u16(p, 5),
        "storm_start": _storm_date(_u16(p, 48)),
        "month_et_in": _u16(p, 58) / 100,
        "year_et_in": _u16(p, 60) / 100,
        "alarms": _alarms(p),
        "barometer": barometer / 1000 if barometer else None,
        "inside_temp": _temp10(p, 9),
        "inside_humidity": _byte(p, 11),
        "outside_temp": _temp10(p, 12),
        "wind_speed": _byte(p, 14),
        "wind_dir": _dir(p, 16),
        "outside_humidity": _byte(p, 33),
        "rain_rate_clicks": _rain_rate(p, 41),
        "uv_index": None if p[43] == 255 else p[43] / 10,
        "solar_radiation": None if solar == 0x7FFF else solar,
        "storm_rain_in": _u16(p, 46) / 100,  # always 0.01 in per the Davis spec
        "rain_day_clicks": _u16(p, 50),
        "rain_month_clicks": _u16(p, 52),
        "rain_year_clicks": _u16(p, 54),
        "tx_battery_status": p[86],
        "console_battery_v": round(_u16(p, 87) * 300 / 512 / 100, 2),
        "forecast_icon": p[89],
        "forecast_rule": p[90],
        "sunrise": _u16(p, 91),  # hhmm
        "sunset": _u16(p, 93),  # hhmm
    }


def parse_loop2(p: bytes) -> dict[str, Any]:
    """Decode a LOOP2 (type 1) packet."""
    return {
        "wind_avg_10min": _wind10(p, 18),
        "wind_avg_2min": _wind10(p, 20),
        "wind_gust_10min": _gust(p, 22),
        "wind_gust_dir": _dir(p, 24),
        "dew_point": _temp1(p, 30),
        "heat_index": _temp1(p, 35),
        "wind_chill": _temp1(p, 37),
        "thsw": _temp1(p, 39),
        "rain_15min_clicks": _u16(p, 52),
        "rain_1h_clicks": _u16(p, 54),
        "day_et_in": _u16(p, 56) / 1000,
        "rain_24h_clicks": _u16(p, 58),
        "bar_reduction_method": {0: "User offset", 1: "Altimeter setting", 2: "NOAA"}.get(p[60]),
        "bar_offset": _i16(p, 61) / 1000,
        "bar_calibration": _i16(p, 63) / 1000,
        "bar_sensor_raw": _u16(p, 65) / 1000 or None,
        "abs_pressure": _u16(p, 67) / 1000 or None,
        "altimeter": _u16(p, 69) / 1000 or None,
    }


def _temp10_hl(p: bytes, o: int) -> float | None:
    v = _i16(p, o)
    return None if v in (0x7FFF, -0x8000) else v / 10


def _whole_hl(p: bytes, o: int) -> int | None:
    v = _i16(p, o)
    return None if v in (255, 0x7FFF, -0x8000) else v


def _baro_hl(p: bytes, o: int) -> float | None:
    v = _u16(p, o)
    return None if v in (0, 0xFFFF) else v / 1000


def _u16_hl(p: bytes, o: int) -> int | None:
    v = _u16(p, o)
    return None if v in (0x7FFF, 0xFFFF) else v


def _hhmm(p: bytes, o: int) -> int | None:
    v = _u16(p, o)
    return None if v > 2359 else v


def _uv10(p: bytes, o: int) -> float | None:
    return None if p[o] == 255 else p[o] / 10


def _offset90(p: bytes, o: int) -> int | None:
    return None if p[o] == 255 else p[o] - 90


def parse_hilows(p: bytes) -> dict[str, Any]:
    """Decode the HILOWS block: highs and lows for the day, month and year."""
    if len(p) != HILOWS_LEN or crc16(p) != 0:
        raise VantageProtocolError("HILOWS data failed CRC")
    out: dict[str, Any] = {}

    def put(metric: str, read, suffix: str = "", **offsets: int) -> None:
        for name, offset in offsets.items():
            is_time = name.endswith("_time")
            key = f"{metric}_{name}" if is_time else f"{metric}_{name}{suffix}"
            out[key] = _hhmm(p, offset) if is_time else read(p, offset)

    put("barometer", _baro_hl, lo_day=0, hi_day=2, lo_month=4, hi_month=6, lo_year=8, hi_year=10,
        lo_day_time=12, hi_day_time=14)
    put("wind_speed", _byte, hi_day=16, hi_day_time=17, hi_month=19, hi_year=20)
    put("inside_temp", _temp10_hl, hi_day=21, lo_day=23, hi_day_time=25, lo_day_time=27,
        lo_month=29, hi_month=31, lo_year=33, hi_year=35)
    put("inside_humidity", _byte, hi_day=37, lo_day=38, hi_day_time=39, lo_day_time=41,
        hi_month=43, lo_month=44, hi_year=45, lo_year=46)
    put("outside_temp", _temp10_hl, lo_day=47, hi_day=49, lo_day_time=51, hi_day_time=53,
        hi_month=55, lo_month=57, hi_year=59, lo_year=61)
    put("dew_point", _whole_hl, lo_day=63, hi_day=65, lo_day_time=67, hi_day_time=69,
        hi_month=71, lo_month=73, hi_year=75, lo_year=77)
    put("wind_chill", _whole_hl, lo_day=79, lo_day_time=81, lo_month=83, lo_year=85)
    put("heat_index", _whole_hl, hi_day=87, hi_day_time=89, hi_month=91, hi_year=93)
    put("thsw", _whole_hl, hi_day=95, hi_day_time=97, hi_month=99, hi_year=101)
    put("solar_radiation", _u16_hl, hi_day=103, hi_day_time=105, hi_month=107, hi_year=109)
    put("uv_index", _uv10, hi_day=111, hi_day_time=112, hi_month=114, hi_year=115)
    put("rain_rate", _u16_hl, suffix="_clicks", hi_day=116, hi_day_time=118, hi_hour=120,
        hi_month=122, hi_year=124)

    # 15 add-on temperature channels: extra 1-7, soil 1-4, leaf 1-4.
    channels = [f"extra_temp_{i}" for i in range(1, 8)]
    channels += [f"soil_temp_{i}" for i in range(1, 5)] + [f"leaf_temp_{i}" for i in range(1, 5)]
    for i, metric in enumerate(channels):
        put(metric, _offset90, lo_day=126 + i, hi_day=141 + i, lo_day_time=156 + 2 * i,
            hi_day_time=186 + 2 * i, hi_month=216 + i, lo_month=231 + i, hi_year=246 + i, lo_year=261 + i)
    # Humidity channel 0 is outside, 1-7 are the extra stations.
    for i in range(8):
        metric = "outside_humidity" if i == 0 else f"extra_humidity_{i}"
        put(metric, _byte, lo_day=276 + i, hi_day=284 + i, lo_day_time=292 + 2 * i, hi_day_time=308 + 2 * i,
            hi_month=324 + i, lo_month=332 + i, hi_year=340 + i, lo_year=348 + i)
    for i in range(4):
        put(f"soil_moisture_{i + 1}", _byte, hi_day=356 + i, hi_day_time=360 + 2 * i, lo_day=368 + i,
            lo_day_time=372 + 2 * i, lo_month=380 + i, hi_month=384 + i, lo_year=388 + i, hi_year=392 + i)
        put(f"leaf_wetness_{i + 1}", _byte, hi_day=396 + i, hi_day_time=400 + 2 * i, lo_day=408 + i,
            lo_day_time=412 + 2 * i, lo_month=420 + i, hi_month=424 + i, lo_year=428 + i, hi_year=432 + i)
    return out


def parse_rxcheck(line: bytes) -> dict[str, int]:
    """Console reception statistics since midnight."""
    try:
        values = [int(v) for v in line.split()]
    except ValueError as err:
        raise VantageProtocolError("Unreadable RXCHECK reply") from err
    if len(values) != 5:
        raise VantageProtocolError("Unreadable RXCHECK reply")
    keys = ("rx_packets", "rx_missed", "rx_resyncs", "rx_longest_run", "rx_crc_errors")
    # The console prints these 16 bit counters as signed, and a full day is about
    # 33,700 packets, so they turn negative late in the evening.
    return {key: value + 0x10000 if value < 0 else value for key, value in zip(keys, values)}


def parse_archive_record(r: bytes) -> dict[str, Any] | None:
    """Decode one 52 byte Rev B archive record; None for an empty slot."""
    stamp, hhmm = _u16(r, 0), _u16(r, 2)
    if stamp in (0, 0xFFFF) or hhmm > 2359:
        return None
    try:
        when = datetime(2000 + stamp // 512, stamp // 32 % 16, stamp % 32, hhmm // 100, hhmm % 100)
    except ValueError:
        return None

    def direction(code: int) -> float | None:
        return code * 22.5 if code < 16 else None

    solar, high_solar = _u16(r, 16), _u16(r, 30)
    return {
        "archive_time_stamp": when,
        "archive_outside_temp": _temp10_hl(r, 4),
        "archive_outside_temp_hi": _temp10_hl(r, 6),
        "archive_outside_temp_lo": _temp10_hl(r, 8),
        "archive_rain_clicks": _u16(r, 10),
        "archive_rain_rate_hi_clicks": _u16(r, 12),
        "archive_barometer": _baro_hl(r, 14),
        "archive_solar_radiation": None if solar == 0x7FFF else solar,
        "archive_wind_samples": _u16(r, 18),
        "archive_inside_temp": _temp10_hl(r, 20),
        "archive_inside_humidity": _byte(r, 22),
        "archive_outside_humidity": _byte(r, 23),
        "archive_wind_avg": _byte(r, 24),
        "archive_wind_hi": r[25],
        "archive_wind_hi_dir": direction(r[26]),
        "archive_wind_prevailing_dir": direction(r[27]),
        "archive_uv_index": _uv10(r, 28),
        "archive_et_in": r[29] / 1000,
        "archive_solar_radiation_hi": None if high_solar == 0x7FFF else high_solar,
        "archive_uv_index_hi": _uv10(r, 32),
    }


async def _read_block(reader: asyncio.StreamReader, length: int) -> bytes:
    """ACK followed by ``length`` bytes that end with their CRC."""
    if (await reader.readexactly(1))[0] != ACK:
        raise VantageProtocolError("Console did not acknowledge the command")
    block = await reader.readexactly(length)
    if crc16(block) != 0:
        raise VantageProtocolError("Data failed CRC")
    return block


async def _command(writer: asyncio.StreamWriter, data: bytes) -> None:
    writer.write(data)
    await writer.drain()


async def _hilows(reader, writer) -> dict[str, Any]:
    await _command(writer, b"HILOWS\n")
    if (await reader.readexactly(1))[0] != ACK:
        raise VantageProtocolError("Console did not acknowledge HILOWS")
    return parse_hilows(await reader.readexactly(HILOWS_LEN))


async def _rxcheck(reader, writer) -> dict[str, int]:
    await _command(writer, b"RXCHECK\n")
    await reader.readuntil(b"OK\n\r")
    return parse_rxcheck(await reader.readuntil(b"\n\r"))


async def _eeprom(reader, writer, start: int = 0, length: int = settings.EEPROM_LENGTH) -> bytes:
    await _command(writer, f"EEBRD {start:02X} {length:02X}\n".encode())
    return (await _read_block(reader, length + 2))[:-2]


async def _settings(reader, writer) -> dict[str, Any]:
    """Station location and configuration from EEPROM."""
    return settings.decode(await _eeprom(reader, writer))


async def _gettime(reader, writer) -> dict[str, Any]:
    await _command(writer, b"GETTIME\n")
    t = await _read_block(reader, 8)
    try:
        return {"console_clock": datetime(1900 + t[5], t[4], t[3], t[2], t[1], t[0])}
    except ValueError as err:
        raise VantageProtocolError("Console sent an impossible time") from err


async def _latest_archive(reader, writer, console_now: datetime, interval: int) -> dict[str, Any]:
    """The newest archive record, using DMPAFT from a little before the console's time."""
    since = console_now - timedelta(minutes=3 * interval)
    since = since.replace(second=0, microsecond=0)
    since -= timedelta(minutes=(since.hour * 60 + since.minute) % interval)
    await _command(writer, b"DMPAFT\n")
    if (await reader.readexactly(1))[0] != ACK:
        raise VantageProtocolError("Console did not acknowledge DMPAFT")
    stamp = struct.pack(
        "<HH",
        since.day + since.month * 32 + (since.year - 2000) * 512,
        since.hour * 100 + since.minute,
    )
    await _command(writer, stamp + crc16(stamp).to_bytes(2, "big"))
    header = await _read_block(reader, 6)
    pages, first = _u16(header, 0), _u16(header, 2)
    if not 0 < pages <= MAX_ARCHIVE_PAGES:
        await _command(writer, ESC)
        return {}
    newest: dict[str, Any] = {}
    await _command(writer, bytes([ACK]))
    for page in range(pages):
        data = await reader.readexactly(ARCHIVE_PAGE_LEN)
        if crc16(data) != 0:
            await _command(writer, ESC)
            raise VantageProtocolError("Archive page failed CRC")
        for i in range(first if page == 0 else 0, 5):
            start = 1 + i * ARCHIVE_RECORD_LEN
            record = parse_archive_record(data[start : start + ARCHIVE_RECORD_LEN])
            # The last page can end with old records; keep the newest by time.
            if record and record["archive_time_stamp"] >= newest.get("archive_time_stamp", datetime.min):
                newest = record
        if page + 1 < pages:
            await _command(writer, bytes([ACK]))
    await _command(writer, ESC)
    return newest


def parse_packet(p: bytes) -> dict[str, Any]:
    """Validate and decode one 99-byte LOOP/LOOP2 packet."""
    if len(p) != PACKET_LEN or p[:3] != b"LOO":
        raise VantageProtocolError("Not a LOOP packet")
    if crc16(p) != 0:
        raise VantageProtocolError("LOOP packet failed CRC")
    if p[4] == 0:
        return parse_loop1(p)
    if p[4] == 1:
        return parse_loop2(p)
    raise VantageProtocolError(f"Unknown LOOP packet type {p[4]}")


def describe(data: dict[str, Any]) -> dict[str, Any]:
    """Add human-readable text fields."""
    out = dict(data)
    if "bar_trend" in data:
        out["bar_trend_text"] = BAR_TRENDS.get(data["bar_trend"])
    if "forecast_icon" in data:
        out["forecast_text"] = FORECASTS.get(data["forecast_icon"])
    return out


async def _wake(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    for _ in range(WAKE_ATTEMPTS):
        writer.write(b"\n")
        await writer.drain()
        try:
            if await asyncio.wait_for(reader.readexactly(2), WAKE_TIMEOUT) == b"\n\r":
                return
        except asyncio.TimeoutError:
            continue
    raise VantageProtocolError("Console did not wake up")


async def _resync(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    """Throw away anything still arriving and wake the console again."""
    try:
        while await asyncio.wait_for(reader.read(512), DRAIN_QUIET):
            pass
    except asyncio.TimeoutError:
        pass
    await _wake(reader, writer)


async def _extras_fetch(
    reader, writer, data: dict[str, Any], *, with_settings: bool, interval: int | None,
    last_next_record: int | None,
) -> None:
    """Read everything beyond the current conditions into ``data``.

    Each step is optional: an older console or bridge may not support it. The
    console sometimes drops a command, so a failed step is retried once; a
    second failure ends the session, since later steps would likely fail too.
    """
    errors = (
        VantageError, OSError, asyncio.IncompleteReadError, asyncio.LimitOverrunError, TimeoutError,
    )

    async def step(name: str, read, *args) -> bool:
        for attempt in (1, 2):
            try:
                async with asyncio.timeout(EXTRA_TIMEOUT):
                    if attempt > 1:
                        await _resync(reader, writer)
                    data.update(await read(reader, writer, *args))
                return True
            except errors as err:
                _LOGGER.debug("%s failed (attempt %s): %r", name, attempt, err)
        data["failed_command"] = name
        return False

    if not await step("HILOWS", _hilows):
        return
    if with_settings and not await step("EEBRD", _settings):
        return
    if not await step("GETTIME", _gettime):
        return
    interval = data.get("archive_interval") or interval
    if interval and data.get("next_record") != last_next_record:
        if not await step("DMPAFT", _latest_archive, data["console_clock"], interval):
            return
    # Last on purpose: the console drops a command that directly follows RXCHECK.
    await step("RXCHECK", _rxcheck)


async def async_fetch(
    host: str,
    port: int = 22222,
    *,
    timeout: float = 10.0,
    with_version: bool = False,
    with_extras: bool = False,
    with_settings: bool = False,
    archive_interval: int | None = None,
    last_next_record: int | None = None,
) -> dict[str, Any]:
    """Read the console; returns the merged, decoded values.

    Always reads one LOOP + LOOP2 pair. ``with_extras`` adds highs and lows,
    reception statistics, the console clock and, when a new record has been
    written since ``last_next_record``, the latest archive record.
    """
    try:
        reader, writer = await asyncio.wait_for(asyncio.open_connection(host, port), timeout)
    except (OSError, asyncio.TimeoutError) as err:
        raise VantageConnectionError(f"Cannot connect to {host}:{port}: {err}") from err

    try:
        async with asyncio.timeout(timeout + LOOP_TIMEOUT):
            await _wake(reader, writer)
            data: dict[str, Any] = {}

            if with_version:
                writer.write(b"NVER\n")
                await writer.drain()
                reply = await reader.readuntil(b"\n\r")  # echo of leading \n\r OK
                while b"OK" not in reply:
                    reply = await reader.readuntil(b"\n\r")
                version = (await reader.readuntil(b"\n\r")).strip()
                data["firmware"] = version.decode("ascii", "replace")

            # Bit mask 3 = LOOP1 + LOOP2, two packets total.
            writer.write(b"LPS 3 2\n")
            await writer.drain()
            if (await reader.readexactly(1))[0] != ACK:
                raise VantageProtocolError("Console did not acknowledge LPS")
            for _ in range(2):
                data.update(parse_packet(await reader.readexactly(PACKET_LEN)))
        if with_extras:
            await _extras_fetch(
                reader, writer, data, with_settings=with_settings,
                interval=archive_interval, last_next_record=last_next_record,
            )
        return describe(data)
    except (asyncio.TimeoutError, TimeoutError) as err:
        raise VantageConnectionError("Timed out talking to the console") from err
    except (OSError, asyncio.IncompleteReadError) as err:
        raise VantageConnectionError(f"Connection lost: {err}") from err
    finally:
        writer.close()
        try:
            await writer.wait_closed()
        except OSError:
            pass


async def _expect_ack(reader, writer, data: bytes, what: str) -> None:
    await _command(writer, data)
    if (await reader.readexactly(1))[0] != ACK:
        raise VantageProtocolError(f"Console did not accept {what}")


def _with_crc(data: bytes) -> bytes:
    return data + crc16(data).to_bytes(2, "big")


async def _set_clock(reader, writer, clock: Callable[[], datetime]) -> None:
    await _expect_ack(reader, writer, b"SETTIME\n", "SETTIME")
    await asyncio.sleep(1 - time.time() % 1)  # the console takes whole seconds
    t = clock()
    await _expect_ack(
        reader, writer, _with_crc(bytes([t.second, t.minute, t.hour, t.day, t.month, t.year - 1900])), "the time"
    )


async def _bar(reader, writer, pressure_milli: int, elevation_ft: int) -> None:
    await _command(writer, f"BAR={pressure_milli} {elevation_ft}\n".encode())
    await reader.readuntil(b"OK\n\r")


async def _loop_data(reader, writer) -> dict[str, Any]:
    await _command(writer, b"LPS 3 2\n")
    if (await reader.readexactly(1))[0] != ACK:
        raise VantageProtocolError("Console did not acknowledge LPS")
    data: dict[str, Any] = {}
    for _ in range(2):
        data.update(parse_packet(await reader.readexactly(PACKET_LEN)))
    return data


async def _set_elevation(reader, writer, feet: int) -> None:
    """Change the elevation, keeping a barometer offset the user has set."""
    if not -2000 <= feet <= 15000:
        raise VantageError(f"Elevation is out of range: {feet}")
    offset = (await _loop_data(reader, writer))["bar_offset"]
    await _bar(reader, writer, 0, feet)  # 0 also clears the offset
    if offset:
        await asyncio.sleep(3)  # for the reading to reflect the new elevation
        barometer = (await _loop_data(reader, writer))["barometer"]
        await _bar(reader, writer, round((barometer + offset) * 1000), feet)


async def async_configure(
    host: str,
    port: int = 22222,
    *,
    changes: dict[str, Any] | None = None,
    elevation_ft: int | None = None,
    clock: Callable[[], datetime] | None = None,
    lamps: bool | None = None,
    timeout: float = 20.0,
) -> None:
    """Change console settings, then read them back to make sure they took.

    ``changes`` maps setting names (see settings.py) to values; ``clock`` returns
    the local time to set and is called at the moment of sending.
    """
    try:
        reader, writer = await asyncio.wait_for(asyncio.open_connection(host, port), timeout)
    except (OSError, asyncio.TimeoutError) as err:
        raise VantageConnectionError(f"Cannot connect to {host}:{port}: {err}") from err

    try:
        async with asyncio.timeout(timeout):
            await _wake(reader, writer)
            if changes:
                before = await _eeprom(reader, writer)
                writes = settings.encode(changes, before)
                for address, data in writes:
                    await _expect_ack(reader, writer, f"EEBWR {address:02X} {len(data):02X}\n".encode(), "EEBWR")
                    await _expect_ack(reader, writer, _with_crc(data), "the setting")
                if any(address in settings.NEEDS_NEWSETUP for address, _ in writes):
                    await _expect_ack(reader, writer, b"NEWSETUP\n", "NEWSETUP")
                    await _resync(reader, writer)  # the console is busy for a moment
                if writes and settings.encode(changes, await _eeprom(reader, writer)):
                    raise VantageProtocolError("The console did not keep the new setting")
            if elevation_ft is not None:
                await _set_elevation(reader, writer, elevation_ft)
            if clock is not None:
                await _set_clock(reader, writer, clock)
            if lamps is not None:
                await _command(writer, f"LAMPS {int(lamps)}\n".encode())
                await reader.readuntil(b"OK\n\r")
    except (asyncio.TimeoutError, TimeoutError) as err:
        raise VantageConnectionError("Timed out talking to the console") from err
    except (OSError, asyncio.IncompleteReadError) as err:
        raise VantageConnectionError(f"Connection lost: {err}") from err
    except ValueError as err:
        raise VantageError(str(err)) from err
    finally:
        writer.close()
        try:
            await writer.wait_closed()
        except OSError:
            pass
