"""Diagnostics for the Davis Vantage Pro2 integration."""

from __future__ import annotations

from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.const import CONF_HOST
from homeassistant.core import HomeAssistant

from .coordinator import VantageConfigEntry

TO_REDACT = {CONF_HOST, "latitude", "longitude", "elevation_ft"}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: VantageConfigEntry
) -> dict[str, Any]:
    coordinator = entry.runtime_data
    return {
        "entry": async_redact_data(dict(entry.data), TO_REDACT),
        "options": dict(entry.options),
        "firmware": coordinator.firmware,
        "last_update_success": coordinator.last_update_success,
        "data": async_redact_data(
            {k: (v.isoformat() if hasattr(v, "isoformat") else v) for k, v in (coordinator.data or {}).items()},
            TO_REDACT,
        ),
    }
