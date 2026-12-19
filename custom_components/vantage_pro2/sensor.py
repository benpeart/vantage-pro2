"""Sensors for the Davis Vantage Pro2 integration."""

from __future__ import annotations

from dataclasses import dataclass

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import (
    CONF_NAME,
    DEGREE,
    PERCENTAGE,
    UnitOfElectricPotential,
    UnitOfLength,
    UnitOfPressure,
    UnitOfSpeed,
    UnitOfTemperature,
    UnitOfVolumetricFlux,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity import EntityCategory
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DEFAULT_NAME, DOMAIN
from .coordinator import VantageConfigEntry, VantageCoordinator

TEMP = UnitOfTemperature.FAHRENHEIT
SPEED = UnitOfSpeed.MILES_PER_HOUR
PRESSURE = UnitOfPressure.INHG
INCHES = UnitOfLength.INCHES
MEASURE = SensorStateClass.MEASUREMENT


@dataclass(frozen=True, kw_only=True)
class VantageSensorDescription(SensorEntityDescription):
    """Sensor description; `optional` sensors are only created if the console reports data
    for them at setup (e.g. UV/solar need the optional sensors installed)."""

    optional: bool = False
    # Leaf wetness reads 0 on an unconnected channel, so only create it once it is above 0.
    create_if_nonzero: bool = False


def _temp(key: str, name: str, **kw) -> VantageSensorDescription:
    return VantageSensorDescription(
        key=key,
        name=name,
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=TEMP,
        state_class=MEASURE,
        suggested_display_precision=1,
        **kw,
    )


def _humidity(key: str, name: str, **kw) -> VantageSensorDescription:
    return VantageSensorDescription(
        key=key,
        name=name,
        device_class=SensorDeviceClass.HUMIDITY,
        native_unit_of_measurement=PERCENTAGE,
        state_class=MEASURE,
        **kw,
    )


def _wind(key: str, name: str, **kw) -> VantageSensorDescription:
    return VantageSensorDescription(
        key=key,
        name=name,
        device_class=SensorDeviceClass.WIND_SPEED,
        native_unit_of_measurement=SPEED,
        state_class=MEASURE,
        suggested_display_precision=1,
        **kw,
    )


def _pressure(key: str, name: str, **kw) -> VantageSensorDescription:
    return VantageSensorDescription(
        key=key,
        name=name,
        device_class=SensorDeviceClass.ATMOSPHERIC_PRESSURE,
        native_unit_of_measurement=PRESSURE,
        state_class=MEASURE,
        suggested_display_precision=2,
        **kw,
    )


def _rain(key: str, name: str, total: bool = False) -> VantageSensorDescription:
    return VantageSensorDescription(
        key=key,
        name=name,
        device_class=SensorDeviceClass.PRECIPITATION,
        native_unit_of_measurement=INCHES,
        state_class=SensorStateClass.TOTAL_INCREASING if total else MEASURE,
        suggested_display_precision=2,
    )


def _degrees(key: str, name: str) -> VantageSensorDescription:
    return VantageSensorDescription(
        key=key,
        name=name,
        native_unit_of_measurement=DEGREE,
        state_class=MEASURE,
        icon="mdi:compass-outline",
    )


SENSORS: tuple[VantageSensorDescription, ...] = (
    _temp("outside_temp", "Outside temperature"),
    _humidity("outside_humidity", "Outside humidity"),
    _temp("inside_temp", "Inside temperature"),
    _humidity("inside_humidity", "Inside humidity"),
    _temp("dew_point", "Dew point"),
    _temp("heat_index", "Heat index"),
    _temp("wind_chill", "Wind chill"),
    _temp("thsw", "THSW index", optional=True),
    _wind("wind_speed", "Wind speed"),
    _wind("wind_avg_2min", "Wind speed (2 min average)"),
    _wind("wind_avg_10min", "Wind speed (10 min average)"),
    _wind("wind_gust_10min", "Wind gust (10 min)"),
    _degrees("wind_dir", "Wind direction"),
    _degrees("wind_gust_dir", "Wind gust direction"),
    _pressure("barometer", "Barometric pressure"),
    _pressure("altimeter", "Altimeter setting"),
    _pressure("abs_pressure", "Absolute pressure", entity_registry_enabled_default=False),
    VantageSensorDescription(
        key="bar_trend_text", name="Pressure trend", icon="mdi:trending-up"
    ),
    VantageSensorDescription(
        key="rain_rate",
        name="Rain rate",
        device_class=SensorDeviceClass.PRECIPITATION_INTENSITY,
        native_unit_of_measurement=UnitOfVolumetricFlux.INCHES_PER_HOUR,
        state_class=MEASURE,
        suggested_display_precision=2,
    ),
    _rain("rain_15min", "Rain (15 min)"),
    _rain("rain_1h", "Rain (1 hour)"),
    _rain("rain_24h", "Rain (24 hours)"),
    _rain("rain_day", "Rain today", total=True),
    _rain("storm_rain_in", "Storm rain"),
    _rain("rain_month", "Rain this month", total=True),
    _rain("rain_year", "Rain this year", total=True),
    VantageSensorDescription(
        key="day_et_in",
        name="Evapotranspiration today",
        native_unit_of_measurement=INCHES,
        state_class=MEASURE,
        suggested_display_precision=3,
        icon="mdi:water-percent",
        optional=True,
    ),
    VantageSensorDescription(
        key="uv_index",
        name="UV index",
        native_unit_of_measurement="UV index",
        state_class=MEASURE,
        icon="mdi:sun-wireless",
        optional=True,
    ),
    VantageSensorDescription(
        key="solar_radiation",
        name="Solar radiation",
        device_class=SensorDeviceClass.IRRADIANCE,
        native_unit_of_measurement="W/m²",
        state_class=MEASURE,
        optional=True,
    ),
    VantageSensorDescription(key="forecast_text", name="Console forecast", icon="mdi:weather-partly-cloudy"),
    VantageSensorDescription(
        key="sunrise", name="Sunrise", device_class=SensorDeviceClass.TIMESTAMP
    ),
    VantageSensorDescription(
        key="sunset", name="Sunset", device_class=SensorDeviceClass.TIMESTAMP
    ),
    VantageSensorDescription(
        key="console_battery_v",
        name="Console battery",
        device_class=SensorDeviceClass.VOLTAGE,
        native_unit_of_measurement=UnitOfElectricPotential.VOLT,
        state_class=MEASURE,
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
)


def _extra_sensors() -> tuple[VantageSensorDescription, ...]:
    """Extra-sensor channels. Only created if the console reports data for them."""
    out: list[VantageSensorDescription] = []
    for i in range(1, 8):
        out.append(_temp(f"extra_temp_{i}", f"Extra temperature {i}", optional=True))
    for i in range(1, 3):
        out.append(_humidity(f"extra_humidity_{i}", f"Extra humidity {i}", optional=True))
    for i in range(1, 5):
        out.append(_temp(f"soil_temp_{i}", f"Soil temperature {i}", optional=True))
        out.append(_temp(f"leaf_temp_{i}", f"Leaf temperature {i}", optional=True))
        out.append(
            VantageSensorDescription(
                key=f"soil_moisture_{i}",
                name=f"Soil moisture tension {i}",
                native_unit_of_measurement=UnitOfPressure.CBAR,
                state_class=MEASURE,
                icon="mdi:water-percent",
                optional=True,
            )
        )
        out.append(
            VantageSensorDescription(
                key=f"leaf_wetness_{i}",
                name=f"Leaf wetness {i}",
                state_class=MEASURE,
                icon="mdi:leaf",
                optional=True,
                create_if_nonzero=True,
            )
        )
    return tuple(out)


ALL_SENSORS = SENSORS + _extra_sensors()


def device_info(coordinator: VantageCoordinator) -> DeviceInfo:
    return DeviceInfo(
        identifiers={(DOMAIN, coordinator.config_entry.entry_id)},
        name=coordinator.config_entry.data.get(CONF_NAME, DEFAULT_NAME),
        manufacturer="Davis Instruments",
        model="Vantage Pro2",
        sw_version=coordinator.firmware,
        configuration_url=f"http://{coordinator.host}/",
    )


async def async_setup_entry(
    hass: HomeAssistant,
    entry: VantageConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    coordinator = entry.runtime_data

    def wanted(desc: VantageSensorDescription) -> bool:
        if not desc.optional:
            return True
        value = coordinator.data.get(desc.key)
        if value is None:
            return False
        return bool(value) if desc.create_if_nonzero else True

    async_add_entities(VantageSensor(coordinator, desc) for desc in ALL_SENSORS if wanted(desc))


class VantageSensor(CoordinatorEntity[VantageCoordinator], SensorEntity):
    """A single value from the console."""

    _attr_has_entity_name = True
    entity_description: VantageSensorDescription

    def __init__(
        self, coordinator: VantageCoordinator, description: VantageSensorDescription
    ) -> None:
        super().__init__(coordinator)
        self.entity_description = description
        self._attr_unique_id = f"{coordinator.config_entry.entry_id}_{description.key}"
        self._attr_device_info = device_info(coordinator)

    @property
    def native_value(self):
        return self.coordinator.data.get(self.entity_description.key)
