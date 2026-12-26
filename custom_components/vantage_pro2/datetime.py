"""The console clock, for setting it by hand."""

from __future__ import annotations

from datetime import datetime

from homeassistant.components.datetime import DateTimeEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from .const import CONF_AUTO_TIME
from .coordinator import VantageConfigEntry
from .entity import VantageControl


async def async_setup_entry(
    hass: HomeAssistant, entry: VantageConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    async_add_entities([VantageClock(entry.runtime_data, "console_clock", "Console clock")])


class VantageClock(VantageControl, DateTimeEntity):
    @property
    def native_value(self) -> datetime | None:
        return self.reading

    async def async_set_value(self, value: datetime) -> None:
        self.coordinator.set_option(CONF_AUTO_TIME, False)
        local = dt_util.as_local(value).replace(tzinfo=None)
        await self.coordinator.async_configure(clock=lambda: local)
