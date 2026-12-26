"""Console settings: decoding, encoding, automatic upkeep and writing to a console."""

from datetime import datetime, timedelta, tzinfo
import pathlib
import struct
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).parent))

import test_protocol  # noqa: E402
from test_protocol import LOOP2, console_eeprom, proto  # noqa: E402

settings = proto.settings

# Nothing that erases records or cuts off the sensors may ever be sent.
DESTRUCTIVE = (b"CLR", b"SETPER", b"STOP", b"START", b"BAUD", b"EEWR")
# Factory calibration, elevation (set with BAR=) and the archive interval.
PROTECTED = set(range(0x01, 0x0B)) | {0x0F, 0x10, 0x2D} | set(range(0x17, 0x29))


class Zone(tzinfo):
    """A time zone with US-style dates, so no time zone database is needed."""

    def __init__(self, key: str, standard_hours: float, has_dst: bool) -> None:
        self.key, self.standard, self.has_dst = key, standard_hours, has_dst

    def dst(self, when):
        return timedelta(hours=1 if self.has_dst and 4 <= when.month <= 10 else 0)

    def utcoffset(self, when):
        return timedelta(hours=self.standard) + self.dst(when)


EASTERN = Zone("America/New_York", -5, True)
ARIZONA = Zone("America/Phoenix", -7, False)
AUCKLAND = Zone("Pacific/Auckland", 12, True)
INDIA = Zone("Asia/Kolkata", 5.5, False)


def apply(eeprom: bytearray, changes: dict) -> bytearray:
    out = bytearray(eeprom)
    for address, data in settings.encode(changes, eeprom):
        out[address : address + len(data)] = data
    return out


class Coding(unittest.TestCase):
    def test_decode(self):
        d = settings.decode(console_eeprom())
        self.assertEqual((d["latitude"], d["longitude"], d["elevation_ft"]), (45.0, -90.0, 1000))
        self.assertEqual((d["utc_offset_min"], d["rain_collector_setting"]), (-360, "0.2 mm"))
        self.assertEqual((d["dst_manual"], d["wind_unit"], d["clock_format"]), (False, "mph", "12 hour"))

    def test_every_choice_round_trips_without_disturbing_others(self):
        start = settings.decode(console_eeprom())
        for name, (_, _, _, choices) in settings.CHOICES.items():
            for choice in choices:
                with self.subTest(name=name, choice=choice):
                    got = settings.decode(apply(console_eeprom(), {name: choice}))
                    self.assertEqual(got, start | {name: choice})

    def test_numbers_round_trip(self):
        for name, value in (
            ("latitude", -33.9), ("longitude", 151.2), ("wind_dir_cal", -180), ("wind_dir_cal", 359),
            ("temp_in_cal", -12.8), ("temp_out_cal", 12.7), ("hum_in_cal", -5), ("hum_out_cal", 7),
            ("rain_season_start_month", 10), ("utc_offset_min", -210), ("utc_offset_min", 345),
        ):
            with self.subTest(name=name, value=value):
                self.assertEqual(settings.decode(apply(console_eeprom(), {name: value}))[name], value)

    def test_check_bytes_and_hemisphere_bits(self):
        e = apply(console_eeprom(), {"wind_unit": "knots", "temp_in_cal": 1.5, "latitude": -10, "longitude": 10})
        self.assertEqual(e[0x29] ^ e[0x2A], 0xFF)
        self.assertEqual(e[0x32] ^ e[0x33], 0xFF)
        self.assertEqual(e[0x2B] & 0xC0, 0x80)  # south, east

    def test_unchanged_values_write_nothing(self):
        e = console_eeprom()
        self.assertEqual(settings.encode({"latitude": 45.0, "rain_unit": "inches"}, apply(e, {"latitude": 45.0})), [])

    def test_impossible_values_are_refused(self):
        for changes in ({"latitude": 91}, {"temp_out_cal": 13}, {"wind_dir_cal": 360},
                        {"rain_season_start_month": 13}, {"wind_unit": "furlongs"}, {"archive_interval": 1}):
            with self.subTest(changes), self.assertRaises(ValueError):
                settings.encode(changes, console_eeprom())

    def test_protected_addresses_are_never_written(self):
        changes = {name: choices[-1] for name, (_, _, _, choices) in settings.CHOICES.items()}
        changes |= dict.fromkeys(settings.CALIBRATIONS, 1)
        changes |= {"latitude": 1, "longitude": 1, "wind_dir_cal": 1, "rain_season_start_month": 2,
                    "utc_offset_min": 60, "dst_manual": True, "dst_on": True}
        for address, data in settings.encode(changes, console_eeprom()):
            self.assertFalse(PROTECTED & set(range(address, address + len(data))), hex(address))


