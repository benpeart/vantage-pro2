"""Binary sensors for the Davis Vantage Pro2 integration."""

from __future__ import annotations

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity import EntityCategory
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .coordinator import VantageConfigEntry, VantageCoordinator
from .sensor import device_info


async def async_setup_entry(
    hass: HomeAssistant,
    entry: VantageConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    async_add_entities(
        [VantageTransmitterBattery(entry.runtime_data), VantageConsoleAlarm(entry.runtime_data)]
    )


class VantageTransmitterBattery(CoordinatorEntity[VantageCoordinator], BinarySensorEntity):
    """On when any transmitter reports a low battery (bit n = transmitter id n+1)."""

    _attr_has_entity_name = True
    _attr_name = "Transmitter battery"
    _attr_device_class = BinarySensorDeviceClass.BATTERY
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator: VantageCoordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.config_entry.entry_id}_tx_battery"
        self._attr_device_info = device_info(coordinator)

    @property
    def is_on(self) -> bool:
        return bool(self.coordinator.data["tx_battery_status"])

    @property
    def extra_state_attributes(self):
        status = self.coordinator.data["tx_battery_status"]
        return {"low_battery_transmitter_ids": [i + 1 for i in range(8) if status & (1 << i)]}


class VantageConsoleAlarm(CoordinatorEntity[VantageCoordinator], BinarySensorEntity):
    """On while any alarm set on the console is sounding."""

    _attr_has_entity_name = True
    _attr_name = "Console alarm"
    _attr_device_class = BinarySensorDeviceClass.PROBLEM

    def __init__(self, coordinator: VantageCoordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.config_entry.entry_id}_console_alarm"
        self._attr_device_info = device_info(coordinator)

    @property
    def is_on(self) -> bool:
        return bool(self.coordinator.data["alarms"])

    @property
    def extra_state_attributes(self):
        return {"active_alarms": self.coordinator.data["alarms"]}
