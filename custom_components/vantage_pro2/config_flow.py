"""Config flow for the Davis Vantage Pro2 integration."""

from __future__ import annotations

import logging
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.const import CONF_HOST, CONF_NAME, CONF_PORT
from homeassistant.core import callback

from .const import (
    CONF_RAIN_COLLECTOR,
    CONF_SCAN_INTERVAL,
    DEFAULT_NAME,
    DEFAULT_PORT,
    DEFAULT_RAIN_COLLECTOR,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    MAX_SCAN_INTERVAL,
    MIN_SCAN_INTERVAL,
    RAIN_COLLECTOR_LABELS,
)
from .coordinator import VantageConfigEntry
from .protocol import VantageConnectionError, VantageError, async_fetch

_LOGGER = logging.getLogger(__name__)

_PORT = vol.All(vol.Coerce(int), vol.Range(min=1, max=65535))


def _options_schema(defaults: dict[str, Any]) -> dict:
    return {
        vol.Required(
            CONF_RAIN_COLLECTOR,
            default=defaults.get(CONF_RAIN_COLLECTOR, DEFAULT_RAIN_COLLECTOR),
        ): vol.In(RAIN_COLLECTOR_LABELS),
        vol.Required(
            CONF_SCAN_INTERVAL,
            default=defaults.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL),
        ): vol.All(vol.Coerce(int), vol.Range(min=MIN_SCAN_INTERVAL, max=MAX_SCAN_INTERVAL)),
    }


def _connection_schema(defaults: dict[str, Any], with_name: bool) -> vol.Schema:
    schema: dict[Any, Any] = {}
    if with_name:
        schema[vol.Required(CONF_NAME, default=defaults.get(CONF_NAME, DEFAULT_NAME))] = str
    schema[vol.Required(CONF_HOST, default=defaults.get(CONF_HOST, vol.UNDEFINED))] = str
    schema[vol.Required(CONF_PORT, default=defaults.get(CONF_PORT, DEFAULT_PORT))] = _PORT
    return vol.Schema(schema)


async def _async_test(host: str, port: int) -> str | None:
    """Return an error code if the logger cannot be read, else None."""
    try:
        await async_fetch(host, port)
    except VantageConnectionError:
        return "cannot_connect"
    except VantageError:
        return "invalid_response"
    except Exception:  # noqa: BLE001 - never leave the user with a stack trace
        _LOGGER.exception("Unexpected error talking to %s:%s", host, port)
        return "unknown"
    return None


class VantageConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow."""

    VERSION = 1

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            host, port = user_input[CONF_HOST].strip(), user_input[CONF_PORT]
            name = user_input[CONF_NAME].strip() or DEFAULT_NAME
            await self.async_set_unique_id(f"{host}:{port}")
            self._abort_if_unique_id_configured()
            if (error := await _async_test(host, port)) is None:
                return self.async_create_entry(
                    title=f"{name} ({host})",
                    data={CONF_NAME: name, CONF_HOST: host, CONF_PORT: port},
                    options={
                        CONF_RAIN_COLLECTOR: user_input[CONF_RAIN_COLLECTOR],
                        CONF_SCAN_INTERVAL: user_input[CONF_SCAN_INTERVAL],
                    },
                )
            errors["base"] = error

        defaults = user_input or {}
        schema = _connection_schema(defaults, with_name=True).extend(_options_schema(defaults))
        return self.async_show_form(step_id="user", data_schema=schema, errors=errors)

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Change the logger's address or port without removing the integration."""
        entry = self._get_reconfigure_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            host, port = user_input[CONF_HOST].strip(), user_input[CONF_PORT]
            unique_id = f"{host}:{port}"
            if any(
                other.unique_id == unique_id and other.entry_id != entry.entry_id
                for other in self._async_current_entries(include_ignore=False)
            ):
                errors["base"] = "already_configured"
            elif (error := await _async_test(host, port)) is None:
                return self.async_update_reload_and_abort(
                    entry,
                    unique_id=unique_id,
                    title=f"{entry.data.get(CONF_NAME, DEFAULT_NAME)} ({host})",
                    data_updates={CONF_HOST: host, CONF_PORT: port},
                )
            else:
                errors["base"] = error

        defaults = user_input or {CONF_HOST: entry.data[CONF_HOST], CONF_PORT: entry.data[CONF_PORT]}
        return self.async_show_form(
            step_id="reconfigure",
            data_schema=_connection_schema(defaults, with_name=False),
            errors=errors,
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: VantageConfigEntry) -> OptionsFlow:
        return VantageOptionsFlow()


class VantageOptionsFlow(OptionsFlow):
    """Rain collector type and polling interval."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is not None:
            # Keep the choices made on the device page.
            return self.async_create_entry(data={**self.config_entry.options, **user_input})
        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(_options_schema(dict(self.config_entry.options))),
        )
