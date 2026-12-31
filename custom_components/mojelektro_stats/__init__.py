from __future__ import annotations

from collections.abc import Mapping
from contextlib import AsyncExitStack
from datetime import datetime
from functools import partial
import logging
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import CoreState, HomeAssistant, callback
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.event import async_track_time_change
from homeassistant.helpers.start import async_at_started
from homeassistant.util import dt as dt_util
import httpx

from custom_components.mojelektro_stats import (
    _bootstrap,  # noqa: F401  # pyright: ignore[reportUnusedImport]
)
from custom_components.mojelektro_stats._kit.remove import async_remove_data
from custom_components.mojelektro_stats.const import (
    CONF_IDENTIFIKATOR,
    CONF_INFLUXDB,
    CONF_INFLUXDB_API_VERSION,
    CONF_INFLUXDB_BUCKET,
    CONF_INFLUXDB_ORG,
    CONF_INFLUXDB_TOKEN,
    CONF_INFLUXDB_URL,
    CONF_ROUTING,
    CONF_SERVER,
    CONF_SYNC_ENABLED,
    CONF_SYNC_TIME,
    CONF_TOKEN,
    CONF_USAGE_POINTS,
    DEFAULT_SYNC_ENABLED,
    DEFAULT_SYNC_TIME,
    DOMAIN,
    INFLUXDB_V2,
    PLATFORMS,
    SERVER_TEST,
    SINK_INFLUXDB,
    SINK_RAW,
    SINK_STATISTICS,
)
from custom_components.mojelektro_stats.coordinator import (
    MojElektroConfigEntry,
    MojElektroDataUpdateCoordinator,
    backfill_issue_id,
)
from custom_components.mojelektro_stats.dispatcher import Dispatcher
from custom_components.mojelektro_stats.moving import async_move_files
from custom_components.mojelektro_stats.settings import CannotSplit, split, usage_points
from custom_components.mojelektro_stats.sinks import (
    InfluxDBSink,
    RawSink,
    Sink,
    StatisticsSink,
    database_path,
)
from custom_components.mojelektro_stats.sync_store import (
    SyncStore,
    positions_from,
    sync_store_key,
)
from mojelektro_api import MojElektroClient, Server

_LOGGER = logging.getLogger(__name__)


def _server_from_str(value: str) -> Server:
    return Server.TEST if value == SERVER_TEST else Server.PRODUCTION


def _make_client(token: str, server: Server) -> MojElektroClient:
    """Factory hook so tests can patch this without monkey-patching the lib."""
    return MojElektroClient(token, server=server)


