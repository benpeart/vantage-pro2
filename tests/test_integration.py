"""Sensor definitions and unit conversion, checked against Home Assistant itself.

Skipped when Home Assistant is not installed; CI installs it.
"""

from datetime import date, datetime
import pathlib
import sys
from types import SimpleNamespace
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).parent))
sys.path.insert(0, str(pathlib.Path(__file__).parent.parent))

# A bare "import homeassistant" can find a config folder of that name in the repository.
try:
    import homeassistant.const  # noqa: F401
    HAS_HA = True
except ImportError:
    HAS_HA = False

from test_protocol import LOOP1, LOOP2, archive_record, hilows_block, proto  # noqa: E402

if HAS_HA:
    from homeassistant.components.sensor import SensorDeviceClass, SensorStateClass
    from homeassistant.components.sensor.const import DEVICE_CLASS_STATE_CLASSES, DEVICE_CLASS_UNITS
    from homeassistant.helpers.update_coordinator import UpdateFailed

    from custom_components.vantage_pro2 import coordinator, sensor
    from custom_components.vantage_pro2.const import RAIN_COLLECTORS

needs_ha = unittest.skipUnless(HAS_HA, "Home Assistant is not installed")

COUNTERS = {"rain_day", "rain_month", "rain_year", "rx_packets", "rx_missed", "rx_crc_errors", "rx_resyncs"}


def raw_read() -> dict:
    """Everything one full read of the console can return."""
    data = proto.describe(proto.parse_packet(LOOP1) | proto.parse_packet(LOOP2))
    data |= proto.parse_hilows(hilows_block())
    data |= proto.parse_archive_record(archive_record(14, 1530, 535))
    data |= proto.parse_rxcheck(b" 21629 15 0 3204 128\n\r")
    data |= {
        "latitude": 45.0, "longitude": -90.0, "elevation_ft": 1000, "archive_interval": 30,
        "rain_collector_setting": "0.01 in", "rain_season_start_month": 1,
        "console_clock": datetime(2025, 3, 14, 15, 32, 5),
    }
    return data


class FakeCoordinator(SimpleNamespace):
    def __init__(self, *reads, collector: str = "0.01in"):
        super().__init__(
            reads=list(reads), firmware=None, _last={}, _stale_polls=0, click_in=RAIN_COLLECTORS[collector]
        )

    async def _fetch(self):
        read = self.reads.pop(0)
        if isinstance(read, Exception):
            raise read
        return dict(read)

    async def poll(self) -> dict:
        return await coordinator.VantageCoordinator._async_update_data(self)


@needs_ha
class Definitions(unittest.IsolatedAsyncioTestCase):
    async def test_every_sensor_has_a_value_to_read(self):
        """A misspelt key would leave a sensor permanently unknown or never created."""
        data = await FakeCoordinator(raw_read()).poll()
        data.setdefault("archive_next_record", None)
        missing = [d.key for d in sensor.ALL_SENSORS if d.key not in data]
        self.assertEqual(missing, [])
        for d in sensor.ALL_SENSORS:
            if d.time_key:
                self.assertIn(d.time_key, data)

    def test_keys_and_names_are_unique(self):
        for attribute in ("key", "name"):
            values = [getattr(d, attribute) for d in sensor.ALL_SENSORS]
            self.assertEqual(len(values), len(set(values)), attribute)

    def test_directions_are_averaged_as_angles(self):
        for d in sensor.ALL_SENSORS:
            if d.native_unit_of_measurement == "°" and d.state_class:
                self.assertEqual(d.state_class, SensorStateClass.MEASUREMENT_ANGLE, d.key)
            if d.key.endswith("_dir"):
                self.assertEqual(d.state_class, SensorStateClass.MEASUREMENT_ANGLE, d.key)

    def test_only_counters_accumulate(self):
        total = {d.key for d in sensor.ALL_SENSORS if d.state_class == SensorStateClass.TOTAL_INCREASING}
        self.assertEqual(total, COUNTERS)

    def test_home_assistant_accepts_each_combination(self):
        for d in sensor.ALL_SENSORS:
            if d.device_class is None:
                continue
            with self.subTest(d.key):
                if units := DEVICE_CLASS_UNITS.get(d.device_class):
                    self.assertIn(d.native_unit_of_measurement, units)
                if d.state_class:
                    self.assertIn(d.state_class, DEVICE_CLASS_STATE_CLASSES[d.device_class])

    async def test_values_have_the_type_home_assistant_needs(self):
        data = await FakeCoordinator(raw_read()).poll()
        for d in sensor.ALL_SENSORS:
            value = data.get(d.key)
            if value is None:
                continue
            with self.subTest(d.key):
                if d.device_class == SensorDeviceClass.TIMESTAMP:
                    self.assertIsNotNone(value.tzinfo)
                elif d.device_class == SensorDeviceClass.DATE:
                    self.assertIsInstance(value, date)
                elif d.state_class or d.native_unit_of_measurement:
                    self.assertIsInstance(value, (int, float))


@needs_ha
class Conversion(unittest.IsolatedAsyncioTestCase):
    async def test_rain_clicks_use_the_collector_size(self):
        read = {"rain_day_clicks": 100, "rain_rate_hi_day_clicks": 50, "rain_15min_clicks": None}
        for collector, day in (("0.01in", 1.0), ("0.2mm", 0.787), ("0.1mm", 0.394)):
            data = await FakeCoordinator(read, collector=collector).poll()
            self.assertEqual(data["rain_day"], day, collector)
            self.assertEqual(data["rain_rate_hi_day"], round(day / 2, 3), collector)
            self.assertIsNone(data["rain_15min"])

    async def test_times_of_day(self):
        data = await FakeCoordinator({"sunrise": 728, "sunset": 1659, "outside_temp_hi_day_time": 2460}).poll()
        self.assertEqual((data["sunrise"].hour, data["sunrise"].minute), (7, 28))
        self.assertEqual((data["sunset"].hour, data["sunset"].minute), (16, 59))
        self.assertIsNotNone(data["sunrise"].tzinfo)
        self.assertIsNone(data["outside_temp_hi_day_time"])

    async def test_skipped_values_carry_over_then_expire(self):
        partial = {"outside_temp": 41.0, "failed_command": "HILOWS"}
        limit = coordinator.MAX_STALE_POLLS
        station = FakeCoordinator({"outside_temp": 40.0, "outside_temp_hi_day": 62.8}, *[partial] * (limit + 1))
        await station.poll()
        for _ in range(limit):
            self.assertEqual((await station.poll())["outside_temp_hi_day"], 62.8)
        self.assertNotIn("outside_temp_hi_day", await station.poll())

    async def test_one_bad_read_is_retried(self):
        delay, coordinator.RETRY_DELAY = coordinator.RETRY_DELAY, 0
        self.addCleanup(setattr, coordinator, "RETRY_DELAY", delay)
        error = coordinator.VantageError("dropped")
        self.assertEqual((await FakeCoordinator(error, {"outside_temp": 40.0}).poll())["outside_temp"], 40.0)
        with self.assertRaises(UpdateFailed):
            await FakeCoordinator(error, error).poll()


if __name__ == "__main__":
    unittest.main()
