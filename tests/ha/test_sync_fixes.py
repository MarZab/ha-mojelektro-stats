"""The sync position kept across restarts, reauth and reconfigure, the retry after a failed sync,
and the migration of a version 1 entry."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import date, timedelta
import logging
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

from freezegun.api import FrozenDateTimeFactory
from homeassistant.config_entries import SOURCE_REAUTH, SOURCE_RECONFIGURE, ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers import issue_registry as ir
from homeassistant.setup import async_setup_component
import pytest
from pytest_homeassistant.common import MockConfigEntry, async_fire_time_changed, flush_store
from pytest_homeassistant.components.repairs import (
    process_repair_fix_flow,
    start_repair_fix_flow,
)

from custom_components.mojelektro_stats.const import (
    CONF_IDENTIFIKATOR,
    CONF_INFLUXDB,
    CONF_INFLUXDB_API_VERSION,
    CONF_INFLUXDB_BUCKET,
    CONF_INFLUXDB_ORG,
    CONF_INFLUXDB_TOKEN,
    CONF_INFLUXDB_URL,
    CONF_NAZIV,
    CONF_ROUTING,
    CONF_SERVER,
    CONF_SYNC_ENABLED,
    CONF_TOKEN,
    CONF_USAGE_POINTS,
    DOMAIN,
    INFLUXDB_V2,
    SERVER_PROD,
    SERVER_TEST,
    SINK_INFLUXDB,
    SINK_STATISTICS,
)
from custom_components.mojelektro_stats.coordinator import (
    INFLUXDB_AUTH_ISSUE,
    MojElektroDataUpdateCoordinator,
)
from custom_components.mojelektro_stats.sinks.influxdb import InfluxDBAuthError
from custom_components.mojelektro_stats.sync_store import sync_store_key
from mojelektro_api import KNOWN_READING_TYPES, AuthError, NotFoundError, TransportError
from tests.kit.plugin import entry_version

GSRN = "123456789012345678"
RT = KNOWN_READING_TYPES[0].name
EMPTY = {"usagePoint": GSRN, "intervalBlocks": []}
POINT = {CONF_IDENTIFIKATOR: GSRN, CONF_NAZIV: "Home", CONF_ROUTING: {RT: [SINK_STATISTICS]}}
METER = {CONF_IDENTIFIKATOR: GSRN, CONF_NAZIV: "Home"}  # a version 3 point: no routing
# The waits after a failure (15, 30, 60, 120 minutes, give or take a tenth), with room for that.
WAITS = [timedelta(minutes=minutes * 1.1) for minutes in (15, 30, 60, 120)]
NOW = "2026-12-05T08:00:00+00:00"  # synced up to (exclusive) 2026-12-05, after the 4 h cutoff
INFLUX_V2 = {
    CONF_INFLUXDB_API_VERSION: INFLUXDB_V2,
    CONF_INFLUXDB_URL: "http://influx:8086",
    CONF_INFLUXDB_ORG: "home",
    CONF_INFLUXDB_BUCKET: "elektro",
    CONF_INFLUXDB_TOKEN: "stale-token",
}


def _issue_id(entry: MockConfigEntry) -> str:
    return f"{INFLUXDB_AUTH_ISSUE}_{entry.entry_id}"


async def _fail_influxdb_once(
    hass: HomeAssistant,
    coordinator: MojElektroDataUpdateCoordinator,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Drive one sync whose sink refuses its token, as the InfluxDB sink does on a 401/403.

    Ticks a day first so the daily window is non-empty (setup already synced up to the cutoff).
    """
    freezer.tick(timedelta(days=1))
    with patch(
        "custom_components.mojelektro_stats.coordinator.Dispatcher.dispatch",
        side_effect=ConfigEntryAuthFailed("InfluxDB rejected the token"),
    ):
        await coordinator.async_refresh()
    await hass.async_block_till_done()


