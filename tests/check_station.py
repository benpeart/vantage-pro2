"""Check what a real station is reporting. Read-only.

    python tests/check_station.py <logger-host>
    python tests/check_station.py <logger-host> --airports KAAA,KBBB
    python tests/check_station.py <logger-host> --airports KAAA --since "2026-01-31 18:00"

The first form looks for impossible or contradictory values. With ``--airports``
(ICAO codes of airports near the station) it also compares the last two days with
their weather reports, which is the only way to notice a sensor that is wrong in a
self-consistent way, such as a wind vane pointing backwards. Use ``--since`` after
fixing something, so records from before the fix are left out. Exit code 1 means
something needs a look.
"""

from __future__ import annotations

import argparse
import asyncio
from datetime import datetime, timedelta
import json
import statistics
import struct
import sys
import time
import urllib.request

from checks import direction_offset, problems, vane_looks_turned
from test_protocol import proto

CLICK_INCHES = {"0.01 in": 0.01, "0.2 mm": 0.2 / 25.4, "0.1 mm": 0.1 / 25.4}
METAR_URL = "https://aviationweather.gov/api/data/metar?ids={}&format=json&hours=48"


def read_console(host: str, port: int, attempts: int = 3) -> dict:
    """One full read, repeated if the console skips a command (it is often busy)."""
    for _ in range(attempts):
        data = asyncio.run(proto.async_fetch(host, port, with_extras=True, with_settings=True))
        if "failed_command" not in data:
            break
        time.sleep(5)
    return data


async def archive_since(host: str, port: int, since: datetime) -> list[dict]:
    """Every archive record the console has written after ``since``."""
    reader, writer = await asyncio.wait_for(asyncio.open_connection(host, port), 10)
    try:
        async with asyncio.timeout(60):
            await proto._wake(reader, writer)
            writer.write(b"DMPAFT\n")
            if (await reader.readexactly(1))[0] != proto.ACK:
                raise proto.VantageProtocolError("Console did not acknowledge DMPAFT")
            stamp = struct.pack(
                "<HH",
                since.day + since.month * 32 + (since.year - 2000) * 512,
                since.hour * 100,
            )
            writer.write(stamp + proto.crc16(stamp).to_bytes(2, "big"))
            header = await proto._read_block(reader, 6)
            pages, first = struct.unpack("<HH", header[:4])
            writer.write(bytes([proto.ACK]))
            records = []
            for page in range(pages):
                data = await reader.readexactly(proto.ARCHIVE_PAGE_LEN)
                if proto.crc16(data) != 0:
                    raise proto.VantageProtocolError("Archive page failed CRC")
                for i in range(first if page == 0 else 0, 5):
                    start = 1 + i * proto.ARCHIVE_RECORD_LEN
                    record = proto.parse_archive_record(data[start : start + proto.ARCHIVE_RECORD_LEN])
                    if record and record["archive_time_stamp"] >= since:
                        records.append(record)
                if page + 1 < pages:
                    writer.write(bytes([proto.ACK]))
            writer.write(proto.ESC)
            await writer.drain()
            return records
    finally:
        writer.close()


def compare(records: list[dict], reports: list[dict]) -> list[str]:
    """Compare archive records with airport reports taken within half an hour."""
    temps, winds = [], []
    for record in records:
        when = record["archive_time_stamp"].astimezone().timestamp()  # console keeps local time
        near = [m for m in reports if abs(m["obsTime"] - when) <= 1800]
        airport_temps = [m["temp"] * 1.8 + 32 for m in near if m.get("temp") is not None]
        if airport_temps and record["archive_outside_temp"] is not None:
            temps.append(record["archive_outside_temp"] - statistics.median(airport_temps))
        station = record["archive_wind_prevailing_dir"]
        if station is None or (record["archive_wind_avg"] or 0) < 3:
            continue
        winds += [
            (station, m["wdir"]) for m in near
            if isinstance(m.get("wdir"), (int, float)) and (m.get("wspd") or 0) >= 5
        ]

    out = []
    if temps:
        bias = statistics.median(temps)
        print(f"temperature: station is {bias:+.1f} F from the airports ({len(temps)} comparisons)")
        if abs(bias) > 10:
            out.append(f"outside temperature differs from the airports by {bias:+.0f} F")
    turned = vane_looks_turned(winds)
    offset, consistency = direction_offset(winds)
    if turned is None:
        print(f"wind direction: not enough steady wind to judge ({len(winds)} comparisons)")
    else:
        print(f"wind direction: station is {offset:+.0f} deg from the airports"
              f" (consistency {consistency:.2f}, {len(winds)} comparisons)")
    if turned:
        out.append(f"wind direction is turned {offset:+.0f} deg; check the anemometer arm and vane")
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("host")
    parser.add_argument("--port", type=int, default=22222)
    parser.add_argument("--airports", help="comma separated ICAO codes near the station")
    parser.add_argument("--since", type=datetime.fromisoformat, help="ignore archive records before this")
    args = parser.parse_args()

    data = read_console(args.host, args.port)
    click_in = CLICK_INCHES.get(data.get("rain_collector_setting"), 0.01)
    found = problems(data, click_in=click_in, now=datetime.now())
    if failed := data.get("failed_command"):
        found.append(f"the console did not answer {failed}")
    for key in ("outside_temp", "outside_humidity", "barometer", "wind_speed", "wind_dir", "rain_day_clicks"):
        print(f"{key}: {data.get(key)}")

    if args.airports:
        with urllib.request.urlopen(METAR_URL.format(args.airports), timeout=30) as response:
            reports = json.load(response)
        since = datetime.now().replace(minute=0, second=0, microsecond=0) - timedelta(hours=47)
        if args.since:
            since = max(since, args.since)
        records = asyncio.run(archive_since(args.host, args.port, since))
        print(f"{len(records)} archive records, {len(reports)} airport reports")
        found += compare(records, reports)

    print()
    for line in found:
        print("PROBLEM:", line)
    if not found:
        print("No problems found.")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
