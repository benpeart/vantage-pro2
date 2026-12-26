"""Sensors for the Davis Vantage Pro2 integration."""

from __future__ import annotations

from dataclasses import dataclass, replace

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
    UnitOfTime,
    UnitOfVolumetricFlux,
)
from homeassistant.core import HomeAssistant, callback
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
    """Sensor description; `optional` sensors are only created once the console reports
    data for them (e.g. UV/solar need the optional sensors installed)."""

    optional: bool = False
    # Leaf wetness reads 0 on an unconnected channel, so only create it once it is above 0.
    create_if_nonzero: bool = False
    # Another value that must be present for an optional sensor, e.g. the current
    # reading behind a high or low.
    parent: str | None = None
    # Value holding when this high or low happened, shown as the `time` attribute.
    time_key: str | None = None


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


def _degrees(key: str, name: str, **kw) -> VantageSensorDescription:
    return VantageSensorDescription(
        key=key,
        name=name,
        native_unit_of_measurement=DEGREE,
        # A circular mean, so 350 and 10 degrees average to north and not south.
        state_class=SensorStateClass.MEASUREMENT_ANGLE,
        icon="mdi:compass-outline",
        **kw,
    )


def _rain_rate(key: str, name: str, **kw) -> VantageSensorDescription:
    return VantageSensorDescription(
        key=key,
        name=name,
        device_class=SensorDeviceClass.PRECIPITATION_INTENSITY,
        native_unit_of_measurement=UnitOfVolumetricFlux.INCHES_PER_HOUR,
        state_class=MEASURE,
        suggested_display_precision=2,
        **kw,
    )


def _inches(key: str, name: str, **kw) -> VantageSensorDescription:
    return VantageSensorDescription(
        key=key,
        name=name,
        native_unit_of_measurement=INCHES,
        state_class=MEASURE,
        suggested_display_precision=3,
        icon="mdi:water-percent",
        **kw,
    )


def _uv(key: str, name: str, **kw) -> VantageSensorDescription:
    return VantageSensorDescription(
        key=key,
        name=name,
        native_unit_of_measurement="UV index",
        state_class=MEASURE,
        icon="mdi:sun-wireless",
        **kw,
    )


def _solar(key: str, name: str, **kw) -> VantageSensorDescription:
    return VantageSensorDescription(
        key=key,
        name=name,
        device_class=SensorDeviceClass.IRRADIANCE,
        native_unit_of_measurement="W/m²",
        state_class=MEASURE,
        **kw,
    )


def _soil_moisture(key: str, name: str, **kw) -> VantageSensorDescription:
    return VantageSensorDescription(
        key=key,
        name=name,
        native_unit_of_measurement=UnitOfPressure.CBAR,
        state_class=MEASURE,
        icon="mdi:water-percent",
        **kw,
    )


def _leaf_wetness(key: str, name: str, **kw) -> VantageSensorDescription:
    return VantageSensorDescription(
        key=key, name=name, state_class=MEASURE, icon="mdi:leaf", **kw
    )


