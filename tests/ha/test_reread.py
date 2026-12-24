"""Periods read again, against a real recorder: the daily sync's last days, a backfill, and a
backfill that stops part way. The energy sum must never step."""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from datetime import UTC, date, datetime, time, timedelta
from itertools import pairwise
import logging
from time import sleep
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch
from zoneinfo import ZoneInfo

from freezegun.api import FrozenDateTimeFactory
from homeassistant.components.recorder.statistics import import_statistics, statistics_during_period
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import EVENT_HOMEASSISTANT_STARTED
from homeassistant.core import CoreState, HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.recorder import get_instance
from homeassistant.helpers.update_coordinator import UpdateFailed
import pytest
from pytest_homeassistant.common import MockConfigEntry, async_fire_time_changed

from custom_components.mojelektro_stats import async_remove_entry
from custom_components.mojelektro_stats.const import (
    CONF_IDENTIFIKATOR,
    CONF_ROUTING,
    CONF_SERVER,
    CONF_TOKEN,
    CONF_USAGE_POINTS,
    DOMAIN,
    SERVER_TEST,
    SINK_STATISTICS,
)
from custom_components.mojelektro_stats.coordinator import (
    MojElektroDataUpdateCoordinator,
    backfill_issue_id,
    influxdb_issue_id,
)
from custom_components.mojelektro_stats.dispatcher import Dispatcher
from custom_components.mojelektro_stats.sinks.statistics import (
    StatisticsSink,
    async_wait_written,
)
from mojelektro_api import BY_NAME, AuthError, MojElektroError

pytestmark = pytest.mark.ha

TZ = ZoneInfo("Europe/Ljubljana")
ENERGY = BY_NAME["A_PLUS_15MIN"]
REGISTER = BY_NAME["A_PLUS_T0_DAILY"]
METER = "4-1234567"
NOW = "2026-06-20T04:00:00+00:00"  # 06:00 in Ljubljana: the daily sync


def _midnight(day: date) -> datetime:
    return datetime.combine(day, time.min, tzinfo=TZ).astimezone(UTC)


class Api:
    """Moj Elektro: a slot has its day's value in `days`; other days are not published."""

    def __init__(self) -> None:
        self.days: dict[date, float] = {}
        self.missing: set[datetime] = set()  # slot ends left out
        self.errors: dict[date, Exception] = {}  # by the start of the window asked for
        self.windows: list[tuple[date, date]] = []

    def publish(self, first: date, last: date, value: float = 0.25) -> None:
        while first <= last:
            self.days[first] = value
            first += timedelta(days=1)

    async def get_meter_readings(
        self, usage_point: str, start: date, end: date, *, options: list[str]
    ) -> dict[str, Any]:
        self.windows.append((start, end))
        if start in self.errors:
            raise self.errors[start]
        readings = []
        slot = _midnight(start)
        while slot < _midnight(end):
            stamp = slot + timedelta(minutes=15)
            value = self.days.get(slot.astimezone(TZ).date())
            if value is not None and stamp not in self.missing:
                readings.append(
                    {"timestamp": stamp.astimezone(TZ).isoformat(), "value": str(value)}
                )
            slot = stamp
        return {
            "usagePoint": usage_point,
            "intervalBlocks": [
                {
                    "readingType": ENERGY.code.value.removeprefix("ReadingType="),
                    "intervalReadings": readings,
                }
            ],
        }


@pytest.fixture
def api() -> Api:
    return Api()


@pytest.fixture
def coordinator(
    recorder_mock: object, hass: HomeAssistant, api: Api
) -> Iterator[MojElektroDataUpdateCoordinator]:
    entry = MockConfigEntry(domain=DOMAIN, version=3, title="Home")
    entry.add_to_hass(hass)
    return MojElektroDataUpdateCoordinator(
        hass,
        entry,
        client=api,  # type: ignore[arg-type]
        usage_points=[{CONF_IDENTIFIKATOR: METER, CONF_ROUTING: {ENERGY.name: [SINK_STATISTICS]}}],
        dispatcher=Dispatcher({SINK_STATISTICS: StatisticsSink(hass)}),
    )


