"""Data coordinator for the Davis Vantage Pro2 integration."""

from __future__ import annotations

import asyncio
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

RETRY_DELAY = 2  # seconds; the logger drops a read now and then
MAX_STALE_POLLS = 10  # how long to keep highs/lows etc. the console stops sending

type VantageConfigEntry = ConfigEntry[VantageCoordinator]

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
        self._last: dict[str, Any] = {}  # raw values from earlier polls
        self._stale_polls = 0

    async def _fetch(self) -> dict[str, Any]:
        return await async_fetch(
            self.host,
            self.port,
            with_version=self.firmware is None,
            with_extras=True,
            with_settings="archive_interval" not in self._last,
            archive_interval=self._last.get("archive_interval"),
            last_next_record=self._last.get("archive_next_record"),
        )

    async def _async_update_data(self) -> dict[str, Any]:
        try:
            try:
                raw = await self._fetch()
            except VantageError as err:
                _LOGGER.debug("Read failed, retrying: %s", err)
                await asyncio.sleep(RETRY_DELAY)
                raw = await self._fetch()
        except VantageError as err:
            raise UpdateFailed(str(err)) from err

        if (firmware := raw.pop("firmware", None)) is not None:
            self.firmware = firmware
        if "archive_time_stamp" in raw:
            raw["archive_next_record"] = raw["next_record"]

        # Values read less often, or missed this time, carry over from earlier polls.
        self._stale_polls = self._stale_polls + 1 if raw.pop("failed_command", None) else 0
        if self._stale_polls > MAX_STALE_POLLS:
            self._last = {}
        self._last |= raw

        data: dict[str, Any] = {}
        for key, value in self._last.items():
            if key.endswith("_clicks"):
                data[key.removesuffix("_clicks")] = (
                    None if value is None else round(value * self.click_in, 3)
                )
            elif key.endswith("_time") or key in ("sunrise", "sunset"):
                data[key] = _hhmm_to_datetime(value)
            elif isinstance(value, datetime):
                data[key] = value.replace(tzinfo=dt_util.get_default_time_zone())
            else:
                data[key] = value
        return data
