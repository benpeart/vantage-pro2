"""Davis Vantage Pro2 (WeatherLink IP) integration."""

from __future__ import annotations

from homeassistant.core import HomeAssistant, callback

from .coordinator import VantageConfigEntry, VantageCoordinator

PLATFORMS = ["sensor", "binary_sensor", "button", "datetime", "number", "select", "switch"]


async def async_setup_entry(hass: HomeAssistant, entry: VantageConfigEntry) -> bool:
    """Set up from a config entry."""
    coordinator = VantageCoordinator(hass, entry)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_async_options_updated))

    @callback
    def keep_up() -> None:
        if coordinator.last_update_success:
            entry.async_create_background_task(hass, coordinator.async_upkeep(), "vantage_pro2 upkeep")

    entry.async_on_unload(coordinator.async_add_listener(keep_up))
    keep_up()
    return True


async def _async_options_updated(hass: HomeAssistant, entry: VantageConfigEntry) -> None:
    coordinator = entry.runtime_data
    if coordinator.options_needing_reload(entry) != coordinator.reload_options:
        await hass.config_entries.async_reload(entry.entry_id)
    else:  # the automatic settings are read as they are used
        coordinator.async_update_listeners()


async def async_unload_entry(hass: HomeAssistant, entry: VantageConfigEntry) -> bool:
    """Unload a config entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
