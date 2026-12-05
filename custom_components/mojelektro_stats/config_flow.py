"""ConfigFlow + OptionsFlow for the Moj Elektro Stats integration.

One config entry pairs one Moj Elektro token (a single "Storitev" / service
account) with exactly one merilno mesto. The API permits more than one meter
per service, but in practice each user controls one and the multi-meter UX
was more confusion than value. To track several meters, add multiple entries.

ConfigFlow:
1. `user` — token + server.
2. `add_usage_point` — identifikator; validates via `get_merilno_mesto`
   and captures `naziv`.
3. `configure_measurements` — one BooleanSelector per (reading_type, sink)
   pair so the label and toggle sit on the same row. Routing is persisted
   as `{rt_name: [sink, ...]}` lists.
4. `influxdb_config` — only if at least one reading type opts into InfluxDB.

The entry keeps the account and the meter in its data, and the routing, the daily
sync and InfluxDB in its options (settings.py).

OptionsFlow (the kit's OptionsFlowMenu): a menu of the measurement routing, the
daily sync schedule (on/off + time), the InfluxDB connection (when a reading
goes there) and a backfill, then Save: the changes are stored together and the
entry reloads. Backfill runs `coordinator.async_backfill_from(date)` in a
background task at once; results show up in the logs.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date, datetime
from functools import partial
import os
from typing import TYPE_CHECKING, Any, ClassVar, Final, cast

from homeassistant import config_entries
from homeassistant.config_entries import ConfigFlowResult
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.selector import (
    BooleanSelector,  # pyright: ignore[reportUnknownVariableType]
    DateSelector,  # pyright: ignore[reportUnknownVariableType]
    SelectOptionDict,
    Selector,
    SelectSelector,  # pyright: ignore[reportUnknownVariableType]
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,  # pyright: ignore[reportUnknownVariableType]
    TextSelectorConfig,
    TextSelectorType,
    TimeSelector,  # pyright: ignore[reportUnknownVariableType]
)
import httpx
import probatio
import voluptuous as vol

from custom_components.mojelektro_stats import (
    _bootstrap,  # noqa: F401  # pyright: ignore[reportUnusedImport]
)
from custom_components.mojelektro_stats._kit.options import SAVE, OptionsFlowMenu
from custom_components.mojelektro_stats.const import (
    CONF_BACKFILL_FROM,
    CONF_IDENTIFIKATOR,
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
    CONF_NAZIV,
    CONF_ROUTING,
    CONF_SERVER,
    CONF_SYNC_ENABLED,
    CONF_SYNC_TIME,
    CONF_TOKEN,
    CONF_USAGE_POINTS,
    DEFAULT_INFLUXDB_RETENTION,
    DEFAULT_SYNC_ENABLED,
    DEFAULT_SYNC_TIME,
    DOMAIN,
    INFLUXDB_V1,
    INFLUXDB_V2,
    SERVER_PROD,
    SERVER_TEST,
    SINK_INFLUXDB,
    SINK_OPTIONS,
)
from custom_components.mojelektro_stats.settings import split
from custom_components.mojelektro_stats.sinks.influxdb import (
    InfluxDBAuthError,
    InfluxDBConnectionError,
    InfluxDBDatabaseNotFound,
    InfluxDBError,
    probe_influxdb_connection,
)
from mojelektro_api import (
    KNOWN_READING_TYPES,
    AuthError,
    InvalidRequestError,
    MerilnoMesto,
    MojElektroClient,
    MojElektroError,
    NotFoundError,
    Server,
    TransportError,
)

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigEntry


# HA registers selector classes through a decorator that erases them to
# Selector[Unknown]; cast the constants so pyright can follow them.
# Multi-select per reading type: 0, 1, or both of "Statistics" / "InfluxDB".
# LIST mode renders the two options as checkbox-toggles below the row's label.
_SINK_SELECTOR = cast(
    Selector[Any],
    SelectSelector(
        SelectSelectorConfig(
            mode=SelectSelectorMode.LIST,
            multiple=True,
            translation_key="sink",
            options=[SelectOptionDict(value=v, label=v) for v in SINK_OPTIONS],
        )
    ),
)
_DATE_SELECTOR = cast(Selector[Any], DateSelector())
_TIME_SELECTOR = cast(Selector[Any], TimeSelector())
_BOOL_SELECTOR = cast(Selector[Any], BooleanSelector())
_PASSWORD_SELECTOR = cast(
    Selector[Any], TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))
)

# Radio toggle on the first InfluxDB step. v2 is the default (cloud / OSS 2.x);
# v1 targets the Home Assistant InfluxDB 1.8 add-on via its v2-compat API.
# Labels are set explicitly (no translation_key) so the radios always render
# readable text even if HA's translation cache is stale — and InfluxDB version
# names aren't worth translating anyway.
_INFLUXDB_VERSION_SELECTOR = cast(
    Selector[Any],
    SelectSelector(
        SelectSelectorConfig(
            mode=SelectSelectorMode.LIST,
            options=[
                SelectOptionDict(value=INFLUXDB_V2, label="InfluxDB 2.x / Cloud"),
                SelectOptionDict(value=INFLUXDB_V1, label="InfluxDB 1.x (Home Assistant add-on)"),
            ],
        )
    ),
)

# Defaults for the v1 form, matching a stock Home Assistant InfluxDB add-on.
_V1_DEFAULT_URL: Final = "http://a0d7b954-influxdb:8086"
_V1_DEFAULT_DATABASE: Final = "homeassistant"
_V1_DEFAULT_USERNAME: Final = "homeassistant"


# Environment-variable overrides for the InfluxDB defaults. Set on the HA
# container to skip re-typing connection details in dev (see docker/compose.yaml).
_ENV_INFLUXDB: Final = {
    CONF_INFLUXDB_URL: "MOJELEKTRO_INFLUXDB_URL",
    CONF_INFLUXDB_ORG: "MOJELEKTRO_INFLUXDB_ORG",
    CONF_INFLUXDB_BUCKET: "MOJELEKTRO_INFLUXDB_BUCKET",
    CONF_INFLUXDB_TOKEN: "MOJELEKTRO_INFLUXDB_TOKEN",
}


def _server_from_str(value: str) -> Server:
    return Server.TEST if value == SERVER_TEST else Server.PRODUCTION


def _compose_v1(user_input: Mapping[str, Any]) -> dict[str, str]:
    """Fold native v1 form fields into the v2 shape the sink consumes.

    token -> "username:password", bucket -> "database/retention_policy".
    org is a placeholder ("-") since InfluxDB 1.x ignores it.
    """
    database = str(user_input[CONF_INFLUXDB_DATABASE]).strip()
    retention = str(user_input.get(CONF_INFLUXDB_RETENTION) or DEFAULT_INFLUXDB_RETENTION).strip()
    username = str(user_input.get(CONF_INFLUXDB_USERNAME) or "")
    password = str(user_input.get(CONF_INFLUXDB_PASSWORD) or "")
    bucket = f"{database}/{retention}" if retention else database
    return {
        CONF_INFLUXDB_API_VERSION: INFLUXDB_V1,
        CONF_INFLUXDB_URL: str(user_input[CONF_INFLUXDB_URL]),
        CONF_INFLUXDB_ORG: "-",
        CONF_INFLUXDB_BUCKET: bucket,
        CONF_INFLUXDB_TOKEN: f"{username}:{password}",
    }


def _decompose_v1(existing: Mapping[str, Any]) -> dict[str, str]:
    """Split a stored v2-shaped v1 config back into native fields for pre-fill."""
    database, _, retention = str(existing.get(CONF_INFLUXDB_BUCKET, "")).partition("/")
    username, _, password = str(existing.get(CONF_INFLUXDB_TOKEN, "")).partition(":")
    return {
        CONF_INFLUXDB_URL: str(existing.get(CONF_INFLUXDB_URL, "")),
        CONF_INFLUXDB_DATABASE: database,
        CONF_INFLUXDB_RETENTION: retention,
        CONF_INFLUXDB_USERNAME: username,
        CONF_INFLUXDB_PASSWORD: password,
    }


async def _validate_meter(
    hass: HomeAssistant, token: str, server: Server, identifikator: str
) -> MerilnoMesto:
    """Probe the API with the user's token + identifikator and return the payload."""
    client = await hass.async_add_executor_job(partial(MojElektroClient, token, server=server))
    async with client:
        return await client.get_merilno_mesto(identifikator)


