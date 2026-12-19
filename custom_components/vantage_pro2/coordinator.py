"""Data coordinator for the Davis Vantage Pro2 integration."""

from __future__ import annotations

from datetime import datetime, time, timedelta
import logging
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_HOST, CONF_PORT
from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .const import (
    CONF_RAIN_COLLECTOR,
    CONF_SCAN_INTERVAL,
    DEFAULT_RAIN_COLLECTOR,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    MIN_SCAN_INTERVAL,
    RAIN_COLLECTORS,
)
from .protocol import VantageError, async_fetch

_LOGGER = logging.getLogger(__name__)

type VantageConfigEntry = ConfigEntry[VantageCoordinator]

# (source key, output key). The click size depends on the rain collector.
_CLICK_KEYS = {
    "rain_rate_clicks": "rain_rate",
    "rain_day_clicks": "rain_day",
    "rain_month_clicks": "rain_month",
    "rain_year_clicks": "rain_year",
    "rain_15min_clicks": "rain_15min",
    "rain_1h_clicks": "rain_1h",
    "rain_24h_clicks": "rain_24h",
}


def _hhmm_to_datetime(value: int | None) -> datetime | None:
    if value is None or not 0 <= value % 100 < 60 or not 0 <= value // 100 < 24:
        return None
    return datetime.combine(
        dt_util.now().date(), time(value // 100, value % 100), dt_util.get_default_time_zone()
    )


class VantageCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Polls the logger over TCP."""

    config_entry: VantageConfigEntry

    def __init__(self, hass: HomeAssistant, entry: VantageConfigEntry) -> None:
        interval = max(
            MIN_SCAN_INTERVAL, entry.options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)
        )
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=timedelta(seconds=interval),
        )
        self.host: str = entry.data[CONF_HOST]
        self.port: int = entry.data[CONF_PORT]
        self.click_in: float = RAIN_COLLECTORS[
            entry.options.get(CONF_RAIN_COLLECTOR, DEFAULT_RAIN_COLLECTOR)
        ]
        self.firmware: str | None = None

    async def _async_update_data(self) -> dict[str, Any]:
        try:
            raw = await async_fetch(
                self.host, self.port, with_version=self.firmware is None
            )
        except VantageError as err:
            raise UpdateFailed(str(err)) from err

        if (firmware := raw.pop("firmware", None)) is not None:
            self.firmware = firmware

        data = dict(raw)
        for src, dst in _CLICK_KEYS.items():
            clicks = data.pop(src, None)
            data[dst] = None if clicks is None else round(clicks * self.click_in, 3)
        data["sunrise"] = _hhmm_to_datetime(data.get("sunrise"))
        data["sunset"] = _hhmm_to_datetime(data.get("sunset"))
        return data
