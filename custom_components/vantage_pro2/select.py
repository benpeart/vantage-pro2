"""Drop-down settings for the Davis Vantage Pro2 integration."""

from __future__ import annotations

import calendar

from homeassistant.components.select import SelectEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from .const import CONF_DST_MODE, CONF_RAIN_COLLECTOR
from .coordinator import VantageConfigEntry
from .entity import VantageControl
from .settings import CHOICES, DST_AUTOMATIC, DST_HELD_OFF, DST_HELD_ON, dst_settings

DISPLAY = (
    ("barometer_unit", "Console barometer unit"),
    ("temperature_unit", "Console temperature unit"),
    ("elevation_unit", "Console elevation unit"),
    ("rain_unit", "Console rain unit"),
    ("wind_unit", "Console wind unit"),
    ("clock_format", "Console clock format"),
    ("date_format", "Console date format"),
)
DST_LABELS = {DST_AUTOMATIC: "Automatic", DST_HELD_ON: "On", DST_HELD_OFF: "Off"}
# The console's name for a collector, and the integration's.
COLLECTORS = {"0.01 in": "0.01in", "0.2 mm": "0.2mm", "0.1 mm": "0.1mm"}
MONTHS = list(calendar.month_name)[1:]


async def async_setup_entry(
    hass: HomeAssistant, entry: VantageConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    coordinator = entry.runtime_data
    async_add_entities(
        [VantageChoice(coordinator, key, name) for key, name in DISPLAY]
        + [
            VantageRainCollector(coordinator, "rain_collector_setting", "Rain collector"),
            VantageRainSeason(coordinator, "rain_season_start_month", "Rain year starts in"),
            VantageDaylightSaving(coordinator, "dst_mode", "Daylight saving time"),
        ]
    )


class VantageChoice(VantageControl, SelectEntity):
    """One of the console's own choices."""

    @property
    def options(self) -> list[str]:
        return list(CHOICES[self.key][3])

    @property
    def current_option(self) -> str | None:
        return self.reading

    async def async_select_option(self, option: str) -> None:
        await self.coordinator.async_configure(changes={self.key: option})


class VantageRainCollector(VantageChoice):
    """Sets the console and the size this integration converts clicks with."""

    async def async_select_option(self, option: str) -> None:
        await super().async_select_option(option)
        self.coordinator.set_option(CONF_RAIN_COLLECTOR, COLLECTORS[option])


class VantageRainSeason(VantageControl, SelectEntity):
    """The month in which the yearly rain total starts again."""

    _attr_options = MONTHS

    @property
    def current_option(self) -> str | None:
        return MONTHS[self.reading - 1] if self.reading and 1 <= self.reading <= 12 else None

    async def async_select_option(self, option: str) -> None:
        await self.coordinator.async_configure(changes={self.key: MONTHS.index(option) + 1})


class VantageDaylightSaving(VantageControl, SelectEntity):
    """Automatic follows the time zone; On and Off hold the console there."""

    _attr_options = list(DST_LABELS.values())

    @property
    def current_option(self) -> str:
        return DST_LABELS[self.coordinator.dst_mode]

    async def async_select_option(self, option: str) -> None:
        mode = next(mode for mode, label in DST_LABELS.items() if label == option)
        # Remember the choice first, or the automatic upkeep could undo the change.
        self.coordinator.set_option(CONF_DST_MODE, mode)
        await self.coordinator.async_configure(
            changes=dst_settings(mode, dt_util.now()),
            clock=(lambda: dt_util.now().replace(tzinfo=None)) if self.coordinator.auto_time else None,
        )