async def _rows(hass: HomeAssistant, statistic: str = "a_plus_15") -> list[tuple[datetime, float]]:
    recorder = get_instance(hass)
    await async_wait_written(recorder)
    statistic_id = f"mojelektro_stats:41234567_{statistic}"
    found = await recorder.async_add_executor_job(
        statistics_during_period,
        hass,
        datetime(2020, 1, 1, tzinfo=UTC),
        None,
        {statistic_id},
        "hour",
        None,
        {"sum"},
    )
    return [
        (datetime.fromtimestamp(row["start"], tz=UTC), float(row["sum"] or 0))
        for row in found.get(statistic_id, [])
    ]


async def _per_day(hass: HomeAssistant) -> dict[date, float]:
    """The energy of each Slovenian day, as Home Assistant's `change` shows it."""
    days: dict[date, float] = {}
    previous = 0.0
    for hour, total in await _rows(hass):
        day = hour.astimezone(TZ).date()
        days[day] = round(days.get(day, 0) + total - previous, 3)
        previous = total
    return days


def _june(first: int, last: int, value: float = 24.0) -> dict[date, float]:
    return {date(2026, 6, day): value for day in range(first, last + 1)}


@pytest.mark.freeze_time(NOW)
async def test_a_day_published_late_and_a_correction_are_picked_up(
    recorder_mock: object,
    hass: HomeAssistant,
    coordinator: MojElektroDataUpdateCoordinator,
    api: Api,
    freezer: FrozenDateTimeFactory,
) -> None:
    api.publish(date(2026, 6, 1), date(2026, 6, 17))  # the 18th and 19th are not there yet
    await coordinator._async_update_data()
    assert await _per_day(hass) == _june(13, 17)

    freezer.tick(timedelta(days=1))
    api.publish(date(2026, 6, 18), date(2026, 6, 20))
    api.days[date(2026, 6, 15)] = 0.5
    await coordinator._async_update_data()
    assert api.windows[-1] == (date(2026, 6, 14), date(2026, 6, 21))
    assert await _per_day(hass) == {**_june(13, 20), date(2026, 6, 15): 48.0}

    await coordinator._async_update_data()  # the same day again: nothing to fetch
    assert len(api.windows) == 2


@pytest.mark.freeze_time(NOW)
async def test_hours_left_out_the_second_time_keep_their_energy(
    recorder_mock: object,
    hass: HomeAssistant,
    coordinator: MojElektroDataUpdateCoordinator,
    api: Api,
    freezer: FrozenDateTimeFactory,
) -> None:
    api.publish(date(2026, 6, 1), date(2026, 6, 19))
    await coordinator._async_update_data()
    freezer.tick(timedelta(days=1))
    api.days[date(2026, 6, 15)] = 0.5
    del api.days[date(2026, 6, 16)]  # in the middle
    del api.days[date(2026, 6, 19)]  # and at the end (the 20th is not there either)
    await coordinator._async_update_data()
    assert await _per_day(hass) == {**_june(13, 19), date(2026, 6, 15): 48.0}


@pytest.mark.freeze_time(NOW)
async def test_a_backfill_of_earlier_history_joins_what_is_stored(
    recorder_mock: object,
    hass: HomeAssistant,
    coordinator: MojElektroDataUpdateCoordinator,
    api: Api,
) -> None:
    api.publish(date(2026, 3, 1), date(2026, 6, 19))
    await coordinator._async_update_data()
    assert await coordinator.async_backfill_from(date(2026, 3, 1)) == 4
    days = await _per_day(hass)
    assert len(days) == 111
    # 23 hours when the clocks go forward
    assert {day for day, energy in days.items() if energy != 24.0} == {date(2026, 3, 29)}


@pytest.mark.freeze_time(NOW)
async def test_a_slow_recorder_does_not_lose_energy_between_periods(
    recorder_mock: object,
    hass: HomeAssistant,
    coordinator: MojElektroDataUpdateCoordinator,
    api: Api,
) -> None:
    """The recorder's queue is empty while it still writes the last import."""

    def slowly(*args: Any) -> bool:
        sleep(0.1)
        return import_statistics(*args)

    api.publish(date(2026, 3, 1), date(2026, 6, 19))
    with patch(
        "homeassistant.components.recorder.tasks.statistics.import_statistics", side_effect=slowly
    ):
        await coordinator.async_backfill_from(date(2026, 3, 1))
        days = await _per_day(hass)
    assert len(days) == 111
    assert {day for day, energy in days.items() if energy != 24.0} == {date(2026, 3, 29)}