def _entry(
    hass: HomeAssistant,
    *,
    version: int = 3,
    routing: Any = None,
    scheduled: bool = True,
    points: list[dict[str, Any]] | None = None,
    **extra: Any,
) -> MockConfigEntry:
    """A version 3 entry (settings in its options), or one of an older version with everything
    in its data, the routing inside each point."""
    routing = routing if routing is not None else POINT[CONF_ROUTING]
    data = {CONF_TOKEN: "old-token", CONF_SERVER: SERVER_TEST}
    if version >= 3:
        data[CONF_USAGE_POINTS] = [METER]
        options = {CONF_ROUTING: routing, CONF_SYNC_ENABLED: scheduled, **extra}
    else:
        data[CONF_USAGE_POINTS] = points or [{**POINT, CONF_ROUTING: routing}]
        data.update({CONF_SYNC_ENABLED: scheduled, **extra})
        options = {}
    entry = MockConfigEntry(
        domain=DOMAIN, version=version, title="Moj Elektro Stats", data=data, options=options
    )
    entry.add_to_hass(hass)
    return entry


@pytest.fixture
def client() -> Iterator[MagicMock]:
    """The Moj Elektro client the integration makes: no network."""
    fake = MagicMock()
    fake.__aenter__ = AsyncMock(return_value=fake)
    fake.__aexit__ = AsyncMock(return_value=None)
    fake.get_meter_readings = AsyncMock(return_value=EMPTY)
    with patch("custom_components.mojelektro_stats._make_client", return_value=fake):
        yield fake


def _starts(client: MagicMock) -> list[date]:
    return [call.args[1] for call in client.get_meter_readings.await_args_list]


@pytest.mark.ha
@pytest.mark.freeze_time(NOW)
async def test_a_restart_syncs_from_the_saved_position(
    recorder_mock: object,
    hass: HomeAssistant,
    hass_storage: dict[str, Any],
    client: MagicMock,
) -> None:
    entry = _entry(hass)
    hass_storage[sync_store_key(entry.entry_id)] = {
        "version": 1,
        "minor_version": 1,
        "key": sync_store_key(entry.entry_id),
        "data": {"last_synced_end": {GSRN: "2026-11-20"}},
    }

    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert _starts(client) == [date(2026, 11, 20)]  # not just the last 7 days
    coordinator: MojElektroDataUpdateCoordinator = entry.runtime_data
    await flush_store(coordinator._store)  # type: ignore[arg-type]
    saved = hass_storage[sync_store_key(entry.entry_id)]["data"]
    assert saved == {"last_synced_end": {GSRN: "2026-12-05"}}

    client.get_meter_readings.reset_mock()
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert _starts(client) == []  # already synced up to today's cutoff


@pytest.mark.ha
@pytest.mark.freeze_time(NOW)
async def test_a_first_sync_backfills_and_deleting_removes_the_position(
    recorder_mock: object,
    hass: HomeAssistant,
    hass_storage: dict[str, Any],
    client: MagicMock,
) -> None:
    entry = _entry(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert _starts(client) == [date(2026, 11, 28)]  # backfill_days (7) before the cutoff

    await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()
    assert sync_store_key(entry.entry_id) not in hass_storage


async def _start_flow(hass: HomeAssistant, entry: MockConfigEntry, source: str) -> str:
    # Reauth gets the entry's data, as Home Assistant starts it; reconfigure starts empty
    data = entry.data if source == SOURCE_REAUTH else None
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": source, "entry_id": entry.entry_id}, data=data
    )
    assert result["type"] is FlowResultType.FORM
    return str(result["flow_id"])


