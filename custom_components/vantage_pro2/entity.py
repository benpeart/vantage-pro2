"""Base class for the settings shown on the device page."""

from __future__ import annotations

from homeassistant.helpers.entity import EntityCategory
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .coordinator import VantageCoordinator
from .sensor import device_info


class VantageControl(CoordinatorEntity[VantageCoordinator]):
    """A configuration entity; ``key`` names the value in the coordinator's data."""

    _attr_has_entity_name = True
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, coordinator: VantageCoordinator, key: str, name: str) -> None:
        super().__init__(coordinator)
        self.key = key
        self._attr_name = name
        self._attr_unique_id = f"{coordinator.config_entry.entry_id}_set_{key}"
        self._attr_device_info = device_info(coordinator)

    @property
    def reading(self):
        # Not "value": number entities already have a property of that name.
        return self.coordinator.data.get(self.key)