async def async_migrate_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Version 1 kept one sink per reading type; version 2 a list of them; version 3 keeps the
    routing, the daily sync and InfluxDB in the options (settings.py). An entry that cannot be
    migrated (or of a newer version) is refused: it stays as it is and Home Assistant shows the
    error. Version 4: the setup moves the raw readings, then raises the version (moving.py)."""
    if entry.version == 1 and not _migrate_to_2(hass, entry):
        return False
    if entry.version == 2:
        try:
            data, options = split(entry.data)
        except CannotSplit:
            _LOGGER.error(
                "Cannot migrate the entry: its meters route their readings differently; delete "
                "the integration and add each meter again"
            )
            return False
        hass.config_entries.async_update_entry(
            entry, data=data, options={**entry.options, **options}, version=3
        )
        _LOGGER.info("Migrated the entry to version 3 (settings in its options)")
    if entry.version == 3 and entry.minor_version < 2:
        _set_unique_id(hass, entry)
    return entry.version == 3


def _set_unique_id(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """3.2: the meter's identifikator is the entry's unique id (one entry per meter). An entry
    with no meter, more than one, or the same meter as another entry keeps none."""
    points = entry.data.get(CONF_USAGE_POINTS) or []
    unique_id = str(points[0][CONF_IDENTIFIKATOR]) if len(points) == 1 else None
    others = {
        other.unique_id
        for other in hass.config_entries.async_entries(entry.domain)
        if other.entry_id != entry.entry_id
    }
    if entry.unique_id is not None or unique_id in others:
        unique_id = entry.unique_id
    hass.config_entries.async_update_entry(entry, unique_id=unique_id, minor_version=2)


def _migrate_to_2(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    points = []
    for point in entry.data.get(CONF_USAGE_POINTS, []):
        routing: dict[str, list[str]] = {}
        for name, sinks in (point.get(CONF_ROUTING) or {}).items():
            if isinstance(sinks, str):
                routing[name] = [sinks] if sinks else []
            elif isinstance(sinks, list) and all(isinstance(sink, str) for sink in sinks):
                routing[name] = list(sinks)
            else:
                _LOGGER.error(
                    "Cannot migrate the routing of %s (%r): delete the integration and add it "
                    "again",
                    name,
                    sinks,
                )
                return False
        points.append({**point, CONF_ROUTING: routing})
    hass.config_entries.async_update_entry(
        entry, data={**entry.data, CONF_USAGE_POINTS: points}, version=2
    )
    _LOGGER.info("Migrated the entry to version 2")
    return True


async def async_setup_entry(hass: HomeAssistant, entry: MojElektroConfigEntry) -> bool:
    await async_move_files(hass, entry)
    # How far each point has synced; a file from a newer release refuses setup (StoreTooNew)
    # before anything else starts.
    store = SyncStore(hass, sync_store_key(entry.entry_id))
    stored: Mapping[str, Any] | None = await store.async_load()

    server = _server_from_str(entry.data[CONF_SERVER])
    stack = AsyncExitStack()
    await stack.__aenter__()
    client = await hass.async_add_executor_job(
        partial(_make_client, entry.data[CONF_TOKEN], server)
    )
    await stack.enter_async_context(client)

    raw = RawSink(hass)
    stack.push_async_callback(raw.async_close)
    sinks: dict[str, Sink] = {SINK_STATISTICS: StatisticsSink(hass), SINK_RAW: raw}

    influx_cfg: dict[str, Any] | None = entry.options.get(CONF_INFLUXDB)
    if influx_cfg:
        # Build the InfluxDB httpx client off-loop too — same SSL-load reason.
        influx_http = await hass.async_add_executor_job(httpx.AsyncClient)
        await stack.enter_async_context(influx_http)
        sinks[SINK_INFLUXDB] = InfluxDBSink(
            influx_http,
            url=influx_cfg[CONF_INFLUXDB_URL],
            org=influx_cfg.get(CONF_INFLUXDB_ORG, ""),
            bucket=influx_cfg[CONF_INFLUXDB_BUCKET],
            token=influx_cfg[CONF_INFLUXDB_TOKEN],
            api_version=influx_cfg.get(CONF_INFLUXDB_API_VERSION, INFLUXDB_V2),
        )

    coordinator = MojElektroDataUpdateCoordinator(
        hass,
        entry,
        client=client,
        usage_points=usage_points(entry),
        dispatcher=Dispatcher(sinks),
        last_synced_end=positions_from(stored),
        store=store,
        stored=stored,
    )
    coordinator.runtime_stack = stack
    coordinator.raw = raw

    entry.runtime_data = coordinator

    # Configure saves the options and Home Assistant reloads the entry (OptionsFlowWithReload):
    # the sinks and the schedule are built again.

    if hass.state is CoreState.running:
        try:
            await coordinator.async_config_entry_first_refresh()
        except BaseException:
            # Not ready (Home Assistant retries the setup) or the token expired: close the HTTP
            # clients now, as unload would.
            await stack.aclose()
            raise
    else:
        # The recorder writes nothing before Home Assistant has started, which waits for this
        # setup: a sync that waits for the recorder here would block the start.
        async def _first_sync(_hass: HomeAssistant) -> None:
            await coordinator.async_refresh()

        entry.async_on_unload(async_at_started(hass, _first_sync))

    # Daily sync at the configured local time (default 06:00), unless turned
    # off. The API publishes prior-day data, so a morning run picks up a
    # complete previous day. async_track_time_change uses HA's timezone and
    # handles DST.
    if entry.options.get(CONF_SYNC_ENABLED, DEFAULT_SYNC_ENABLED):
        sync_time = dt_util.parse_time(
            entry.options.get(CONF_SYNC_TIME, DEFAULT_SYNC_TIME)
        ) or dt_util.parse_time(DEFAULT_SYNC_TIME)
        assert sync_time is not None  # DEFAULT_SYNC_TIME always parses

        @callback
        def _daily_refresh(now: datetime) -> None:
            if hass.state is not CoreState.running:
                return  # the first sync, after the start, fetches the same days
            hass.async_create_task(coordinator.async_refresh(), "mojelektro_stats daily sync")

        entry.async_on_unload(
            async_track_time_change(
                hass,
                _daily_refresh,
                hour=sync_time.hour,
                minute=sync_time.minute,
                second=sync_time.second,
            )
        )

    if PLATFORMS:
        await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: MojElektroConfigEntry) -> bool:
    if PLATFORMS:
        unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    else:
        unloaded = True
    if unloaded:
        stack: AsyncExitStack = entry.runtime_data.runtime_stack
        await stack.aclose()
    return unloaded


async def async_remove_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """The integration was deleted: its sync positions go with it (the statistics, the
    InfluxDB data and the raw readings stay), and so does the repair of a stopped backfill."""
    ir.async_delete_issue(hass, DOMAIN, backfill_issue_id(entry.entry_id))
    await async_remove_data(
        hass,
        entry,
        entry_stores=[sync_store_key(entry.entry_id)],
        kept=[database_path(hass)],
    )
