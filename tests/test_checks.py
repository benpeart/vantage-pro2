"""The value checks, shown to pass on real packets and to catch each kind of fault.

Run all tests:  python -m unittest discover -s tests
"""

import ast
import contextlib
from datetime import datetime, timedelta
import io
import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).parent))

from check_station import compare  # noqa: E402
from checks import altimeter_inhg, dew_point_f, direction_offset, problems, vane_looks_turned  # noqa: E402
from test_protocol import LOOP1, LOOP2, proto  # noqa: E402


def recorded() -> dict:
    return proto.parse_packet(LOOP1) | proto.parse_packet(LOOP2)


# A windy, rainy day that hangs together.
GOOD = {
    "outside_temp": 60.0, "outside_temp_hi_day": 65.0, "outside_temp_lo_day": 50.0,
    "outside_temp_hi_month": 70.0, "outside_temp_lo_month": 30.0,
    "outside_humidity": 70, "dew_point": 50, "wind_chill": 60,
    "wind_speed": 12, "wind_speed_hi_day": 30, "wind_avg_10min": 8.0, "wind_gust_10min": 19,
    "wind_dir": 200, "wind_gust_dir": 210,
    "barometer": 30.0, "altimeter": 29.95, "abs_pressure": 28.9, "elevation_ft": 1000,
    "rain_15min_clicks": 2, "rain_1h_clicks": 10, "rain_24h_clicks": 90, "rain_day_clicks": 60,
    "rain_month_clicks": 500, "rain_year_clicks": 3000, "storm_rain_in": 1.2,
    "rx_packets": 30000, "rx_missed": 40,
}


class RealPackets(unittest.TestCase):
    def test_recorded_console_readings_hang_together(self):
        self.assertEqual(problems(recorded()), [])

    def test_good_day(self):
        data = GOOD | {"altimeter": round(altimeter_inhg(28.9, 1000), 3)}
        self.assertEqual(problems(data), [])


class Faults(unittest.TestCase):
    """Each entry is a mistake a decoder or station could make."""

    CASES = {
        "temperature not divided by ten": {"outside_temp": 600},
        "counter read as signed": {"rx_packets": -32767},
        "gust read as tenths": {"wind_gust_10min": 1.9},
        "direction out of range": {"wind_dir": 400},
        "missing marker read as a value": {"wind_speed": 255},
        "humidity impossible": {"outside_humidity": 150},
        "dew point from the wrong offset": {"dew_point": 70},
        "dew point disagrees with humidity": {"dew_point": 30},
        "high and low swapped": {"outside_temp_hi_day": 50.0, "outside_temp_lo_day": 65.0},
        "month high below today's": {"outside_temp_hi_month": 55.0},
        "pressure scaled wrongly": {"barometer": 3.0},
        "altimeter from the wrong field": {"altimeter": 29.5},
        "rain windows out of order": {"rain_1h_clicks": 200},
        "year rain below month": {"rain_year_clicks": 100},
        "negative rain": {"rain_day_clicks": -1},
        "storm rain in the wrong unit": {"storm_rain_in": 120.0},
        "wind chill above temperature": {"wind_chill": 75},
    }

    def test_each_fault_is_reported(self):
        good = GOOD | {"altimeter": round(altimeter_inhg(28.9, 1000), 3)}
        for name, fault in self.CASES.items():
            with self.subTest(name):
                self.assertNotEqual(problems(good | fault), [])

    def test_clock_drift(self):
        now = datetime(2026, 1, 1, 12)
        self.assertEqual(problems({"console_clock": now + timedelta(seconds=30)}, now=now), [])
        self.assertEqual(
            problems({"console_clock": now + timedelta(minutes=2)}, now=now), ["console clock is 2 min fast"]
        )

    def test_dashed_values_are_ignored(self):
        self.assertEqual(problems(dict.fromkeys(GOOD)), [])


class Formulas(unittest.TestCase):
    def test_dew_point(self):
        self.assertAlmostEqual(dew_point_f(68, 50), 48.7, delta=0.3)
        self.assertAlmostEqual(dew_point_f(50, 100), 50, delta=0.01)

    def test_altimeter(self):
        self.assertAlmostEqual(altimeter_inhg(29.92, 0), 29.91, delta=0.01)
        # The recorded station pressure and altimeter are about 1500 ft apart.
        self.assertAlmostEqual(altimeter_inhg(28.393, 1500), 29.97, delta=0.05)


class Vane(unittest.TestCase):
    """A turned vane agrees with everything on the console, so it needs a reference."""

    def test_backwards(self):
        pairs = [((d + 180) % 360, d) for d in (190, 200, 250, 260, 270, 355, 5)]
        offset, consistency = direction_offset(pairs)
        self.assertAlmostEqual(abs(offset), 180, delta=1)
        self.assertAlmostEqual(consistency, 1, delta=0.01)
        self.assertTrue(vane_looks_turned(pairs))

    def test_aligned_across_north(self):
        self.assertFalse(vane_looks_turned([(355, 5), (5, 355), (10, 350), (350, 10), (0, 15), (20, 0)]))

    def test_not_enough_to_judge(self):
        self.assertIsNone(vane_looks_turned([(0, 180)] * 3))
        self.assertIsNone(vane_looks_turned([(a, 0) for a in range(0, 360, 45)]))

    def test_compare_with_airports(self):
        start = datetime(2026, 1, 1, 12)
        records = [
            {"archive_time_stamp": start + timedelta(minutes=30 * i), "archive_outside_temp": 50.0,
             "archive_wind_avg": 8, "archive_wind_prevailing_dir": 90.0}
            for i in range(8)
        ]
        reports = [
            {"obsTime": r["archive_time_stamp"].astimezone().timestamp(), "temp": 10, "wdir": 270, "wspd": 10}
            for r in records
        ]
        with contextlib.redirect_stdout(io.StringIO()):
            found = compare(records, reports)
        self.assertEqual(len(found), 1, found)
        self.assertIn("wind direction", found[0])


class Directions(unittest.TestCase):
    def test_every_archive_compass_code(self):
        record = bytearray(52)
        record[0:4] = (14 + 3 * 32 + 25 * 512).to_bytes(2, "little") + (1200).to_bytes(2, "little")
        for code in range(256):
            record[26] = record[27] = code
            got = proto.parse_archive_record(bytes(record))["archive_wind_hi_dir"]
            self.assertEqual(got, code * 22.5 if code < 16 else None, code)

    def test_live_direction(self):
        for raw, want in ((0, None), (1, 1), (180, 180), (360, 360), (361, None), (0x7FFF, None), (0xFFFF, None)):
            self.assertEqual(proto._dir(raw.to_bytes(2, "little"), 0), want, raw)


class TestFiles(unittest.TestCase):
    def test_no_test_is_hidden_by_a_duplicate_name(self):
        """A second class or method of the same name silently replaces the first."""
        for path in pathlib.Path(__file__).parent.glob("test_*.py"):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            scopes = [tree] + [n for n in tree.body if isinstance(n, ast.ClassDef)]
            for scope in scopes:
                names = [
                    n.name for n in scope.body
                    if isinstance(n, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
                ]
                self.assertEqual(len(names), len(set(names)), f"duplicate name in {path.name}")


if __name__ == "__main__":
    unittest.main()
