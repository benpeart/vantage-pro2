"""The integration running inside Home Assistant against the fake console.

Skipped when Home Assistant is not installed; CI installs it.
"""

import pathlib
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).parent))

from test_integration import HAS_HA  # noqa: E402
from test_protocol import FakeConsole, proto  # noqa: E402

if HAS_HA:
    from homeassistant import bootstrap, loader
    from homeassistant.config_entries import ConfigEntries
    from homeassistant.core import HomeAssistant
    from homeassistant.helpers import entity_registry as er
    from homeassistant.setup import async_setup_component

ROOT = pathlib.Path(__file__).parent.parent


@unittest.skipUnless(HAS_HA, "Home Assistant is not installed")
class InHomeAssistant(FakeConsole):
    test_fetch = test_fetch_extras = test_archive_only_when_new = None
    test_dropped_command_is_retried = test_unsupported_command_keeps_readings = test_refused = None

    async def asyncSetUp(self):
        await super().asyncSetUp()
        config = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, config, True)
        shutil.copytree(ROOT / "custom_components", pathlib.Path(config) / "custom_components")
        hass = self.hass = HomeAssistant(config)
        hass.config.skip_pip = True
        hass.config.latitude, hass.config.longitude, hass.config.elevation = 42.512, -73.134, 305
        await hass.config.async_set_time_zone("America/New_York")
        loader.async_setup(hass)
        hass.config_entries = ConfigEntries(hass, {})
        await bootstrap.async_load_base_functionality(hass)
        await async_setup_component(hass, "homeassistant", {})

    async def asyncTearDown(self):
        await self.hass.async_stop(force=True)
        await super().asyncTearDown()

    async def add(self):
        result = await self.hass.config_entries.flow.async_init(
            "vantage_pro2", context={"source": "user"},
            data={"name": "Test", "host": "127.0.0.1", "port": self.port,
                  "rain_collector": "0.01in", "scan_interval": 3600},
        )
        self.entry = result["result"]
        await self.settle()

    async def settle(self):
        await self.hass.async_block_till_done(wait_background_tasks=True)

    def entity(self, domain: str, key: str) -> str:
        return er.async_get(self.hass).async_get_entity_id(domain, "vantage_pro2", f"{self.entry.entry_id}_set_{key}")

    def state(self, domain: str, key: str) -> str:
        return self.hass.states.get(self.entity(domain, key)).state

    async def call(self, domain: str, service: str, key: str, **data):
        await self.hass.services.async_call(
            domain, service, {"entity_id": self.entity(domain, key), **data}, blocking=True
        )
        await self.settle()

    async def test_controls(self):
        await self.add()
        integration = sys.modules["custom_components.vantage_pro2.settings"]

        # On setup the console is brought in line with Home Assistant.
        console = integration.decode(self.eeprom)
        self.assertEqual((console["latitude"], console["longitude"]), (42.5, -73.1))
        self.assertEqual(console["utc_offset_min"], -300)
        self.assertEqual(self.state("number", "latitude"), "42.5")
        self.assertEqual(self.state("switch", "auto_time"), "on")
        self.assertEqual(self.state("select", "dst_mode"), "Automatic")

        # Every control shows a value.
        for entity in er.async_entries_for_config_entry(er.async_get(self.hass), self.entry.entry_id):
            if entity.entity_category == "config" and entity.domain not in ("button", "switch"):
                self.assertNotIn(self.hass.states.get(entity.entity_id).state, ("unknown", "unavailable"),
                                 entity.entity_id)

        await self.call("number", "set_value", "wind_dir_cal", value=180)
        self.assertEqual(integration.decode(self.eeprom)["wind_dir_cal"], 180)

        await self.call("select", "select_option", "wind_unit", option="knots")
        self.assertEqual(self.state("select", "wind_unit"), "knots")

        # Setting a location by hand stops it following Home Assistant.
        await self.call("number", "set_value", "latitude", value=40.0)
        self.assertEqual(self.state("switch", "auto_location"), "off")
        self.assertEqual(integration.decode(self.eeprom)["latitude"], 40.0)

        await self.call("select", "select_option", "dst_mode", option="On")
        console = integration.decode(self.eeprom)
        self.assertEqual((console["dst_manual"], console["dst_on"]), (True, True))
        self.assertEqual(self.state("select", "dst_mode"), "On")

        self.clock_set = None
        await self.call("button", "press", "set_clock")
        self.assertIsNotNone(self.clock_set)

        await self.call("datetime", "set_value", "console_clock", datetime="2026-01-02 03:04:05")
        self.assertEqual(self.clock_set, bytes([5, 4, 3, 2, 1, 126]))
        self.assertEqual(self.state("switch", "auto_time"), "off")

        await self.call("switch", "turn_on", "console_light")
        self.assertIn(b"LAMPS 1", self.commands)

        # Changing the rain collector changes the console and this integration.
        await self.call("select", "select_option", "rain_collector_setting", option="0.1 mm")
        self.assertEqual(self.entry.options["rain_collector"], "0.1mm")
        self.assertEqual(integration.decode(self.eeprom)["rain_collector_setting"], "0.1 mm")
        self.assertEqual(self.state("switch", "auto_location"), "off")  # choices survive the reload


if __name__ == "__main__":
    unittest.main()
