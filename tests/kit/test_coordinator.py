"""_kit/coordinator.py: backoff after failures, a quota across restarts, logging an outage once,
and an auth error starting reauth instead of a retry."""

from __future__ import annotations

from datetime import timedelta
import importlib
import logging
from typing import Any
from unittest.mock import patch

from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import UpdateFailed
import pytest
from pytest_homeassistant.common import MockConfigEntry, async_fire_time_changed

from .plugin import component_domain

kit = importlib.import_module(f"custom_components.{component_domain()}._kit.coordinator")

NO_JITTER = kit.Backoff(first=timedelta(seconds=30), longest=timedelta(minutes=4), jitter=0)


class Polled(kit.KitCoordinator[int]):  # type: ignore[misc,name-defined]
    """Answers from `answers`: an int is the data, an exception is raised."""

    answers: list[Any]
    calls = 0

    async def _async_update_data(self) -> int:
        self.calls += 1
        answer = self.answers.pop(0) if self.answers else 0
        if isinstance(answer, Exception):
            raise answer
        return int(answer)


def _coordinator(
    hass: HomeAssistant,
    answers: list[Any],
    *,
    interval: timedelta | None = timedelta(hours=1),
    quota: Any = None,
) -> Any:
    entry = MockConfigEntry(domain=component_domain(), title="test")
    entry.add_to_hass(hass)
    coordinator = Polled(
        hass, entry, name="test", update_interval=interval, backoff=NO_JITTER, quota=quota
    )
    coordinator.answers = list(answers)
    coordinator.async_add_listener(lambda: None)  # as an entity would
    return coordinator


async def _wait(hass: HomeAssistant, freezer: FrozenDateTimeFactory, delay: timedelta) -> None:
    freezer.tick(delay)
    async_fire_time_changed(hass)
    await hass.async_block_till_done()


@pytest.mark.parametrize("interval", [timedelta(hours=1), None])
async def test_failures_back_off_and_a_success_goes_back_to_the_interval(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, interval: timedelta | None
) -> None:
    down = UpdateFailed("down")
    coordinator = _coordinator(hass, [down, down, down, 7], interval=interval)
    await coordinator.async_refresh()
    assert (coordinator.calls, coordinator.failures) == (1, 1)
    await _wait(hass, freezer, timedelta(seconds=30))
    await _wait(hass, freezer, timedelta(seconds=59))  # the second wait is 60 s
    assert coordinator.calls == 2
    await _wait(hass, freezer, timedelta(seconds=1))
    assert coordinator.calls == 3
    await _wait(hass, freezer, timedelta(minutes=2))
    assert (coordinator.calls, coordinator.data, coordinator.failures) == (4, 7, 0)

    await _wait(hass, freezer, timedelta(minutes=10))
    assert coordinator.calls == 4  # back to the interval (or to no schedule at all)
    if interval is not None:
        await _wait(hass, freezer, interval)
        assert coordinator.calls == 5
    await coordinator.async_shutdown()


async def test_retry_after_and_an_interval_shorter_than_the_backoff(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    coordinator = _coordinator(hass, [UpdateFailed("busy", retry_after=600), 1])
    await coordinator.async_refresh()
    await _wait(hass, freezer, timedelta(seconds=599))
    assert coordinator.calls == 1
    await _wait(hass, freezer, timedelta(seconds=1))
    assert coordinator.calls == 2

    short = _coordinator(hass, [UpdateFailed("down")] * 9, interval=timedelta(seconds=20))
    await short.async_refresh()
    await _wait(hass, freezer, timedelta(seconds=20))
    assert short.calls == 2  # the interval came before the backoff's 30 s
    await coordinator.async_shutdown()
    await short.async_shutdown()


async def test_an_auth_error_starts_reauth_and_is_not_retried(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    coordinator = _coordinator(hass, [ConfigEntryAuthFailed("expired")])
    with patch.object(type(coordinator.config_entry), "async_start_reauth_if_available") as reauth:
        await coordinator.async_refresh()
    reauth.assert_called_once()
    await _wait(hass, freezer, timedelta(minutes=30))
    assert coordinator.calls == 1
    await coordinator.async_shutdown()


async def test_an_outage_is_logged_once_and_its_end_once(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, caplog: pytest.LogCaptureFixture
) -> None:
    down = UpdateFailed("down")
    coordinator = _coordinator(hass, [down, down, down, 1, 2])
    caplog.set_level(logging.INFO)
    await coordinator.async_refresh()
    for seconds in (30, 60, 120):
        await _wait(hass, freezer, timedelta(seconds=seconds))
    assert coordinator.calls == 4
    messages = [r.getMessage() for r in caplog.records if r.name == kit.__name__]
    assert sum("Error fetching test data" in m for m in messages) == 1
    assert sum("recovered" in m for m in messages) == 1
    await coordinator.async_shutdown()


async def test_a_quota_pauses_until_the_next_window_and_survives_a_restart(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    hass_storage: dict[str, Any],
    caplog: pytest.LogCaptureFixture,
) -> None:
    freezer.move_to("2026-12-05T22:00:00+00:00")
    quota = kit.Quota(calls=2, per=timedelta(days=1))
    coordinator = _coordinator(hass, [1, 2, 3], interval=timedelta(minutes=30), quota=quota)
    await coordinator._async_load_quota()
    await coordinator.async_refresh()
    await _wait(hass, freezer, timedelta(minutes=30))
    assert (coordinator.calls, coordinator.data, coordinator.quota_left) == (2, 2, 0)

    await _wait(hass, freezer, timedelta(minutes=30))
    await _wait(hass, freezer, timedelta(minutes=30))
    assert (coordinator.calls, coordinator.data) == (2, 2)  # paused, the data kept
    paused = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
    paused = [m for m in paused if "updates per" in m]
    assert paused == ["test: 2 updates per day are used up; the next update is in 1:00:00"]

    await coordinator.async_shutdown()  # a restart: the count is saved
    key = kit.quota_store_key(component_domain(), coordinator.config_entry.entry_id)
    assert hass_storage[key]["data"] == {"window": "2026-12-05T00:00:00+00:00", "used": 2}
    again = _coordinator(hass, [4], interval=timedelta(minutes=30), quota=quota)
    again._quota_store = kit.QuotaStore(hass, key)
    await again._async_load_quota()
    await again.async_refresh()
    assert again.calls == 0  # still the same day

    await _wait(hass, freezer, timedelta(hours=1))  # midnight UTC: a new window
    assert (again.calls, again.data, again.quota_left) == (1, 4, 1)
    await again.async_shutdown()


def test_backoff_grows_up_to_the_longest_wait() -> None:
    assert [NO_JITTER.delay(n) for n in range(1, 7)] == [30, 60, 120, 240, 240, 240]
    jittered = kit.Backoff(first=timedelta(seconds=100), jitter=0.1)
    assert all(90 <= jittered.delay(1) <= 110 for _ in range(50))