@pytest.mark.freeze_time(NOW)
@pytest.mark.parametrize("status", [429, 503])
async def test_a_failed_chunk_stops_the_backfill_and_the_sum_stays_continuous(
    recorder_mock: object,
    hass: HomeAssistant,
    coordinator: MojElektroDataUpdateCoordinator,
    api: Api,
    status: int,
) -> None:
    api.publish(date(2026, 3, 1), date(2026, 6, 19))
    await coordinator.async_backfill_from(date(2026, 3, 1))
    for day in api.days:
        api.days[day] = 0.5  # everything was corrected
    api.windows.clear()
    stopped = date(2026, 5, 10)
    api.errors[stopped] = MojElektroError("later", status_code=status)

    assert await coordinator.async_backfill_from(date(2026, 3, 1)) == 3
    assert api.windows[-1][0] == stopped  # the last chunk was not asked for
    days = await _per_day(hass)
    del days[date(2026, 3, 29)]
    assert {energy for day, energy in days.items() if day < stopped} == {48.0}
    assert {energy for day, energy in days.items() if day >= stopped} == {24.0}
    assert len(days) == 110

    issues = ir.async_get(hass)
    assert coordinator.config_entry is not None
    issue_id = backfill_issue_id(coordinator.config_entry.entry_id)
    issue = issues.async_get_issue(DOMAIN, issue_id)
    assert issue is not None
    assert issue.translation_placeholders == {"name": "Home", "date": "2026-05-10"}

    api.errors.clear()
    await coordinator.async_backfill_from(date(2026, 6, 1))  # after the gap: still to do
    assert issues.async_get_issue(DOMAIN, issue_id) is not None
    await coordinator.async_backfill_from(stopped)
    assert issues.async_get_issue(DOMAIN, issue_id) is None
    days = await _per_day(hass)
    del days[date(2026, 3, 29)]
    assert set(days.values()) == {48.0}


def _missing_from(hass: HomeAssistant, coordinator: MojElektroDataUpdateCoordinator) -> str | None:
    """The day the stopped backfill's repair names."""
    assert coordinator.config_entry is not None
    issue_id = backfill_issue_id(coordinator.config_entry.entry_id)
    issue = ir.async_get(hass).async_get_issue(DOMAIN, issue_id)
    return issue and (issue.translation_placeholders or {})["date"]


@pytest.mark.freeze_time(NOW)
async def test_an_interrupted_backfill_loses_nothing_and_raises_the_repair(
    recorder_mock: object,
    hass: HomeAssistant,
    coordinator: MojElektroDataUpdateCoordinator,
    api: Api,
) -> None:
    """Home Assistant stops after the old rows are cleared and before the new ones are there."""
    api.publish(date(2026, 5, 1), date(2026, 6, 19))
    await coordinator.async_backfill_from(date(2026, 5, 1))
    before = await _rows(hass)
    cleared = asyncio.Event()
    delete = StatisticsSink._delete_statistics_in_window

    async def then_wait(*args: Any, **kwargs: Any) -> None:
        await delete(*args, **kwargs)
        cleared.set()
        await asyncio.Event().wait()

    with patch.object(StatisticsSink, "_delete_statistics_in_window", then_wait):
        backfill = asyncio.create_task(coordinator.async_backfill_from(date(2026, 5, 1)))
        await cleared.wait()
        backfill.cancel()
        with pytest.raises(asyncio.CancelledError):
            await backfill
    assert await _rows(hass) == before
    assert _missing_from(hass, coordinator) == "2026-05-01"


@pytest.mark.freeze_time(NOW)
async def test_a_backfill_interrupted_before_its_turn_raises_the_repair(
    coordinator: MojElektroDataUpdateCoordinator, hass: HomeAssistant, api: Api
) -> None:
    async with coordinator._write_lock:  # a sync runs
        backfill = asyncio.create_task(coordinator.async_backfill_from(date(2026, 3, 1)))
        await asyncio.sleep(0)
        backfill.cancel()
        with pytest.raises(asyncio.CancelledError):
            await backfill
    assert api.windows == []
    assert not coordinator._write_lock.locked()
    assert _missing_from(hass, coordinator) == "2026-03-01"


