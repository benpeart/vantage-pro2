"""Protocol tests. Loads protocol.py directly so Home Assistant is not needed.

Run:  python -I tests/test_protocol.py            (recorded packets + fake console)
      python -I tests/test_protocol.py <host>     (also hits a real logger)
"""
import asyncio
import os
import struct
import importlib.util
import pathlib
import sys
import unittest

_path = pathlib.Path(__file__).parent.parent / "custom_components" / "vantage_pro2" / "protocol.py"
_spec = importlib.util.spec_from_file_location("vp2_protocol", _path)
proto = importlib.util.module_from_spec(_spec)
sys.modules["vp2_protocol"] = proto
_spec.loader.exec_module(proto)

# Packets recorded from a real console (firmware 3.80), 2026-12-18.
LOOP1 = bytes.fromhex(
    "4c4f4fec00d6038975bd0226910100014700ffffffffffffffffffffffffffffff42ffffffffffffff"
    "0000ffff7f0000ffff0000fd00b00d000000000000ffffffffffffff000000000000000000000000"
    "0000000000002703062cd8027b060a0dcf1c"
)
LOOP2 = bytes.fromhex(
    "4c4f4fec01ff7f8975bd0226910100ff47000900000008005a00ff7fff7f1d00ff42ff27002700ff"
    "000000ffff7f0000ffff00000000000000000000020000e5ffe96ee96e5575ff03090a00050907"
    "210b0e0eff7fff7fff7fff7fff7fff7f0a0de392"
)


class DecodeLoop(unittest.TestCase):
    def test_crc(self):
        self.assertEqual(proto.crc16(LOOP1), 0)
        self.assertEqual(proto.crc16(LOOP2), 0)

    def test_corrupt_rejected(self):
        bad = bytearray(LOOP1)
        bad[10] ^= 1
        with self.assertRaises(proto.VantageProtocolError):
            proto.parse_packet(bytes(bad))

    def test_loop1(self):
        d = proto.parse_packet(LOOP1)
        self.assertEqual(d["outside_temp"], 40.1)
        self.assertEqual(d["inside_temp"], 70.1)
        self.assertEqual(d["outside_humidity"], 66)
        self.assertEqual(d["inside_humidity"], 38)
        self.assertEqual(d["barometer"], 30.089)
        self.assertEqual(d["bar_trend"], -20)
        self.assertEqual(d["rain_year_clicks"], 3504)
        self.assertIsNone(d["uv_index"])
        self.assertIsNone(d["solar_radiation"])
        self.assertEqual((d["sunrise"], d["sunset"]), (728, 1659))
        self.assertEqual(d["tx_battery_status"], 0)

    def test_extras(self):
        d = proto.parse_packet(LOOP1)
        # This station has no extra sensors; channel 4 leaf wetness reads 0 (unconnected).
        extras = [k for k in d if k.split("_")[0] in ("extra", "soil", "leaf") and d[k] is not None]
        self.assertEqual(extras, ["leaf_wetness_4"])
        self.assertEqual(d["leaf_wetness_4"], 0)
        self.assertIsNone(d["extra_temp_1"])

    def test_extras_values(self):
        pkt = bytearray(LOOP1)
        pkt[18], pkt[25], pkt[34], pkt[62], pkt[66] = 90 + 72, 90 + 55, 48, 20, 7
        pkt[-2:] = proto.crc16(bytes(pkt[:-2])).to_bytes(2, "big")
        d = proto.parse_packet(bytes(pkt))
        self.assertEqual(
            (d["extra_temp_1"], d["soil_temp_1"], d["extra_humidity_1"], d["soil_moisture_1"], d["leaf_wetness_1"]),
            (72, 55, 48, 20, 7),
        )

    def test_loop2(self):
        d = proto.parse_packet(LOOP2)
        self.assertEqual(d["altimeter"], 30.037)
        self.assertEqual(d["abs_pressure"], 28.393)
        self.assertEqual(d["dew_point"], 29)
        self.assertIsNone(d["thsw"])
        self.assertEqual(d["wind_avg_10min"], 0.9)
        self.assertEqual(d["wind_gust_10min"], 8)  # whole mph, not tenths

    def test_loop2_wind_missing(self):
        for raw in (0x7FFF, 0xFFFF):
            pkt = bytearray(LOOP2)
            for offset in (18, 20, 22):
                pkt[offset : offset + 2] = raw.to_bytes(2, "little")
            pkt[-2:] = proto.crc16(bytes(pkt[:-2])).to_bytes(2, "big")
            d = proto.parse_packet(bytes(pkt))
            self.assertIsNone(d["wind_avg_10min"])
            self.assertIsNone(d["wind_avg_2min"])
            self.assertIsNone(d["wind_gust_10min"])

    def test_text(self):
        d = proto.describe(proto.parse_packet(LOOP1))
        self.assertEqual(d["bar_trend_text"], "Falling slowly")
        self.assertEqual(d["forecast_text"], "Partly cloudy")


