"""Numeric settings for the Davis Vantage Pro2 integration."""

from __future__ import annotations

from dataclasses import dataclass

from homeassistant.components.number import NumberEntity, NumberEntityDescription, NumberMode
from homeassistant.const import DEGREE, PERCENTAGE
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import CONF_AUTO_LOCATION, CONF_AUTO_TIME
from .coordinator import VantageConfigEntry
from .entity import VantageControl


@dataclass(frozen=True, kw_only=True)
class VantageNumberDescription(NumberEntityDescription):
    # Setting this by hand turns the matching automatic switch off.
    overrides: str | None = None


def _number(key, name, low, high, step, unit=None, overrides=None) -> VantageNumberDescription:
    return VantageNumberDescription(
        key=key, name=name, native_min_value=low, native_max_value=high, native_step=step,
        native_unit_of_measurement=unit, overrides=overrides, mode=NumberMode.BOX,
    )


# No device classes: calibrations are differences, which unit conversion would distort.
NUMBERS = (
    _number("latitude", "Station latitude", -90, 90, 0.1, DEGREE, CONF_AUTO_LOCATION),
    _number("longitude", "Station longitude", -180, 180, 0.1, DEGREE, CONF_AUTO_LOCATION),
    _number("elevation_ft", "Station elevation", -2000, 15000, 1, "ft", CONF_AUTO_LOCATION),
    _number("utc_offset", "UTC offset (standard time)", -12, 14, 0.25, "h", CONF_AUTO_TIME),
    _number("wind_dir_cal", "Wind direction correction", -359, 359, 1, DEGREE),
    _number("temp_out_cal", "Outside temperature correction", -12.8, 12.7, 0.1, "°F"),
    _number("temp_in_cal", "Inside temperature correction", -12.8, 12.7, 0.1, "°F"),
    _number("hum_out_cal", "Outside humidity correction", -50, 50, 1, PERCENTAGE),
    _number("hum_in_cal", "Inside humidity correction", -50, 50, 1, PERCENTAGE),
)


async def async_setup_entry(
    hass: HomeAssistant, entry: VantageConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    async_add_entities(VantageNumber(entry.runtime_data, d) for d in NUMBERS)


class VantageNumber(VantageControl, NumberEntity):
    entity_description: VantageNumberDescription

    def __init__(self, coordinator, description: VantageNumberDescription) -> None:
        super().__init__(coordinator, description.key, description.name)
        self.entity_description = description

    @property
    def native_value(self) -> float | None:
        if self.key == "utc_offset":
            minutes = self.coordinator.data.get("utc_offset_min")
            return None if minutes is None else minutes / 60
        return self.reading

    async def async_set_native_value(self, value: float) -> None:
        if self.entity_description.overrides:
            self.coordinator.set_option(self.entity_description.overrides, False)
        if self.key == "elevation_ft":
            await self.coordinator.async_configure(elevation_ft=round(value))
        elif self.key == "utc_offset":
            await self.coordinator.async_configure(changes={"utc_offset_min": round(value * 60)})
        else:
            await self.coordinator.async_configure(changes={self.key: value})