async def _check_token(
    hass: HomeAssistant, token: str, server_name: str, usage_points: list[Mapping[str, Any]]
) -> tuple[dict[str, str], dict[str, str]]:
    """Errors (and their placeholders) of a new token: it must still see every configured
    meter, so a token of another account is refused. Without meters there is nothing to ask."""
    server = _server_from_str(server_name)
    for point in usage_points:
        identifikator = str(point[CONF_IDENTIFIKATOR])
        try:
            await _validate_meter(hass, token, server, identifikator)
        except AuthError:
            return {"base": "invalid_auth"}, {}
        except NotFoundError:
            return {"base": "wrong_account"}, {"identifikator": identifikator}
        except TransportError:
            return {"base": "cannot_connect"}, {}
        except MojElektroError:
            return {"base": "unknown"}, {}
    return {}, {}


def _extract_naziv(payload: MerilnoMesto) -> str:
    return str(payload.get("naziv") or "")


def _routing_uses_influxdb(usage_points: list[Mapping[str, Any]]) -> bool:
    return any(
        SINK_INFLUXDB in sinks for up in usage_points for sinks in up.get(CONF_ROUTING, {}).values()
    )


def _routing_schema(existing: Mapping[str, list[str]] | None = None) -> vol.Schema:
    existing = existing or {}
    return vol.Schema(
        {
            vol.Required(rt.name, default=existing.get(rt.name, [])): _SINK_SELECTOR
            for rt in KNOWN_READING_TYPES
        }
    )


