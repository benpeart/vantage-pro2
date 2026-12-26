"""Buttons for the Davis Vantage Pro2 integration."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from .coordinator import VantageConfigEntry
from .entity import VantageControl


async def async_setup_entry(
    hass: HomeAssistant, entry: VantageConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    async_add_entities([VantageSetClock(entry.runtime_data, "set_clock", "Set console clock now")])


class VantageSetClock(VantageControl, ButtonEntity):
    _attr_icon = "mdi:clock-check"

    async def async_press(self) -> None:
        await self.coordinator.async_configure(clock=lambda: dt_util.now().replace(tzinfo=None))