@pytest.mark.ha
@pytest.mark.parametrize(
    ("error", "shown"),
    [
        (AuthError("no"), {"base": "invalid_auth"}),
        (NotFoundError("no"), {"base": "wrong_account"}),
        (TransportError("down"), {"base": "cannot_connect"}),
    ],
)
async def test_reauth_refuses_a_token_that_does_not_see_the_meters(
    recorder_mock: object, hass: HomeAssistant, error: Exception, shown: dict[str, str]
) -> None:
    entry = _entry(hass)
    flow_id = await _start_flow(hass, entry, SOURCE_REAUTH)
    with patch("custom_components.mojelektro_stats.config_flow._validate_meter", side_effect=error):
        result = await hass.config_entries.flow.async_configure(flow_id, {CONF_TOKEN: "bad"})
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == shown
    assert entry.data[CONF_TOKEN] == "old-token"


@pytest.mark.ha
async def test_reauth_saves_the_new_token_and_reloads(
    recorder_mock: object, hass: HomeAssistant, client: MagicMock
) -> None:
    entry = _entry(hass)
    flow_id = await _start_flow(hass, entry, SOURCE_REAUTH)
    with patch(
        "custom_components.mojelektro_stats.config_flow._validate_meter", return_value={}
    ) as validate:
        result = await hass.config_entries.flow.async_configure(flow_id, {CONF_TOKEN: "new-token"})
        await hass.async_block_till_done()
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    assert validate.await_args.args[1:] == ("new-token", validate.await_args.args[2], GSRN)
    assert entry.data[CONF_TOKEN] == "new-token"
    assert entry.state is ConfigEntryState.LOADED


