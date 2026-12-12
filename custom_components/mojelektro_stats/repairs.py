"""Repair fix flow for a rejected InfluxDB token.

The InfluxDB token lives in the entry's *options*, not in its connection (the Moj Elektro
token). When the InfluxDB sink is refused (401/403) the coordinator raises a fixable repair
(``influxdb_auth_<entry_id>``) rather than Home Assistant reauth — reauth would ask for the Moj
Elektro token, the wrong one. This fix flow re-enters and validates the InfluxDB connection,
saves it back to the options and reloads the entry. Home Assistant deletes the issue when the
flow completes.

The form mirrors the config/options flow's InfluxDB steps (the stored API version decides which),
reusing their validation and field helpers so the two never drift.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from homeassistant.components.repairs import RepairsFlow, RepairsFlowResult
from homeassistant.core import HomeAssistant
import voluptuous as vol

from custom_components.mojelektro_stats import (
    _bootstrap,  # noqa: F401  # pyright: ignore[reportUnusedImport]
    config_flow,
)
from custom_components.mojelektro_stats.const import (
    CONF_INFLUXDB,
    CONF_INFLUXDB_API_VERSION,
    CONF_INFLUXDB_BUCKET,
    CONF_INFLUXDB_DATABASE,
    CONF_INFLUXDB_ORG,
    CONF_INFLUXDB_PASSWORD,
    CONF_INFLUXDB_RETENTION,
    CONF_INFLUXDB_TOKEN,
    CONF_INFLUXDB_URL,
    CONF_INFLUXDB_USERNAME,
    DEFAULT_INFLUXDB_RETENTION,
    INFLUXDB_V1,
    INFLUXDB_V2,
)
from custom_components.mojelektro_stats.coordinator import INFLUXDB_AUTH_ISSUE
from custom_components.mojelektro_stats.sinks.influxdb import (
    InfluxDBAuthError,
    InfluxDBConnectionError,
    InfluxDBDatabaseNotFound,
    InfluxDBError,
)

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigEntry


class InfluxDBAuthRepairFlow(RepairsFlow):
    """Re-enter and validate the InfluxDB connection, then save it and reload the entry."""

    def __init__(self, entry_id: str) -> None:
        self._entry_id = entry_id

    @property
    def _entry(self) -> ConfigEntry | None:
        return self.hass.config_entries.async_get_entry(self._entry_id)

    async def async_step_init(self, user_input: dict[str, str] | None = None) -> RepairsFlowResult:
        entry = self._entry
        existing: dict[str, Any] = dict(entry.options.get(CONF_INFLUXDB) or {}) if entry else {}
        if entry is None or not existing:
            # The entry or its InfluxDB config is gone (removed between raise and fix).
            return self.async_abort(reason="not_configured")
        if existing.get(CONF_INFLUXDB_API_VERSION) == INFLUXDB_V1:
            return await self.async_step_influxdb_v1()
        return await self.async_step_influxdb_v2()

    async def async_step_influxdb_v2(
        self, user_input: dict[str, str] | None = None
    ) -> RepairsFlowResult:
        """InfluxDB 2.x: org / bucket / token."""
        entry = self._entry
        if entry is None:
            return self.async_abort(reason="not_configured")
        existing: dict[str, Any] = dict(entry.options.get(CONF_INFLUXDB) or {})
        errors: dict[str, str] = {}
        if user_input is not None:
            config = {CONF_INFLUXDB_API_VERSION: INFLUXDB_V2, **user_input}
            try:
                await config_flow._validate_influxdb(self.hass, config)
            except InfluxDBAuthError:
                errors["base"] = "invalid_influx_auth"
            except InfluxDBConnectionError:
                errors["base"] = "cannot_connect_influx"
            except InfluxDBError:
                errors["base"] = "unknown_influx"
            else:
                return await self._save_and_reload(entry, config)
        # Any: this Home Assistant types async_show_form for probatio schemas, but selectors and
        # defaults want voluptuous here (as the config/options flow's InfluxDB steps do).
        schema: Any = vol.Schema(
            {
                vol.Required(CONF_INFLUXDB_URL, default=existing.get(CONF_INFLUXDB_URL, "")): str,
                vol.Required(CONF_INFLUXDB_ORG, default=existing.get(CONF_INFLUXDB_ORG, "")): str,
                vol.Required(
                    CONF_INFLUXDB_BUCKET, default=existing.get(CONF_INFLUXDB_BUCKET, "")
                ): str,
                vol.Required(CONF_INFLUXDB_TOKEN, default=""): str,
            }
        )
        return self.async_show_form(step_id="influxdb_v2", data_schema=schema, errors=errors)

    async def async_step_influxdb_v1(
        self, user_input: dict[str, str] | None = None
    ) -> RepairsFlowResult:
        """InfluxDB 1.x (Home Assistant add-on): database / user / password."""
        entry = self._entry
        if entry is None:
            return self.async_abort(reason="not_configured")
        prefill = config_flow._decompose_v1(dict(entry.options.get(CONF_INFLUXDB) or {}))
        errors: dict[str, str] = {}
        if user_input is not None:
            config = config_flow._compose_v1(user_input)
            try:
                await config_flow._validate_influxdb(self.hass, config)
            except InfluxDBAuthError:
                errors["base"] = "invalid_influx_auth"
            except InfluxDBConnectionError:
                errors["base"] = "cannot_connect_influx"
            except InfluxDBDatabaseNotFound:
                errors[CONF_INFLUXDB_DATABASE] = "unknown_database"
            except InfluxDBError:
                errors["base"] = "unknown_influx"
            else:
                return await self._save_and_reload(entry, config)
        schema: Any = vol.Schema(
            {
                vol.Required(CONF_INFLUXDB_URL, default=prefill.get(CONF_INFLUXDB_URL, "")): str,
                vol.Required(
                    CONF_INFLUXDB_DATABASE, default=prefill.get(CONF_INFLUXDB_DATABASE, "")
                ): str,
                vol.Optional(
                    CONF_INFLUXDB_RETENTION,
                    default=prefill.get(CONF_INFLUXDB_RETENTION) or DEFAULT_INFLUXDB_RETENTION,
                ): str,
                vol.Required(
                    CONF_INFLUXDB_USERNAME, default=prefill.get(CONF_INFLUXDB_USERNAME, "")
                ): str,
                vol.Required(CONF_INFLUXDB_PASSWORD, default=""): config_flow._PASSWORD_SELECTOR,
            }
        )
        return self.async_show_form(step_id="influxdb_v1", data_schema=schema, errors=errors)

    async def _save_and_reload(
        self, entry: ConfigEntry, config: dict[str, str]
    ) -> RepairsFlowResult:
        self.hass.config_entries.async_update_entry(
            entry, options={**entry.options, CONF_INFLUXDB: config}
        )
        await self.hass.config_entries.async_reload(entry.entry_id)
        return self.async_create_entry(data={})


def _entry_id_of(issue_id: str, data: dict[str, str | int | float | None] | None) -> str:
    """The entry the repair is for: from the issue's data, else parsed from its id."""
    if data and "entry_id" in data:
        return str(data["entry_id"])
    return issue_id.removeprefix(f"{INFLUXDB_AUTH_ISSUE}_")


async def async_create_fix_flow(
    hass: HomeAssistant,
    issue_id: str,
    data: dict[str, str | int | float | None] | None,
) -> RepairsFlow:
    """Create the fix flow for an ``influxdb_auth`` repair."""
    return InfluxDBAuthRepairFlow(_entry_id_of(issue_id, data))
