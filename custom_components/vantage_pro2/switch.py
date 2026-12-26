"""Switches for the Davis Vantage Pro2 integration."""

from __future__ import annotations

from homeassistant.components.switch import SwitchEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import CONF_AUTO_LOCATION, CONF_AUTO_TIME
from .coordinator import VantageConfigEntry
from .entity import VantageControl

AUTOMATIC = (
    (CONF_AUTO_TIME, "Set clock from Home Assistant"),
    (CONF_AUTO_LOCATION, "Set location from Home Assistant"),
)


async def async_setup_entry(
    hass: HomeAssistant, entry: VantageConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    coordinator = entry.runtime_data
    async_add_entities(
        [VantageAutomatic(coordinator, key, name) for key, name in AUTOMATIC]
        + [VantageConsoleLight(coordinator, "console_light", "Console backlight")]
    )


class VantageAutomatic(VantageControl, SwitchEntity):
    """Whether Home Assistant keeps a setting up to date."""

    @property
    def is_on(self) -> bool:
        return getattr(self.coordinator, self.key)

    async def async_turn_on(self, **kwargs) -> None:
        self.coordinator.set_option(self.key, True)
        await self.coordinator.async_upkeep()

    async def async_turn_off(self, **kwargs) -> None:
        self.coordinator.set_option(self.key, False)


class VantageConsoleLight(VantageControl, SwitchEntity):
    """The backlight. The console cannot report it, so the state is assumed."""

    _attr_assumed_state = True
    _attr_icon = "mdi:lightbulb"

    @property
    def is_on(self) -> bool:
        return self.coordinator.console_light

    async def _set(self, on: bool) -> None:
        await self.coordinator.async_configure(lamps=on)
        self.coordinator.console_light = on
        self.async_write_ha_state()

    async def async_turn_on(self, **kwargs) -> None:
        await self._set(True)

    async def async_turn_off(self, **kwargs) -> None:
        await self._set(False)