def with_crc(data: bytes) -> bytes:
    return data + proto.crc16(data).to_bytes(2, "big")


def hilows_block() -> bytes:
    """A made-up HILOWS reply: every value dashed except the ones set here."""
    b = bytearray(b"\xff" * 436)

    def put(offset, value, size=2):
        b[offset : offset + size] = value.to_bytes(size, "little", signed=value < 0)

    put(0, 29500)  # barometer low today
    put(14, 1107)  # time of barometer high today
    put(16, 19, 1)  # wind high today
    put(47, -55)  # outside temperature low today, -5.5 F
    put(49, 628)  # outside temperature high today
    put(53, 1140)
    put(65, 0x7FFF)  # dew point high today: dashed
    put(116, 55)  # rain rate high today, clicks per hour
    put(126 + 7, 140, 1)  # soil temperature 1 low today (50 F)
    put(276, 40, 1)  # outside humidity low today
    put(284 + 7, 88, 1)  # extra humidity 7 high today
    put(356, 12, 1)  # soil moisture 1 high today
    put(396 + 3, 9, 1)  # leaf wetness 4 high today
    put(432 + 3, 15, 1)  # leaf wetness 4 high this year
    return with_crc(bytes(b))


def archive_record(day: int, hhmm: int, temp10: int) -> bytes:
    r = bytearray(52)
    struct.pack_into("<HH", r, 0, day + 3 * 32 + 25 * 512, hhmm)
    struct.pack_into("<hhhHHHHHh", r, 4, temp10, temp10 + 10, temp10 - 10, 3, 6, 29900, 0x7FFF, 600, 700)
    r[22:30] = bytes([40, 80, 5, 17, 14, 4, 255, 2])
    struct.pack_into("<H", r, 30, 0x7FFF)
    r[32] = 255
    return bytes(r)


EMPTY_RECORD = b"\xff" * 52


def console_eeprom() -> bytearray:
    """45 N 90 W, 1000 ft, Central time, 0.2 mm collector, 30 minute archive."""
    e = bytearray(128)
    struct.pack_into("<hhh", e, 0x0B, 450, -900, 1000)
    e[0x11], e[0x2A], e[0x2B], e[0x2C], e[0x2D], e[0x33] = 6, 0xFF, 0x50, 1, 30, 0xFF
    return e