@pytest.mark.freeze_time(NOW)
async def test_a_backfill_removes_the_hours_no_longer_there(
    recorder_mock: object,
    hass: HomeAssistant,
    coordinator: MojElektroDataUpdateCoordinator,
    api: Api,
) -> None:
    api.publish(date(2026, 6, 1), date(2026, 6, 19))
    await coordinator.async_backfill_from(date(2026, 6, 1))
    del api.days[date(2026, 6, 10)]
    await coordinator.async_backfill_from(date(2026, 6, 1))
    days = _june(1, 19)
    del days[date(2026, 6, 10)]
    assert await _per_day(hass) == days


@pytest.mark.freeze_time(NOW)
async def test_the_repair_keeps_the_earliest_missing_day(
    recorder_mock: object,
    hass: HomeAssistant,
    coordinator: MojElektroDataUpdateCoordinator,
    api: Api,
) -> None:
    api.publish(date(2026, 3, 1), date(2026, 6, 19))
    failed = MojElektroError("later", status_code=503)
    for start, continue_from in (
        (date(2026, 4, 1), "2026-04-01"),
        (date(2026, 6, 1), "2026-04-01"),  # later: April is still missing
        (date(2026, 3, 1), "2026-03-01"),
    ):
        api.errors = {start: failed}
        await coordinator.async_backfill_from(start)
        assert _missing_from(hass, coordinator) == continue_from

    # The second meter has nothing yet when the first one stops: it needs all of it.
    point = coordinator.usage_points[0]
    coordinator.usage_points = [point, {**point, CONF_IDENTIFIKATOR: "4-7654321"}]
    api.errors = {date(2026, 5, 10): failed}
    await coordinator.async_backfill_from(date(2026, 3, 1))
    assert _missing_from(hass, coordinator) == "2026-03-01"


@pytest.mark.freeze_time(NOW)
async def test_a_sync_due_at_startup_does_not_block_it(
    async_test_recorder: Any,
    enable_custom_integrations: None,
    hass: HomeAssistant,
    api: Api,
) -> None:
    """The recorder processes its queue only after Home Assistant has started."""
    api.publish(date(2026, 6, 1), date(2026, 6, 19))
    client = MagicMock(get_meter_readings=api.get_meter_readings)
    client.__aenter__ = AsyncMock(return_value=client)
    client.__aexit__ = AsyncMock(return_value=None)
    entry = MockConfigEntry(
        domain=DOMAIN,
        version=3,
        data={
            CONF_TOKEN: "token",
            CONF_SERVER: SERVER_TEST,
            CONF_USAGE_POINTS: [{CONF_IDENTIFIKATOR: METER}],
        },
        options={CONF_ROUTING: {ENERGY.name: [SINK_STATISTICS]}},
    )
    entry.add_to_hass(hass)
    await hass.config.async_set_time_zone("Europe/Ljubljana")
    hass.set_state(CoreState.not_running)
    async with async_test_recorder(hass):
        hass.config.components.add("recorder")
        with patch("custom_components.mojelektro_stats._make_client", return_value=client):
            setup = asyncio.create_task(hass.config_entries.async_setup(entry.entry_id))
            # not asyncio.timeout: the clock is frozen
            slept = hass.loop.run_in_executor(None, sleep, 5)
            await asyncio.wait({setup, slept}, return_when=asyncio.FIRST_COMPLETED)
            async_fire_time_changed(hass, datetime(2026, 6, 21, 4, 0, 1, tzinfo=UTC))
            await asyncio.sleep(0)  # the daily sync's time, during the start: nothing yet
            await asyncio.sleep(0)
            state, windows = entry.state, list(api.windows)
            hass.set_state(CoreState.running)
            hass.bus.async_fire(EVENT_HOMEASSISTANT_STARTED)
            await setup
            await hass.async_block_till_done()
        assert (state, windows) == (ConfigEntryState.LOADED, [])
        assert await _per_day(hass) == _june(13, 19)
        await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.freeze_time(NOW)
