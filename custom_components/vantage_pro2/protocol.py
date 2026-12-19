"""Davis Vantage Pro2 serial protocol over TCP (WeatherLink IP, port 22222).

Read-only: only wake-up, NVER and LPS are ever sent. This module has no
Home Assistant dependency so it can be tested on its own.
"""

from __future__ import annotations

import asyncio
import struct
from typing import Any

ACK = 0x06
PACKET_LEN = 99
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
    v = _u16(p, o)
    return None if v == 0x7FFF else v / 10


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
    for i in range(2):
        out[f"extra_humidity_{i + 1}"] = _byte(p, 34 + i)
    return out


def parse_loop1(p: bytes) -> dict[str, Any]:
    """Decode a LOOP (type 0) packet. Rain values are in rain-collector clicks."""
    barometer = _u16(p, 7)
    solar = _u16(p, 44)
    return _extras(p) | {
        "bar_trend": struct.unpack_from("<b", p, 3)[0],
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
        "wind_gust_10min": _wind10(p, 22),
        "wind_gust_dir": _dir(p, 24),
        "dew_point": _temp1(p, 30),
        "heat_index": _temp1(p, 35),
        "wind_chill": _temp1(p, 37),
        "thsw": _temp1(p, 39),
        "rain_15min_clicks": _u16(p, 52),
        "rain_1h_clicks": _u16(p, 54),
        "day_et_in": _u16(p, 56) / 1000,
        "rain_24h_clicks": _u16(p, 58),
        "abs_pressure": _u16(p, 67) / 1000 or None,
        "altimeter": _u16(p, 69) / 1000 or None,
    }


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


async def async_fetch(
    host: str, port: int = 22222, *, timeout: float = 10.0, with_version: bool = False
) -> dict[str, Any]:
    """Fetch one LOOP + LOOP2 pair; returns the merged, decoded values."""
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