class DecodeHistory(unittest.TestCase):
    def test_hilows(self):
        d = proto.parse_hilows(hilows_block())
        self.assertEqual(d["barometer_lo_day"], 29.5)
        self.assertEqual(d["barometer_hi_day_time"], 1107)
        self.assertEqual(d["wind_speed_hi_day"], 19)
        self.assertEqual(d["outside_temp_lo_day"], -5.5)
        self.assertEqual(d["outside_temp_hi_day"], 62.8)
        self.assertEqual(d["outside_temp_hi_day_time"], 1140)
        self.assertEqual(d["rain_rate_hi_day_clicks"], 55)
        self.assertEqual(d["soil_temp_1_lo_day"], 50)
        self.assertEqual(d["outside_humidity_lo_day"], 40)
        self.assertEqual(d["extra_humidity_7_hi_day"], 88)
        self.assertEqual(d["soil_moisture_1_hi_day"], 12)
        self.assertEqual(d["leaf_wetness_4_hi_day"], 9)
        self.assertEqual(d["leaf_wetness_4_hi_year"], 15)
        for dashed in ("dew_point_hi_day", "uv_index_hi_day", "solar_radiation_hi_day", "extra_temp_1_hi_day"):
            self.assertIsNone(d[dashed], dashed)

    def test_hilows_bad_crc(self):
        with self.assertRaises(proto.VantageProtocolError):
            proto.parse_hilows(hilows_block()[:-1] + b"\x00")

    def test_alarms(self):
        p = bytearray(99)
        self.assertEqual(proto._alarms(p), [])
        p[70], p[71], p[72], p[73], p[74], p[75], p[82] = 0x01, 0x02, 0x80, 0x04, 0x04, 0x02, 0x40
        self.assertEqual(
            proto._alarms(p),
            [
                "Falling barometer trend",
                "15 minute rain (flash flood)",
                "Low wind chill",
                "High UV",
                "Low outside humidity",
                "High temperature, extra station 1",
                "Low soil temperature 1",
            ],
        )

    def test_rxcheck_counters_past_32767(self):
        d = proto.parse_rxcheck(b" -32767 15 0 -32768 -1\n\r")
        self.assertEqual(
            (d["rx_packets"], d["rx_missed"], d["rx_longest_run"], d["rx_crc_errors"]),
            (32769, 15, 32768, 65535),
        )

    def test_storm_date(self):
        self.assertEqual(proto._storm_date((12 << 12) | (23 << 7) | 26).isoformat(), "2026-12-23")
        self.assertIsNone(proto._storm_date(0xFFFF))

    def test_archive_record(self):
        d = proto.parse_archive_record(archive_record(14, 1530, 535))
        self.assertEqual(d["archive_time_stamp"].isoformat(), "2025-03-14T15:30:00")
        self.assertEqual(d["archive_outside_temp"], 53.5)
        self.assertEqual(d["archive_wind_hi"], 17)
        self.assertEqual(d["archive_wind_hi_dir"], 315.0)
        self.assertEqual(d["archive_wind_prevailing_dir"], 90.0)
        for dashed in ("archive_solar_radiation", "archive_uv_index", "archive_uv_index_hi"):
            self.assertIsNone(d[dashed], dashed)
        self.assertIsNone(proto.parse_archive_record(EMPTY_RECORD))