async def test_a_backfill_with_a_rejected_token_asks_for_a_new_one(
    recorder_mock: object,
    hass: HomeAssistant,
    coordinator: MojElektroDataUpdateCoordinator,
    api: Api,
) -> None:
    entry = coordinator.config_entry
    assert entry is not None
    issues = ir.async_get(hass)
    api.errors[date(2026, 6, 10)] = AuthError("expired")
    with patch.object(entry, "async_start_reauth") as reauth:
        await coordinator.async_backfill_from(date(2026, 6, 10))
        reauth.assert_called_once()
        api.errors.clear()
        coordinator.dispatcher = AsyncMock()
        coordinator.dispatcher.dispatch.side_effect = ConfigEntryAuthFailed("InfluxDB")
        await coordinator.async_backfill_from(date(2026, 6, 10))
        reauth.assert_called_once()  # InfluxDB's token is a repair, not reauth
    assert issues.async_get_issue(DOMAIN, influxdb_issue_id(entry.entry_id)) is not None

    await async_remove_entry(hass, entry)
    assert issues.async_get_issue(DOMAIN, backfill_issue_id(entry.entry_id)) is None


@pytest.mark.freeze_time(NOW)
@pytest.mark.parametrize("status", [429, 503])
async def test_a_busy_or_broken_api_fails_the_sync_without_a_traceback(
    coordinator: MojElektroDataUpdateCoordinator,
    api: Api,
    caplog: pytest.LogCaptureFixture,
    status: int,
) -> None:
    api.errors[date(2026, 6, 13)] = MojElektroError("later", status_code=status)
    await coordinator.async_refresh()
    assert isinstance(coordinator.last_exception, UpdateFailed)
    assert coordinator.last_synced_end == {}
    assert not [r for r in caplog.records if r.levelno >= logging.ERROR and r.exc_info]
    await coordinator.async_shutdown()


@pytest.mark.freeze_time(NOW)
async def test_a_sync_waits_for_a_running_backfill(
    coordinator: MojElektroDataUpdateCoordinator, api: Api
) -> None:
    reached, go_on = asyncio.Event(), asyncio.Event()
    fetch = api.get_meter_readings

    async def slow(*args: Any, **kwargs: Any) -> dict[str, Any]:
        reached.set()
        await go_on.wait()
        return await fetch(*args, **kwargs)

    with patch.object(api, "get_meter_readings", slow):
        backfill = asyncio.create_task(coordinator.async_backfill_from(date(2026, 6, 1)))
        await reached.wait()
        sync = asyncio.create_task(coordinator._async_update_data())
        await asyncio.sleep(0)
        assert api.windows == []
        go_on.set()
        await asyncio.gather(backfill, sync)
    assert [start for start, _ in api.windows] == [date(2026, 6, 1), date(2026, 6, 13)]


@pytest.mark.freeze_time(NOW)
async def test_a_register_read_again_keeps_one_anchor(
    recorder_mock: object, hass: HomeAssistant
) -> None:
    """Earlier history of a daily register gets the zero-change row, the later rows none."""
    sink = StatisticsSink(hass)

    def closing(first: date, count: int) -> list[Any]:
        return [
            {
                "timestamp": _midnight(first + timedelta(days=i + 1)).isoformat(),
                "value": str(1000 + (first + timedelta(days=i)).toordinal()),
            }
            for i in range(count)
        ]

    await sink.write(METER, REGISTER, closing(date(2026, 6, 10), 3))
    await sink.write(METER, REGISTER, closing(date(2026, 6, 13), 2))
    window = (date(2026, 6, 1), date(2026, 6, 15))
    await sink.write(METER, REGISTER, closing(date(2026, 6, 1), 14), replace_window=window)
    rows = await _rows(hass, "a_plus_t0")
    assert [hour for hour, _ in rows] == [
        _midnight(date(2026, 5, 31) + timedelta(days=i)) for i in range(15)
    ]
    changes = [after[1] - before[1] for before, after in pairwise(rows)]
    assert changes == [0.0] + [1.0] * 13