class Upkeep(unittest.TestCase):
    HOME = (45.02, -90.04, 305)  # within a tenth of a degree and 100 ft of the console

    def plan(self, zone=EASTERN, when=(2026, 1, 15, 12), drift=0.0, home=HOME, mode="automatic",
             auto_time=True, auto_location=True, **console):
        now = datetime(*when, tzinfo=zone)
        offset = settings.time_zone_facts(now)[0]
        base = settings.decode(console_eeprom()) | {"utc_offset_min": offset, "bar_offset": 0.0}
        return settings.plan_upkeep(
            base | console, now, clock_drift=drift, auto_time=auto_time, dst_mode=mode,
            auto_location=auto_location, home=home,
        )

    def test_nothing_to_do(self):
        self.assertEqual(self.plan(), {})
        self.assertEqual(self.plan(drift=25), {})

    def test_clock_drift(self):
        self.assertEqual(self.plan(drift=120), {"clock": True})
        self.assertEqual(self.plan(drift=-31), {"clock": True})
        self.assertEqual(self.plan(drift=120, auto_time=False), {})
        self.assertEqual(self.plan(drift=None), {})

    def test_clock_is_left_alone_around_midnight(self):
        for when in ((2026, 1, 15, 23, 58), (2026, 1, 15, 0, 1)):
            self.assertEqual(self.plan(when=when, drift=120), {}, when)

    def test_time_zone(self):
        self.assertEqual(self.plan(utc_offset_min=-480), {"utc_offset_min": -300})
        self.assertEqual(self.plan(zone=INDIA, utc_offset_min=0, dst_manual=True), {"utc_offset_min": 330})

    def test_console_keeps_its_own_daylight_saving_where_it_knows_the_dates(self):
        self.assertEqual(self.plan(when=(2026, 7, 1, 12)), {})
        self.assertEqual(self.plan(dst_manual=True), {"dst_manual": False, "clock": True})

    def test_daylight_saving_follows_home_assistant_elsewhere(self):
        self.assertEqual(self.plan(zone=ARIZONA), {"dst_manual": True, "clock": True})
        summer_in_new_zealand = self.plan(zone=AUCKLAND, when=(2026, 7, 1, 12), dst_manual=True)
        self.assertEqual(summer_in_new_zealand, {"dst_on": True, "clock": True})

    def test_daylight_saving_held_on_or_off(self):
        self.assertEqual(self.plan(mode="on"), {"dst_manual": True, "dst_on": True, "clock": True})
        self.assertEqual(self.plan(mode="off", dst_manual=True), {})

    def test_location(self):
        self.assertEqual(self.plan(home=(42.512, -73.134, 305)), {"latitude": 42.5, "longitude": -73.1})
        self.assertEqual(self.plan(home=(42.5, -73.1, 305), auto_location=False), {})
        self.assertEqual(self.plan(home=(0, 0, 0)), {})

    def test_elevation(self):
        high = (45.0, -90.0, 600)
        self.assertEqual(self.plan(home=high), {"elevation_ft": 1969})
        self.assertEqual(self.plan(home=high, bar_offset=0.02), {})
        self.assertEqual(self.plan(home=(45.0, -90.0, 0)), {})

    def test_nothing_before_settings_are_read(self):
        now = datetime(2026, 1, 15, 12, tzinfo=EASTERN)
        self.assertEqual(settings.plan_upkeep(
            {}, now, clock_drift=999, auto_time=True, dst_mode="automatic", auto_location=True, home=self.HOME), {})


class Writing(test_protocol.FakeConsole):
    """Against the fake console. The inherited read tests are not repeated."""

    test_fetch = test_fetch_extras = test_archive_only_when_new = None
    test_dropped_command_is_retried = test_unsupported_command_keeps_readings = test_refused = None

    def tearDown(self):
        sent = [c for c in self.commands if c.startswith(DESTRUCTIVE)]
        self.assertEqual(sent, [])

    async def configure(self, **kwargs):
        await proto.async_configure("127.0.0.1", self.port, **kwargs)

    async def test_settings_are_written_and_read_back(self):
        await self.configure(changes={"latitude": 42.5, "longitude": -73.1, "wind_dir_cal": 180})
        d = settings.decode(self.eeprom)
        self.assertEqual((d["latitude"], d["longitude"], d["wind_dir_cal"]), (42.5, -73.1, 180))
        self.assertIn(b"NEWSETUP", self.commands)

    async def test_no_change_writes_nothing(self):
        await self.configure(changes={"latitude": 45.0})
        self.assertFalse([c for c in self.commands if c.startswith((b"EEBWR", b"NEWSETUP"))])

    async def test_a_setting_the_console_ignores_is_an_error(self):
        self.forgets_writes = True
        with self.assertRaises(proto.VantageProtocolError):
            await self.configure(changes={"wind_dir_cal": 10})

    async def test_impossible_value_sends_nothing(self):
        with self.assertRaises(proto.VantageError):
            await self.configure(changes={"wind_dir_cal": 999})
        self.assertFalse([c for c in self.commands if c.startswith(b"EEBWR")])

    async def test_clock(self):
        await self.configure(clock=lambda: datetime(2026, 3, 14, 15, 9, 26))
        self.assertEqual(self.clock_set, bytes([26, 9, 15, 14, 3, 126]))

    async def test_elevation(self):
        await self.configure(elevation_ft=1500)
        self.assertEqual([c for c in self.commands if c.startswith(b"BAR=")], [b"BAR=0 1500"])

    async def test_elevation_keeps_a_barometer_offset(self):
        packet = bytearray(LOOP2)
        struct.pack_into("<h", packet, 61, 50)  # +0.050 inHg set by the user
        packet[-2:] = proto.crc16(bytes(packet[:-2])).to_bytes(2, "big")
        self.loop2 = bytes(packet)
        await self.configure(elevation_ft=1500)
        bar = [c for c in self.commands if c.startswith(b"BAR=")]
        self.assertEqual(bar[0], b"BAR=0 1500")
        self.assertEqual(bar[1], b"BAR=30139 1500")  # LOOP barometer 30.089 plus the offset

    async def test_backlight(self):
        await self.configure(lamps=True)
        self.assertIn(b"LAMPS 1", self.commands)


if __name__ == "__main__":
    unittest.main()