class _FlowStepsMixin:
    _data: dict[str, Any]
    _pending_point: dict[str, Any]
    _editing_index: int | None
    influxdb_point_count: int | None

    if TYPE_CHECKING:
        hass: HomeAssistant

        def async_show_form(self, **kwargs: Any) -> ConfigFlowResult: ...
        def async_create_entry(self, **kwargs: Any) -> ConfigFlowResult: ...

    async def _after_configure_point(self) -> ConfigFlowResult:
        raise NotImplementedError

    def _store(self) -> dict[str, Any]:
        """Where the InfluxDB steps read and write `influxdb`."""
        return self._data

    async def async_step_add_usage_point(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            server = _server_from_str(self._data[CONF_SERVER])
            try:
                payload = await _validate_meter(
                    self.hass,
                    self._data[CONF_TOKEN],
                    server,
                    user_input[CONF_IDENTIFIKATOR],
                )
            except AuthError:
                errors["base"] = "invalid_auth"
            except NotFoundError:
                errors[CONF_IDENTIFIKATOR] = "unknown_meter"
            except TransportError:
                errors["base"] = "cannot_connect"
            except InvalidRequestError:
                errors["base"] = "invalid_input"
            except MojElektroError:
                errors["base"] = "unknown"
            else:
                self._editing_index = None
                self._pending_point = {
                    CONF_IDENTIFIKATOR: user_input[CONF_IDENTIFIKATOR],
                    CONF_NAZIV: _extract_naziv(payload),
                    CONF_ROUTING: {},
                }
                return await self.async_step_configure_measurements()
        return self.async_show_form(
            step_id="add_usage_point",
            data_schema=vol.Schema({vol.Required(CONF_IDENTIFIKATOR): str}),
            errors=errors,
        )

    async def async_step_configure_measurements(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        rt_names = [rt.name for rt in KNOWN_READING_TYPES]
        if user_input is not None:
            self._pending_point[CONF_ROUTING] = {
                name: list(user_input.get(name) or []) for name in rt_names
            }
            if self._editing_index is not None:
                self._data[CONF_USAGE_POINTS][self._editing_index] = self._pending_point
            else:
                self._data[CONF_USAGE_POINTS].append(self._pending_point)
            self._pending_point = {}
            self._editing_index = None
            return await self._after_configure_point()
        existing = cast("Mapping[str, list[str]]", self._pending_point.get(CONF_ROUTING, {}))
        return self.async_show_form(
            step_id="configure_measurements",
            data_schema=_routing_schema(existing),
            description_placeholders={
                CONF_IDENTIFIKATOR: self._pending_point.get(CONF_IDENTIFIKATOR, ""),
                CONF_NAZIV: self._pending_point.get(CONF_NAZIV, ""),
            },
        )

    async def async_step_influxdb_version(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Pick the InfluxDB API version, then branch to the matching form."""
        if user_input is not None:
            if user_input[CONF_INFLUXDB_API_VERSION] == INFLUXDB_V1:
                return await self.async_step_influxdb_config_v1()
            return await self.async_step_influxdb_config()
        existing = cast("Mapping[str, Any]", self._store().get(CONF_INFLUXDB) or {})
        default = existing.get(CONF_INFLUXDB_API_VERSION, INFLUXDB_V2)
        return self.async_show_form(
            step_id="influxdb_version",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        CONF_INFLUXDB_API_VERSION, default=default
                    ): _INFLUXDB_VERSION_SELECTOR,
                }
            ),
        )

    async def async_step_influxdb_config(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """InfluxDB 2.x form: org / bucket / token."""
        existing = cast("Mapping[str, Any]", self._store().get(CONF_INFLUXDB) or {})
        if not existing:
            # Look for defaults in this priority order:
            #   1. HA's built-in InfluxDB integration (any v2 ConfigEntry)
            #   2. Environment variables on the HA process (set in
            #      docker/compose.yaml for the dev stack)
            # That way users who already configured one don't re-type, and
            # the dev container starts with the form pre-filled.
            shared = _read_ha_influxdb_entry(self.hass) or _read_env_influxdb()
            if shared is not None:
                existing = shared
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                count = await _validate_influxdb(self.hass, user_input)
            except InfluxDBAuthError:
                errors["base"] = "invalid_influx_auth"
            except InfluxDBConnectionError:
                errors["base"] = "cannot_connect_influx"
            except InfluxDBError:
                errors["base"] = "unknown_influx"
            else:
                self._store()[CONF_INFLUXDB] = {
                    CONF_INFLUXDB_API_VERSION: INFLUXDB_V2,
                    **user_input,
                }
                self.influxdb_point_count = count
                return await self._async_finish()
        return self.async_show_form(
            step_id="influxdb_config",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        CONF_INFLUXDB_URL,
                        default=existing.get(CONF_INFLUXDB_URL, "http://influxdb:8086"),
                    ): str,
                    vol.Required(
                        CONF_INFLUXDB_ORG,
                        default=existing.get(CONF_INFLUXDB_ORG, "home"),
                    ): str,
                    vol.Required(
                        CONF_INFLUXDB_BUCKET,
                        default=existing.get(CONF_INFLUXDB_BUCKET, "elektro"),
                    ): str,
                    vol.Required(
                        CONF_INFLUXDB_TOKEN,
                        default=existing.get(CONF_INFLUXDB_TOKEN, ""),
                    ): str,
                }
            ),
            errors=errors,
        )

    async def async_step_influxdb_config_v1(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """InfluxDB 1.x form (HA InfluxDB add-on): database / user / password.

        Fields are composed into the v2 shape the sink speaks, so nothing
        downstream needs to know which version the user picked.
        """
        existing = cast("Mapping[str, Any]", self._store().get(CONF_INFLUXDB) or {})
        prefill = (
            _decompose_v1(existing)
            if existing.get(CONF_INFLUXDB_API_VERSION) == INFLUXDB_V1
            else {}
        )
        errors: dict[str, str] = {}
        if user_input is not None:
            composed = _compose_v1(user_input)
            try:
                count = await _validate_influxdb(self.hass, composed)
            except InfluxDBAuthError:
                errors["base"] = "invalid_influx_auth"
            except InfluxDBConnectionError:
                errors["base"] = "cannot_connect_influx"
            except InfluxDBDatabaseNotFound:
                errors[CONF_INFLUXDB_DATABASE] = "unknown_database"
            except InfluxDBError:
                errors["base"] = "unknown_influx"
            else:
                self._store()[CONF_INFLUXDB] = composed
                self.influxdb_point_count = count
                return await self._async_finish()
        return self.async_show_form(
            step_id="influxdb_config_v1",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        CONF_INFLUXDB_URL,
                        default=prefill.get(CONF_INFLUXDB_URL) or _V1_DEFAULT_URL,
                    ): str,
                    vol.Required(
                        CONF_INFLUXDB_DATABASE,
                        default=prefill.get(CONF_INFLUXDB_DATABASE) or _V1_DEFAULT_DATABASE,
                    ): str,
                    vol.Optional(
                        CONF_INFLUXDB_RETENTION,
                        default=prefill.get(CONF_INFLUXDB_RETENTION) or DEFAULT_INFLUXDB_RETENTION,
                    ): str,
                    vol.Required(
                        CONF_INFLUXDB_USERNAME,
                        default=prefill.get(CONF_INFLUXDB_USERNAME) or _V1_DEFAULT_USERNAME,
                    ): str,
                    vol.Required(
                        CONF_INFLUXDB_PASSWORD,
                        default=prefill.get(CONF_INFLUXDB_PASSWORD) or "",
                    ): _PASSWORD_SELECTOR,
                }
            ),
            errors=errors,
        )

    async def _async_finish(self) -> ConfigFlowResult:
        raise NotImplementedError


def _create_entry_result(
    flow: _FlowStepsMixin,
    *,
    title: str,
    data: Mapping[str, Any],
    options: Mapping[str, Any] | None = None,
) -> ConfigFlowResult:
    count = flow.influxdb_point_count
    flow.influxdb_point_count = None
    kwargs: dict[str, Any] = {"title": title, "data": data}
    if options is not None:
        kwargs["options"] = options
    if count is not None:
        kwargs["description"] = "influxdb_verified"
        kwargs["description_placeholders"] = {"count": str(count)}
    return flow.async_create_entry(**kwargs)


class MojElektroConfigFlow(_FlowStepsMixin, config_entries.ConfigFlow, domain=DOMAIN):
    # v2: per-reading-type routing is a list of sink names ({rt: [sink, ...]}).
    # v3: the routing, the daily sync and InfluxDB are options (settings.py);
    # async_migrate_entry moves them.
    VERSION = 3

    def __init__(self) -> None:
        self._data = {}
        self._pending_point = {}
        self._editing_index = None
        self.influxdb_point_count = None

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            self._data = {
                CONF_TOKEN: user_input[CONF_TOKEN],
                CONF_SERVER: user_input[CONF_SERVER],
                CONF_USAGE_POINTS: [],
            }
            return await self.async_step_add_usage_point()
        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_TOKEN): _PASSWORD_SELECTOR,
                    vol.Required(CONF_SERVER, default=SERVER_PROD): vol.In(
                        [SERVER_PROD, SERVER_TEST]
                    ),
                }
            ),
        )

    async def async_step_reauth(self, entry_data: Mapping[str, Any]) -> ConfigFlowResult:
        """Moj Elektro refused the token (it expired or was revoked): ask for a new one."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        entry = self._get_reauth_entry()
        errors: dict[str, str] = {}
        placeholders: dict[str, str] = {}
        if user_input is not None:
            token = user_input[CONF_TOKEN]
            errors, placeholders = await _check_token(
                self.hass, token, entry.data[CONF_SERVER], entry.data.get(CONF_USAGE_POINTS, [])
            )
            if not errors:
                return self.async_update_reload_and_abort(entry, data_updates={CONF_TOKEN: token})
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema({vol.Required(CONF_TOKEN): _PASSWORD_SELECTOR}),
            errors=errors,
            description_placeholders=placeholders,
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Another token or server for the same meters (the integration's menu > Reconfigure)."""
        entry = self._get_reconfigure_entry()
        errors: dict[str, str] = {}
        placeholders: dict[str, str] = {}
        if user_input is not None:
            errors, placeholders = await _check_token(
                self.hass,
                user_input[CONF_TOKEN],
                user_input[CONF_SERVER],
                entry.data.get(CONF_USAGE_POINTS, []),
            )
            if not errors:
                return self.async_update_reload_and_abort(
                    entry,
                    data_updates={
                        CONF_TOKEN: user_input[CONF_TOKEN],
                        CONF_SERVER: user_input[CONF_SERVER],
                    },
                )
        return self.async_show_form(
            step_id="reconfigure",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_TOKEN): _PASSWORD_SELECTOR,
                    vol.Required(CONF_SERVER, default=entry.data[CONF_SERVER]): vol.In(
                        [SERVER_PROD, SERVER_TEST]
                    ),
                }
            ),
            errors=errors,
            description_placeholders=placeholders,
        )

    async def _after_configure_point(self) -> ConfigFlowResult:
        # Single-meter constraint: no `add_another` step. If the user enabled
        # InfluxDB on any row and the connection isn't captured yet, run that
        # step now; otherwise we're done.
        if (
            _routing_uses_influxdb(self._data[CONF_USAGE_POINTS])
            and CONF_INFLUXDB not in self._data
        ):
            return await self.async_step_influxdb_version()
        return await self._async_finish()

    async def _async_finish(self) -> ConfigFlowResult:
        data, options = split(self._data)
        return _create_entry_result(
            self, title=_entry_title(self._data), data=data, options=options
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> MojElektroOptionsFlow:
        return MojElektroOptionsFlow()


SYNC_SCHEDULE: Final = probatio.Schema(
    {
        probatio.Required(CONF_SYNC_ENABLED, default=DEFAULT_SYNC_ENABLED): _BOOL_SELECTOR,
        probatio.Required(CONF_SYNC_TIME, default=DEFAULT_SYNC_TIME): _TIME_SELECTOR,
    }
)


class MojElektroOptionsFlow(_FlowStepsMixin, OptionsFlowMenu):
    """Configure: each step changes the options in the flow, Save stores them and the entry
    reloads. The InfluxDB step is in the menu only while a reading goes to InfluxDB."""

    STEPS: ClassVar[Mapping[str, Any]] = {
        "edit_measurements": None,
        "sync_schedule": SYNC_SCHEDULE,
        "influxdb_version": None,
        "backfill": None,
    }

    def __init__(self) -> None:
        super().__init__()
        self.influxdb_point_count = None

    def _store(self) -> dict[str, Any]:
        return self.options

    def _routes_to_influxdb(self) -> bool:
        return _routing_uses_influxdb([{CONF_ROUTING: self.options.get(CONF_ROUTING) or {}}])

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        steps = [
            step for step in self.STEPS if step != "influxdb_version" or self._routes_to_influxdb()
        ]
        return self.async_show_menu(step_id="init", menu_options=[*steps, SAVE])

    async def async_step_save(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        return _create_entry_result(self, title="", data=self.options)

    async def async_step_edit_measurements(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        return await self.async_step_configure_measurements()

    async def async_step_configure_measurements(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """The meter's routing; a first reading sent to InfluxDB asks for the connection."""
        if user_input is not None:
            self.options[CONF_ROUTING] = {
                rt.name: list(user_input.get(rt.name) or []) for rt in KNOWN_READING_TYPES
            }
            if self._routes_to_influxdb() and not self.options.get(CONF_INFLUXDB):
                return await self.async_step_influxdb_version()
            return await self.async_step_init()
        points: list[Mapping[str, Any]] = self.config_entry.data.get(CONF_USAGE_POINTS) or [{}]
        return self.async_show_form(
            step_id="configure_measurements",
            data_schema=_routing_schema(self.options.get(CONF_ROUTING)),
            description_placeholders={
                CONF_IDENTIFIKATOR: str(points[0].get(CONF_IDENTIFIKATOR, "")),
                CONF_NAZIV: str(points[0].get(CONF_NAZIV, "")),
            },
        )

    async def async_step_influxdb_version(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        return await super().async_step_influxdb_version(user_input)

    async def _async_finish(self) -> ConfigFlowResult:
        return await self.async_step_init()

    async def async_step_backfill(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Re-fetch every routed measurement from a chosen date up to now.

        Starts at once in the background (it changes no option) and goes back to the menu.
        Idempotent: Statistics upsert on `(statistic_id, hour)` and InfluxDB upserts on
        `(measurement, tag-set, timestamp)`.
        """
        if user_input is not None:
            start = _parse_date(user_input[CONF_BACKFILL_FROM])
            entry = self.config_entry
            if start is not None and entry.state is config_entries.ConfigEntryState.LOADED:
                self.hass.async_create_task(entry.runtime_data.async_backfill_from(start))
            return await self.async_step_init()
        return self.async_show_form(
            step_id="backfill",
            data_schema=vol.Schema({vol.Required(CONF_BACKFILL_FROM): _DATE_SELECTOR}),
        )


def _entry_title(data: Mapping[str, Any]) -> str:
    """Pick a config-entry title from the (single) usage point's naziv.

    Falls back to the identifikator, then to the integration's generic name —
    never returns empty since HA renders the title in the Devices & Services
    list and an empty string looks broken.
    """
    points: list[Mapping[str, Any]] = data.get(CONF_USAGE_POINTS) or []
    if points:
        first = points[0]
        candidate = first.get(CONF_NAZIV) or first.get(CONF_IDENTIFIKATOR)
        if candidate:
            return str(candidate)
    return "Moj Elektro Stats"


def _read_env_influxdb() -> dict[str, str] | None:
    """Read InfluxDB defaults from env vars (see _ENV_INFLUXDB).

    Returns None if no env vars are set. If at least one is set, returns
    every key (env-missing ones become empty strings, which the form will
    surface as blank fields the user still has to fill).
    """
    values = {key: os.environ.get(var, "") for key, var in _ENV_INFLUXDB.items()}
    if not any(values.values()):
        return None
    return values


def _read_ha_influxdb_entry(hass: HomeAssistant) -> dict[str, str] | None:
    """Pull URL/org/bucket/token from HA's built-in InfluxDB integration if set up.

    HA stores InfluxDB v2 credentials in a ConfigEntry of domain `influxdb`.
    We translate its host/port/ssl back into a URL and return the same dict
    shape our own form uses, so it can be passed straight in as defaults.
    Returns None if no v2 entry is configured.
    """
    for entry in hass.config_entries.async_entries("influxdb"):
        data = entry.data
        if data.get("api_version") != 2:
            continue
        host = data.get("host") or "localhost"
        port = int(data.get("port") or 8086)
        scheme = "https" if data.get("ssl") else "http"
        return {
            CONF_INFLUXDB_URL: f"{scheme}://{host}:{port}",
            CONF_INFLUXDB_ORG: str(data.get("organization") or ""),
            CONF_INFLUXDB_BUCKET: str(data.get("bucket") or ""),
            CONF_INFLUXDB_TOKEN: str(data.get("token") or ""),
        }
    return None


def _parse_date(value: str | date) -> date | None:
    if isinstance(value, date):
        return value
    try:
        return datetime.fromisoformat(value).date()
    except TypeError, ValueError:
        return None


async def _validate_influxdb(hass: HomeAssistant, config: Mapping[str, str]) -> int:
    """Probe InfluxDB and return how many ``mojelektro`` points already exist."""
    http = await hass.async_add_executor_job(httpx.AsyncClient)
    try:
        return await probe_influxdb_connection(
            http,
            url=config[CONF_INFLUXDB_URL],
            org=config.get(CONF_INFLUXDB_ORG, ""),
            bucket=config[CONF_INFLUXDB_BUCKET],
            token=config[CONF_INFLUXDB_TOKEN],
            api_version=config.get(CONF_INFLUXDB_API_VERSION, INFLUXDB_V2),
        )
    finally:
        await http.aclose()
