"""Data coordinator for the Davis Vantage Pro2 integration."""

from __future__ import annotations

import asyncio
from datetime import datetime, time, timedelta
import logging
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_HOST, CONF_PORT
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .const import (
    CONF_AUTO_LOCATION,
    CONF_AUTO_TIME,
    CONF_DST_MODE,
    CONF_RAIN_COLLECTOR,
    CONF_SCAN_INTERVAL,
    DEFAULT_RAIN_COLLECTOR,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    MIN_SCAN_INTERVAL,
    RAIN_COLLECTORS,
)
from .protocol import VantageError, async_configure, async_fetch
from .settings import DST_AUTOMATIC, plan_upkeep

_LOGGER = logging.getLogger(__name__)

RETRY_DELAY = 2  # seconds; the logger drops a read now and then
MAX_STALE_POLLS = 10  # how long to keep highs/lows etc. the console stops sending
SETTINGS_EVERY = 10  # polls between re-reads of the settings, which can change at the console
UPKEEP_RETRY = timedelta(minutes=10)  # before repeating an automatic change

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
        self._polls = 0
        self._lock = asyncio.Lock()  # the logger takes one connection at a time
        self._upkeep_done: dict[str, datetime] = {}
        self.console_light = False
        self.clock_drift: float | None = None  # seconds, from the latest poll
        # Options that need the integration reloaded when they change.
        self.reload_options = self.options_needing_reload(entry)

    @staticmethod
    def options_needing_reload(entry: VantageConfigEntry) -> tuple:
        return (entry.options.get(CONF_RAIN_COLLECTOR), entry.options.get(CONF_SCAN_INTERVAL))

    @property
    def auto_time(self) -> bool:
        return self.config_entry.options.get(CONF_AUTO_TIME, True)

    @property
    def auto_location(self) -> bool:
        return self.config_entry.options.get(CONF_AUTO_LOCATION, True)

    @property
    def dst_mode(self) -> str:
        return self.config_entry.options.get(CONF_DST_MODE, DST_AUTOMATIC)

    def set_option(self, key: str, value: Any) -> None:
        self._upkeep_done.clear()  # act on the new choice at once
        self.hass.config_entries.async_update_entry(
            self.config_entry, options={**self.config_entry.options, key: value}
        )

    async def async_configure(self, **kwargs: Any) -> None:
        """Change console settings and read them back."""
        try:
            async with self._lock:
                await async_configure(self.host, self.port, **kwargs)
        except VantageError as err:
            raise HomeAssistantError(f"Could not change the console: {err}") from err
        finally:
            self._last.pop("archive_interval", None)  # read the settings again
        await self.async_refresh()  # at once, so the new value shows

    async def async_upkeep(self) -> None:
        """Bring the console's clock and location in line with Home Assistant."""
        now = dt_util.now()
        config = self.hass.config
        plan = plan_upkeep(
            self.data,
            now,
            clock_drift=self.clock_drift,
            auto_time=self.auto_time,
            dst_mode=self.dst_mode,
            auto_location=self.auto_location,
            home=(config.latitude, config.longitude, config.elevation),
        )
        plan = {k: v for k, v in plan.items() if now - self._upkeep_done.get(k, now - UPKEEP_RETRY) >= UPKEEP_RETRY}
        if not plan:
            return
        self._upkeep_done |= dict.fromkeys(plan, now)
        set_clock = plan.pop("clock", False)
        elevation = plan.pop("elevation_ft", None)
        _LOGGER.info("Updating the console: %s", ", ".join([*plan, *(["clock"] if set_clock else []),
                                                             *(["elevation"] if elevation is not None else [])]))
        try:
            await self.async_configure(
                changes=plan,
                elevation_ft=elevation,
                clock=(lambda: dt_util.now().replace(tzinfo=None)) if set_clock else None,
            )
        except HomeAssistantError as err:
            _LOGGER.warning("%s", err)

    async def _fetch(self) -> dict[str, Any]:
        self._polls += 1
        async with self._lock:
            return await async_fetch(
                self.host,
                self.port,
                with_version=self.firmware is None,
                with_extras=True,
                with_settings="archive_interval" not in self._last or self._polls % SETTINGS_EVERY == 0,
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
        clock = raw.get("console_clock")
        self.clock_drift = (
            None if clock is None else (clock - dt_util.now().replace(tzinfo=None)).total_seconds()
        )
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