def _diag(key: str, name: str, **kw) -> VantageSensorDescription:
    return VantageSensorDescription(
        key=key, name=name, entity_category=EntityCategory.DIAGNOSTIC, **kw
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
    _rain_rate("rain_rate", "Rain rate"),
    _rain("rain_15min", "Rain (15 min)"),
    _rain("rain_1h", "Rain (1 hour)"),
    _rain("rain_24h", "Rain (24 hours)"),
    _rain("rain_day", "Rain today", total=True),
    _rain("storm_rain_in", "Storm rain"),
    _rain("rain_month", "Rain this month", total=True),
    _rain("rain_year", "Rain this year", total=True),
    VantageSensorDescription(
        key="storm_start", name="Storm start date", device_class=SensorDeviceClass.DATE
    ),
    # The console needs a solar sensor to work out evapotranspiration; without one it
    # sends 0.00 rather than "no data".
    _inches("day_et_in", "Evapotranspiration today", optional=True, parent="solar_radiation"),
    _inches("month_et_in", "Evapotranspiration this month", optional=True, parent="solar_radiation"),
    _inches("year_et_in", "Evapotranspiration this year", optional=True, parent="solar_radiation"),
    _uv("uv_index", "UV index", optional=True),
    _solar("solar_radiation", "Solar radiation", optional=True),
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
    for i in range(1, 8):
        out.append(_humidity(f"extra_humidity_{i}", f"Extra humidity {i}", optional=True))
    for i in range(1, 5):
        out.append(_temp(f"soil_temp_{i}", f"Soil temperature {i}", optional=True))
        out.append(_temp(f"leaf_temp_{i}", f"Leaf temperature {i}", optional=True))
        out.append(_soil_moisture(f"soil_moisture_{i}", f"Soil moisture tension {i}", optional=True))
        out.append(
            _leaf_wetness(
                f"leaf_wetness_{i}", f"Leaf wetness {i}", optional=True, create_if_nonzero=True
            )
        )
    return tuple(out)


_PERIODS = {"day": "today", "month": "this month", "year": "this year"}


def _extremes() -> tuple[VantageSensorDescription, ...]:
    """Highs and lows kept by the console. Today's are enabled; month and year are not."""
    hi_lo = (("hi", "high"), ("lo", "low"))
    hi, lo = hi_lo[:1], hi_lo[1:]
    metrics = [
        # key, name, factory, which extremes, key of the current reading, optional hardware
        ("outside_temp", "Outside temperature", _temp, hi_lo),
        ("outside_humidity", "Outside humidity", _humidity, hi_lo),
        ("inside_temp", "Inside temperature", _temp, hi_lo),
        ("inside_humidity", "Inside humidity", _humidity, hi_lo),
        ("dew_point", "Dew point", _temp, hi_lo),
        ("heat_index", "Heat index", _temp, hi),
        ("wind_chill", "Wind chill", _temp, lo),
        ("thsw", "THSW index", _temp, hi),
        ("wind_speed", "Wind speed", _wind, hi),
        ("barometer", "Barometric pressure", _pressure, hi_lo),
        ("rain_rate", "Rain rate", _rain_rate, hi),
        ("uv_index", "UV index", _uv, hi),
        ("solar_radiation", "Solar radiation", _solar, hi),
    ]
    metrics += [(f"extra_temp_{i}", f"Extra temperature {i}", _temp, hi_lo) for i in range(1, 8)]
    metrics += [(f"extra_humidity_{i}", f"Extra humidity {i}", _humidity, hi_lo) for i in range(1, 8)]
    for i in range(1, 5):
        metrics += [
            (f"soil_temp_{i}", f"Soil temperature {i}", _temp, hi_lo),
            (f"leaf_temp_{i}", f"Leaf temperature {i}", _temp, hi_lo),
            (f"soil_moisture_{i}", f"Soil moisture tension {i}", _soil_moisture, hi_lo),
            (f"leaf_wetness_{i}", f"Leaf wetness {i}", _leaf_wetness, hi_lo),
        ]

    out: list[VantageSensorDescription] = []
    for metric, name, factory, kinds in metrics:
        for period, when in _PERIODS.items():
            for short, word in kinds:
                key = f"{metric}_{short}_{period}"
                desc = factory(
                    key,
                    f"{name} {word} {when}",
                    optional=True,
                    parent=metric,
                    create_if_nonzero=metric.startswith("leaf_wetness"),
                    time_key=f"{key}_time" if period == "day" else None,
                    entity_registry_enabled_default=period == "day",
                )
                out.append(replace(desc, state_class=None))
    desc = _rain_rate(
        "rain_rate_hi_hour", "Rain rate high this hour", optional=True, parent="rain_rate"
    )
    out.append(replace(desc, state_class=None))
    return tuple(out)


def _archive_sensors() -> tuple[VantageSensorDescription, ...]:
    """Values from the newest archive record (one per archive interval)."""

    def a(factory, key: str, name: str, enabled: bool = False, parent: str = "archive_time_stamp"):
        return factory(
            f"archive_{key}",
            f"{name} (archive)",
            optional=True,
            parent=parent,
            entity_registry_enabled_default=enabled,
        )

    def rain(key: str, name: str, **kw) -> VantageSensorDescription:
        return replace(_rain(key, name), **kw)

    return (
        a(_temp, "outside_temp", "Outside temperature average", True),
        a(_temp, "outside_temp_hi", "Outside temperature high"),
        a(_temp, "outside_temp_lo", "Outside temperature low"),
        a(_temp, "inside_temp", "Inside temperature average"),
        a(_humidity, "outside_humidity", "Outside humidity"),
        a(_humidity, "inside_humidity", "Inside humidity"),
        a(_pressure, "barometer", "Barometric pressure"),
        a(rain, "rain", "Rain", True),
        a(_rain_rate, "rain_rate_hi", "Rain rate high"),
        a(_wind, "wind_avg", "Wind speed average", True),
        a(_wind, "wind_hi", "Wind speed high", True),
        a(_degrees, "wind_hi_dir", "Wind direction of high speed", True),
        a(_degrees, "wind_prevailing_dir", "Wind direction prevailing", True),
        a(_inches, "et_in", "Evapotranspiration", parent="solar_radiation"),
        a(_solar, "solar_radiation", "Solar radiation average", parent="solar_radiation"),
        a(_solar, "solar_radiation_hi", "Solar radiation high", parent="solar_radiation"),
        a(_uv, "uv_index", "UV index average", parent="uv_index"),
        a(_uv, "uv_index_hi", "UV index high", parent="uv_index"),
        _diag(
            "archive_wind_samples", "Wind samples (archive)", optional=True,
            parent="archive_time_stamp", state_class=MEASURE, icon="mdi:counter",
            entity_registry_enabled_default=False,
        ),
        _diag(
            "archive_time_stamp", "Last archive record", optional=True,
            device_class=SensorDeviceClass.TIMESTAMP,
        ),
    )


def _station_sensors() -> tuple[VantageSensorDescription, ...]:
    """Reception statistics, barometer calibration and console settings."""

    def counter(key: str, name: str, total: bool = True, **kw) -> VantageSensorDescription:
        return _diag(
            key, name, optional=True, icon="mdi:radio-tower",
            state_class=SensorStateClass.TOTAL_INCREASING if total else MEASURE, **kw,
        )

    off = {"entity_registry_enabled_default": False}
    return (
        counter("rx_packets", "Radio packets received today"),
        counter("rx_missed", "Radio packets missed today"),
        counter("rx_crc_errors", "Radio CRC errors today"),
        counter("rx_resyncs", "Radio resynchronisations today", **off),
        counter("rx_longest_run", "Radio longest good run today", total=False, **off),
        _diag("bar_reduction_method", "Barometer reduction method", icon="mdi:gauge"),
        replace(_pressure("bar_offset", "Barometer user offset", **off),
                entity_category=EntityCategory.DIAGNOSTIC),
        replace(_pressure("bar_calibration", "Barometer calibration", **off),
                entity_category=EntityCategory.DIAGNOSTIC),
        replace(_pressure("bar_sensor_raw", "Barometer raw reading", **off),
                entity_category=EntityCategory.DIAGNOSTIC),
        _diag(
            "console_clock", "Console clock", optional=True,
            device_class=SensorDeviceClass.TIMESTAMP, **off,
        ),
        _diag("archive_interval", "Archive interval", optional=True,
              native_unit_of_measurement=UnitOfTime.MINUTES, icon="mdi:timer-outline"),
        _diag("rain_collector_setting", "Console rain collector setting", optional=True,
              icon="mdi:weather-pouring"),
        _diag("rain_season_start_month", "Rain season start month", optional=True,
              icon="mdi:calendar-start", **off),
        _diag("latitude", "Latitude", optional=True, native_unit_of_measurement=DEGREE,
              icon="mdi:latitude", **off),
        _diag("longitude", "Longitude", optional=True, native_unit_of_measurement=DEGREE,
              icon="mdi:longitude", **off),
        _diag("elevation_ft", "Elevation", optional=True, device_class=SensorDeviceClass.DISTANCE,
              native_unit_of_measurement=UnitOfLength.FEET, **off),
    )


ALL_SENSORS = (
    SENSORS + _extra_sensors() + _extremes() + _archive_sensors() + _station_sensors()
)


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

    added: set[str] = set()

    def wanted(desc: VantageSensorDescription) -> bool:
        if not desc.optional:
            return True
        if desc.parent and desc.key not in coordinator.data:
            return False  # the console did not send this block
        value = coordinator.data.get(desc.parent or desc.key)
        if value is None:
            return False
        return bool(value) if desc.create_if_nonzero else True

    @callback
    def add_new() -> None:
        """Add sensors as data for them appears (a new transmitter, a slow first read)."""
        new = [d for d in ALL_SENSORS if d.key not in added and wanted(d)]
        if new:
            added.update(d.key for d in new)
            async_add_entities(VantageSensor(coordinator, d) for d in new)

    add_new()
    entry.async_on_unload(coordinator.async_add_listener(add_new))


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

    @property
    def extra_state_attributes(self):
        if (key := self.entity_description.time_key) is None:
            return None
        return {"time": self.coordinator.data.get(key)}