@pytest.mark.ha
async def test_an_expired_token_starts_reauth(
    recorder_mock: object, hass: HomeAssistant, client: MagicMock
) -> None:
    client.get_meter_readings.side_effect = AuthError("expired")
    entry = _entry(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.SETUP_ERROR
    [flow] = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    assert flow["context"]["source"] == SOURCE_REAUTH
    assert flow["step_id"] == "reauth_confirm"


@pytest.mark.ha
async def test_reconfigure_changes_the_token_and_server(
    recorder_mock: object, hass: HomeAssistant, client: MagicMock
) -> None:
    entry = _entry(hass, version=entry_version(DOMAIN)[0])
    flow_id = await _start_flow(hass, entry, SOURCE_RECONFIGURE)
    with patch("custom_components.mojelektro_stats.config_flow._validate_meter", return_value={}):
        result = await hass.config_entries.flow.async_configure(
            flow_id, {CONF_TOKEN: "other", CONF_SERVER: SERVER_PROD}
        )
        await hass.async_block_till_done()
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    assert (entry.data[CONF_TOKEN], entry.data[CONF_SERVER]) == ("other", SERVER_PROD)
    assert entry.data[CONF_USAGE_POINTS] == [METER]


@pytest.mark.ha
@pytest.mark.freeze_time(NOW)
async def test_a_failed_sync_is_retried_with_backoff_and_logged_once(
    recorder_mock: object,
    hass: HomeAssistant,
    client: MagicMock,
    freezer: FrozenDateTimeFactory,
    caplog: pytest.LogCaptureFixture,
) -> None:
    entry = _entry(hass, scheduled=False)  # the test runs the scheduled sync itself
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    coordinator: MojElektroDataUpdateCoordinator = entry.runtime_data

    freezer.tick(timedelta(days=1))  # the next day's scheduled sync, Moj Elektro down
    client.get_meter_readings.reset_mock()
    client.get_meter_readings.side_effect = TransportError("down")
    caplog.set_level(logging.INFO)
    await coordinator.async_refresh()
    for delay in (WAITS[0], WAITS[1]):
        freezer.tick(delay)
        async_fire_time_changed(hass)
        await hass.async_block_till_done(wait_background_tasks=True)
    assert client.get_meter_readings.await_count == 3  # the sync and two retries

    client.get_meter_readings.side_effect = None
    freezer.tick(WAITS[2])
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert coordinator.last_update_success
    assert coordinator.last_synced_end[GSRN] == date(2026, 12, 6)

    freezer.tick(WAITS[3])
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert client.get_meter_readings.await_count == 4  # no retry after a success
    errors = [r for r in caplog.records if r.levelno >= logging.ERROR]
    assert len(errors) == 1  # the outage, once
    assert any("recovered" in r.getMessage() for r in caplog.records)


@pytest.mark.ha
@pytest.mark.freeze_time(NOW)
async def test_an_expired_token_is_not_retried(
    recorder_mock: object, hass: HomeAssistant, client: MagicMock, freezer: FrozenDateTimeFactory
) -> None:
    entry = _entry(hass, scheduled=False)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    coordinator: MojElektroDataUpdateCoordinator = entry.runtime_data
    freezer.tick(timedelta(days=1))
    client.get_meter_readings.reset_mock()
    client.get_meter_readings.side_effect = AuthError("expired")
    await coordinator.async_refresh()
    freezer.tick(timedelta(days=1))
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert client.get_meter_readings.await_count == 1


@pytest.mark.ha
@pytest.mark.parametrize(
    ("routing", "migrated"),
    [
        ({RT: SINK_STATISTICS}, {RT: [SINK_STATISTICS]}),
        ({RT: [SINK_STATISTICS]}, {RT: [SINK_STATISTICS]}),
        ({RT: ""}, {RT: []}),
    ],
)
async def test_a_version_1_entry_is_migrated(
    recorder_mock: object,
    hass: HomeAssistant,
    client: MagicMock,
    routing: dict[str, Any],
    migrated: dict[str, list[str]],
) -> None:
    entry = _entry(hass, version=1, routing=routing)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.version == 3
    assert entry.data[CONF_USAGE_POINTS] == [METER]
    assert entry.options[CONF_ROUTING] == migrated
    assert entry.state is ConfigEntryState.LOADED


@pytest.mark.ha
async def test_a_version_2_entry_moves_its_settings_to_the_options(
    recorder_mock: object, hass: HomeAssistant, client: MagicMock
) -> None:
    influx = {"url": "http://influx:8086", "org": "home", "bucket": "elektro", "token": "t"}
    entry = _entry(hass, version=2, scheduled=False, sync_time="09:30:00", influxdb=influx)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED
    assert entry.version == 3
    assert entry.data == {
        CONF_TOKEN: "old-token",
        CONF_SERVER: SERVER_TEST,
        CONF_USAGE_POINTS: [METER],
    }
    assert entry.options == {
        CONF_ROUTING: POINT[CONF_ROUTING],
        CONF_SYNC_ENABLED: False,
        "sync_time": "09:30:00",
        "influxdb": influx,
    }


@pytest.mark.ha
async def test_meters_routed_differently_are_not_migrated(
    recorder_mock: object, hass: HomeAssistant, client: MagicMock
) -> None:
    other = {CONF_IDENTIFIKATOR: "2", CONF_NAZIV: "Shed", CONF_ROUTING: {RT: []}}
    entry = _entry(hass, version=2, points=[POINT, other])
    before = dict(entry.data)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.MIGRATION_ERROR
    assert (entry.version, dict(entry.data), dict(entry.options)) == (2, before, {})


@pytest.mark.ha
async def test_an_entry_that_cannot_be_migrated_is_left_alone(
    recorder_mock: object, hass: HomeAssistant, client: MagicMock
) -> None:
    entry = _entry(hass, version=1, routing={RT: {"odd": True}})
    before = dict(entry.data)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.MIGRATION_ERROR
    assert (entry.version, dict(entry.data)) == (1, before)


@pytest.mark.ha
async def test_reconfigure_keeps_the_token_left_empty(
    recorder_mock: object, hass: HomeAssistant, client: MagicMock
) -> None:
    entry = _entry(hass, version=entry_version(DOMAIN)[0])
    flow_id = await _start_flow(hass, entry, SOURCE_RECONFIGURE)
    with patch(
        "custom_components.mojelektro_stats.config_flow._validate_meter", return_value={}
    ) as validate:
        result = await hass.config_entries.flow.async_configure(flow_id, {CONF_SERVER: SERVER_PROD})
        await hass.async_block_till_done()
    assert result["reason"] == "reconfigure_successful"
    assert validate.await_args.args[1] == "old-token"  # checked with the saved token
    assert (entry.data[CONF_TOKEN], entry.data[CONF_SERVER]) == ("old-token", SERVER_PROD)


@pytest.mark.ha
async def test_a_meter_is_added_once(recorder_mock: object, hass: HomeAssistant) -> None:
    MockConfigEntry(domain=DOMAIN, version=3, minor_version=2, unique_id=GSRN).add_to_hass(hass)
    flows = hass.config_entries.flow
    result = await flows.async_init(DOMAIN, context={"source": "user"})
    result = await flows.async_configure(
        result["flow_id"], {CONF_TOKEN: "tok", CONF_SERVER: SERVER_TEST}
    )
    assert result["step_id"] == "add_usage_point"
    with patch(
        "custom_components.mojelektro_stats.config_flow._validate_meter",
        return_value={"naziv": "Home"},
    ):
        result = await flows.async_configure(result["flow_id"], {CONF_IDENTIFIKATOR: GSRN})
    assert (result["type"], result["reason"]) == (FlowResultType.ABORT, "already_configured")


@pytest.mark.ha
@pytest.mark.parametrize("taken", [False, True])
async def test_an_entry_gets_its_meter_as_its_unique_id(
    recorder_mock: object, hass: HomeAssistant, client: MagicMock, taken: bool
) -> None:
    if taken:  # another entry has the same meter: neither is changed
        MockConfigEntry(domain=DOMAIN, version=3, minor_version=2, unique_id=GSRN).add_to_hass(hass)
    entry = _entry(hass)
    assert (entry.minor_version, entry.unique_id) == (1, None)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert (entry.minor_version, entry.unique_id) == (2, None if taken else GSRN)


# A rejected InfluxDB token is not the account's (Moj Elektro) token: it lives in the entry's
# options, so Home Assistant reauth would ask for the wrong one. The coordinator raises a repair
# whose fix flow re-enters and validates the InfluxDB token, then reloads the entry.


@pytest.mark.ha
@pytest.mark.freeze_time(NOW)
async def test_a_rejected_influxdb_token_raises_a_repair_not_reauth(
    recorder_mock: object, hass: HomeAssistant, client: MagicMock, freezer: FrozenDateTimeFactory
) -> None:
    entry = _entry(hass, scheduled=False, routing={RT: [SINK_INFLUXDB]}, influxdb=INFLUX_V2)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    await _fail_influxdb_once(hass, entry.runtime_data, freezer)

    assert not entry.runtime_data.last_update_success  # the cycle failed: it backs off and retries
    assert not hass.config_entries.flow.async_progress_by_handler(DOMAIN)  # not HA reauth
    assert ir.async_get(hass).async_get_issue(DOMAIN, _issue_id(entry)) is not None


@pytest.mark.ha
@pytest.mark.freeze_time(NOW)
async def test_a_recovered_influxdb_sync_clears_the_repair(
    recorder_mock: object, hass: HomeAssistant, client: MagicMock, freezer: FrozenDateTimeFactory
) -> None:
    entry = _entry(hass, scheduled=False, routing={RT: [SINK_INFLUXDB]}, influxdb=INFLUX_V2)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    await _fail_influxdb_once(hass, entry.runtime_data, freezer)
    assert ir.async_get(hass).async_get_issue(DOMAIN, _issue_id(entry)) is not None

    freezer.tick(timedelta(days=1))
    await entry.runtime_data.async_refresh()  # the sink accepts the token again
    await hass.async_block_till_done()
    assert entry.runtime_data.last_update_success
    assert ir.async_get(hass).async_get_issue(DOMAIN, _issue_id(entry)) is None


# The fix flow is exercised over the repairs HTTP API with the issue raised directly: the
# coordinator path that raises it is covered above, and driving it would advance the frozen clock
# past the admin token's lifetime (a 401 on the fix request).


def _raise_influxdb_issue(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    """Raise the repair exactly as the coordinator does on a rejected InfluxDB token."""
    ir.async_create_issue(
        hass,
        DOMAIN,
        _issue_id(entry),
        is_fixable=True,
        severity=ir.IssueSeverity.ERROR,
        translation_key=INFLUXDB_AUTH_ISSUE,
        translation_placeholders={"name": entry.title},
        data={"entry_id": entry.entry_id},
    )


@pytest.mark.ha
async def test_the_repair_fix_flow_updates_the_influxdb_token_and_reloads(
    recorder_mock: object, hass: HomeAssistant, client: MagicMock, hass_client: Any
) -> None:
    entry = _entry(hass, scheduled=False, routing={RT: [SINK_INFLUXDB]}, influxdb=INFLUX_V2)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    _raise_influxdb_issue(hass, entry)
    assert await async_setup_component(hass, "repairs", {})
    http = await hass_client()

    result = await start_repair_fix_flow(http, DOMAIN, _issue_id(entry))
    assert result["step_id"] == "influxdb_v2"
    with patch("custom_components.mojelektro_stats.config_flow._validate_influxdb", return_value=7):
        result = await process_repair_fix_flow(
            http,
            result["flow_id"],
            json={
                CONF_INFLUXDB_URL: "http://influx:8086",
                CONF_INFLUXDB_ORG: "home",
                CONF_INFLUXDB_BUCKET: "elektro",
                CONF_INFLUXDB_TOKEN: "fresh-token",
            },
        )
    assert result["type"] == "create_entry"
    await hass.async_block_till_done()
    assert entry.options[CONF_INFLUXDB][CONF_INFLUXDB_TOKEN] == "fresh-token"
    assert entry.state is ConfigEntryState.LOADED
    assert ir.async_get(hass).async_get_issue(DOMAIN, _issue_id(entry)) is None


@pytest.mark.ha
async def test_the_repair_fix_flow_reshows_the_form_on_a_wrong_token(
    recorder_mock: object, hass: HomeAssistant, client: MagicMock, hass_client: Any
) -> None:
    entry = _entry(hass, scheduled=False, routing={RT: [SINK_INFLUXDB]}, influxdb=INFLUX_V2)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    _raise_influxdb_issue(hass, entry)
    assert await async_setup_component(hass, "repairs", {})
    http = await hass_client()

    result = await start_repair_fix_flow(http, DOMAIN, _issue_id(entry))
    with patch(
        "custom_components.mojelektro_stats.config_flow._validate_influxdb",
        side_effect=InfluxDBAuthError("nope"),
    ):
        result = await process_repair_fix_flow(
            http,
            result["flow_id"],
            json={
                CONF_INFLUXDB_URL: "http://influx:8086",
                CONF_INFLUXDB_ORG: "home",
                CONF_INFLUXDB_BUCKET: "elektro",
                CONF_INFLUXDB_TOKEN: "still-bad",
            },
        )
    assert result["type"] == "form"
    assert result["errors"] == {"base": "invalid_influx_auth"}
    assert entry.options[CONF_INFLUXDB][CONF_INFLUXDB_TOKEN] == "stale-token"  # unchanged


@pytest.mark.ha
async def test_the_repair_fix_flow_aborts_when_influxdb_is_gone(
    recorder_mock: object, hass: HomeAssistant, client: MagicMock, hass_client: Any
) -> None:
    entry = _entry(hass, scheduled=False)  # no InfluxDB in the options any more
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    _raise_influxdb_issue(hass, entry)
    assert await async_setup_component(hass, "repairs", {})
    http = await hass_client()

    result = await start_repair_fix_flow(http, DOMAIN, _issue_id(entry))
    assert result["type"] == "abort"
    assert result["reason"] == "not_configured"
