"""Protocol tests. Loads protocol.py directly so Home Assistant is not needed.

Run:  python -I tests/test_protocol.py            (recorded packets + fake console)
      python -I tests/test_protocol.py <host>     (also hits a real logger)
"""
import asyncio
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


class Decode(unittest.TestCase):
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

    def test_text(self):
        d = proto.describe(proto.parse_packet(LOOP1))
        self.assertEqual(d["bar_trend_text"], "Falling slowly")
        self.assertEqual(d["forecast_text"], "Partly cloudy")


class FakeConsole(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.server = await asyncio.start_server(self._handle, "127.0.0.1", 0)
        self.port = self.server.sockets[0].getsockname()[1]

    async def asyncTearDown(self):
        self.server.close()
        await self.server.wait_closed()

    async def _handle(self, r, w):
        try:
            while line := await r.readline():
                cmd = line.strip()
                if cmd == b"":
                    w.write(b"\n\r")
                elif cmd == b"NVER":
                    w.write(b"\n\rOK\n\r3.80\n\r")
                elif cmd == b"LPS 3 2":
                    w.write(b"\x06" + LOOP1)
                    await w.drain()
                    w.write(LOOP2)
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

    async def test_refused(self):
        with self.assertRaises(proto.VantageConnectionError):
            await proto.async_fetch("127.0.0.1", 1, timeout=2)


class Live(unittest.IsolatedAsyncioTestCase):
    @unittest.skipUnless(len(sys.argv) > 1, "pass a host to test a live logger")
    async def test_live(self):
        d = await proto.async_fetch(sys.argv[1], with_version=True)
        print("\nLIVE:", {k: d[k] for k in ("firmware", "outside_temp", "outside_humidity", "altimeter", "forecast_text")})
        self.assertIsNotNone(d["outside_temp"])


if __name__ == "__main__":
    unittest.main(argv=[sys.argv[0]], verbosity=2)