class FakeConsole(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.commands: list[bytes] = []
        self.drop: list[bytes] = []  # commands to ignore once each
        self.eeprom = console_eeprom()
        self.loop2 = LOOP2
        self.clock_set: bytes | None = None
        self.forgets_writes = False
        self.server = await asyncio.start_server(self._handle, "127.0.0.1", 0)
        self.port = self.server.sockets[0].getsockname()[1]

    async def asyncTearDown(self):
        self.server.close()
        await self.server.wait_closed()

    async def _handle(self, r, w):
        try:
            while line := await r.readline():
                cmd = line.strip()
                if cmd:
                    self.commands.append(cmd)
                if cmd in self.drop:
                    self.drop.remove(cmd)
                    continue
                if cmd == b"":
                    w.write(b"\n\r")
                elif cmd == b"NVER":
                    w.write(b"\n\rOK\n\r3.80\n\r")
                elif cmd == b"LPS 3 2":
                    w.write(b"\x06" + LOOP1)
                    await w.drain()
                    w.write(self.loop2)
                elif cmd == b"HILOWS":
                    w.write(b"\x06" + hilows_block())
                elif cmd == b"RXCHECK":
                    w.write(b"\n\rOK\n\r 21629 15 0 3204 128\n\r")
                elif cmd.startswith(b"EEBRD "):
                    start, length = (int(x, 16) for x in cmd.split()[1:])
                    w.write(b"\x06" + with_crc(bytes(self.eeprom[start : start + length])))
                elif cmd.startswith(b"EEBWR "):
                    start, length = (int(x, 16) for x in cmd.split()[1:])
                    w.write(b"\x06")
                    data = await r.readexactly(length + 2)
                    assert proto.crc16(data) == 0
                    if not self.forgets_writes:
                        self.eeprom[start : start + length] = data[:-2]
                    w.write(b"\x06")
                elif cmd == b"NEWSETUP":
                    w.write(b"\x06")
                elif cmd == b"SETTIME":
                    w.write(b"\x06")
                    data = await r.readexactly(8)
                    assert proto.crc16(data) == 0
                    self.clock_set = data[:6]
                    w.write(b"\x06")
                elif cmd.startswith((b"BAR=", b"LAMPS ")):
                    w.write(b"\n\rOK\n\r")
                elif cmd == b"GETTIME":
                    w.write(b"\x06" + with_crc(bytes([5, 32, 15, 14, 3, 125])))
                elif cmd == b"DMPAFT":
                    w.write(b"\x06")
                    stamp = await r.readexactly(6)
                    self.since = struct.unpack("<HH", stamp[:4])
                    assert proto.crc16(stamp) == 0
                    w.write(b"\x06" + with_crc(struct.pack("<HH", 1, 2)))
                    assert await r.readexactly(1) == b"\x06"
                    records = [archive_record(14, 1400, 100), archive_record(14, 1430, 200),
                               archive_record(14, 1500, 530), archive_record(14, 1530, 535), EMPTY_RECORD]
                    w.write(with_crc(b"\x00" + b"".join(records) + bytes(4)))
                    assert await r.readexactly(1) == b"\x1b"
                await w.drain()
        except ConnectionError:
            pass
        finally:
            w.close()

    async def test_fetch(self):
        d = await proto.async_fetch("127.0.0.1", self.port, with_version=True)
        self.assertEqual(d["firmware"], "3.80")
        self.assertEqual(d["outside_temp"], 40.1)
        self.assertEqual(d["altimeter"], 30.037)

    async def test_fetch_extras(self):
        d = await proto.async_fetch("127.0.0.1", self.port, with_extras=True, with_settings=True)
        self.assertNotIn("failed_command", d)
        self.assertEqual(d["outside_temp_hi_day"], 62.8)
        self.assertEqual(d["rx_packets"], 21629)
        self.assertEqual(d["rx_crc_errors"], 128)
        self.assertEqual((d["latitude"], d["longitude"], d["elevation_ft"]), (45.0, -90.0, 1000))
        self.assertEqual(d["rain_collector_setting"], "0.2 mm")
        self.assertEqual(d["archive_interval"], 30)
        self.assertEqual(d["console_clock"].isoformat(), "2025-03-14T15:32:05")
        self.assertEqual(d["archive_outside_temp"], 53.5)
        # Asked for records from a few intervals before the console's clock.
        self.assertEqual(self.since, (14 + 3 * 32 + 25 * 512, 1400))

    async def test_archive_only_when_new(self):
        first = await proto.async_fetch("127.0.0.1", self.port, with_extras=True, archive_interval=30)
        self.commands.clear()
        again = await proto.async_fetch(
            "127.0.0.1", self.port, with_extras=True, archive_interval=30,
            last_next_record=first["next_record"],
        )
        self.assertNotIn(b"DMPAFT", self.commands)
        self.assertNotIn("archive_outside_temp", again)

    async def test_dropped_command_is_retried(self):
        self.drop = [b"GETTIME"]
        old, proto.EXTRA_TIMEOUT = proto.EXTRA_TIMEOUT, 0.5
        try:
            d = await proto.async_fetch("127.0.0.1", self.port, with_extras=True)
        finally:
            proto.EXTRA_TIMEOUT = old
        self.assertNotIn("failed_command", d)
        self.assertEqual(self.commands.count(b"GETTIME"), 2)
        self.assertEqual(d["rx_packets"], 21629)

    async def test_unsupported_command_keeps_readings(self):
        self.drop = [b"HILOWS", b"HILOWS"]
        old, proto.EXTRA_TIMEOUT = proto.EXTRA_TIMEOUT, 0.5
        try:
            d = await proto.async_fetch("127.0.0.1", self.port, with_extras=True)
        finally:
            proto.EXTRA_TIMEOUT = old
        self.assertEqual(d["failed_command"], "HILOWS")
        self.assertEqual(d["outside_temp"], 40.1)

    async def test_refused(self):
        with self.assertRaises(proto.VantageConnectionError):
            await proto.async_fetch("127.0.0.1", 1, timeout=2)


# Only our own command line counts: under `unittest discover` argv[1] is not a host.
LIVE_HOST = os.environ.get("VANTAGE_HOST") or (
    sys.argv[1] if __name__ == "__main__" and len(sys.argv) > 1 else None
)


class Live(unittest.IsolatedAsyncioTestCase):
    @unittest.skipUnless(LIVE_HOST, "pass a host to test a live logger")
    async def test_live(self):
        d = await proto.async_fetch(LIVE_HOST, with_version=True)
        print("\nLIVE:", {k: d[k] for k in ("firmware", "outside_temp", "outside_humidity", "altimeter", "forecast_text")})
        self.assertIsNotNone(d["outside_temp"])


if __name__ == "__main__":
    unittest.main(argv=[sys.argv[0]], verbosity=2)
