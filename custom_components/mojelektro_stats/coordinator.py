"""DataUpdateCoordinator for the Moj Elektro Stats integration.

Polls once per day at 06:00 local time (the trigger is registered in
`async_setup_entry`). Per-usage-point window `[last_synced_end, cutoff)` where
`cutoff = now - 4h` (the API publishes prior-day data; recent intervals may
still be unstable). Half-open at the upper end; first sync starts
`backfill_days` before the cutoff.

Per-point error isolation: a fetch failure on one usage point does not stop
the others, but the coordinator surfaces an `UpdateFailed` at the end if any
point failed. `last_synced_end` for a point only advances after its dispatch
completes without errors — so retries are idempotent — and is saved (sync_store.py), so a
restart or reload goes on from there.

A failed scheduled sync is tried again after 15 minutes, then 30, 1, 2 and 4 hours
(RETRY_DELAYS), not a day later; an expired token is not retried (Home Assistant asks for a new
one). DataUpdateCoordinator logs the outage once and its end once.
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterator, Mapping
from contextlib import AsyncExitStack
from datetime import date, datetime, timedelta
import logging
from typing import Any, Final

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from custom_components.mojelektro_stats import (
    _bootstrap,  # noqa: F401  # pyright: ignore[reportUnusedImport]
)
from custom_components.mojelektro_stats._kit.store import keep_unknown
from custom_components.mojelektro_stats.const import (
    CONF_IDENTIFIKATOR,
    CONF_ROUTING,
    DEFAULT_BACKFILL_DAYS,
    DOMAIN,
    MAX_FETCH_WINDOW_DAYS,
    SYNC_CUTOFF_HOURS,
)
from custom_components.mojelektro_stats.dispatcher import Dispatcher
from custom_components.mojelektro_stats.sync_store import SyncStore, stored_from
from mojelektro_api import (
    BY_NAME,
    AuthError,
    InvalidRequestError,
    MojElektroClient,
    NotFoundError,
    TransportError,
)

_LOGGER: Final = logging.getLogger(__name__)
_PER_POINT_TIMEOUT_S: Final = 60
RETRY_DELAYS: Final = tuple(timedelta(minutes=minutes) for minutes in (15, 30, 60, 120, 240))
"""After a failed scheduled sync: when to try again, one after the other."""
_SAVE_DELAY_S: Final = 1


class MojElektroDataUpdateCoordinator(DataUpdateCoordinator[None]):
    # Set by async_setup_entry: owns the HTTP clients, closed on unload.
    runtime_stack: AsyncExitStack

    def __init__(
        self,
        hass: HomeAssistant,
        *,
        client: MojElektroClient,
        usage_points: list[Mapping[str, Any]],
        dispatcher: Dispatcher,
        last_synced_end: Mapping[str, date] | None = None,
        backfill_days: int = DEFAULT_BACKFILL_DAYS,
        config_entry: ConfigEntry | None = None,
        store: SyncStore | None = None,
        stored: Mapping[str, Any] | None = None,
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            # Explicitly: Home Assistant no longer looks it up from the context.
            config_entry=config_entry,
            name=DOMAIN,
            # No relative interval: refreshes are driven by a fixed 06:00 local
            # wall-clock trigger registered in async_setup_entry.
            update_interval=None,
        )
        self.client = client
        self.usage_points = list(usage_points)
        self.dispatcher = dispatcher
        self.last_synced_end: dict[str, date] = dict(last_synced_end or {})
        self.backfill_days = backfill_days
        self._store = store
        self._stored = stored
        self._retries = 0
        self._unsub_retry: CALLBACK_TYPE | None = None

    def _advance(self, gsrn: str, end: date) -> None:
        """A point is synced up to `end`: saved shortly after (and at shutdown at the latest)."""
        self.last_synced_end[gsrn] = end
        if self._store is not None:
            self._store.async_delay_save(
                lambda: keep_unknown(self._stored, stored_from(self.last_synced_end)),
                _SAVE_DELAY_S,
            )

    async def async_sync(self, *, retry: bool = False) -> None:
        """A scheduled sync (or, with `retry`, its next try): on failure, try again after the
        next of RETRY_DELAYS; after the last one, the next scheduled sync takes over."""
        self.async_cancel_retry()
        if not retry:
            self._retries = 0
        await self.async_refresh()
        if self.last_update_success or isinstance(self.last_exception, ConfigEntryAuthFailed):
            self._retries = 0
            return
        if self._retries >= len(RETRY_DELAYS):
            _LOGGER.warning("Sync still failing; the next scheduled sync tries again")
            return
        delay = RETRY_DELAYS[self._retries]
        self._retries += 1
        _LOGGER.info("Sync failed; trying again in %s", delay)
        self._unsub_retry = async_call_later(self.hass, delay, self._retry)

    @callback
    def _retry(self, _now: datetime) -> None:
        self._unsub_retry = None
        self.hass.async_create_task(self.async_sync(retry=True), "mojelektro_stats sync retry")

    @callback
    def async_cancel_retry(self) -> None:
        if self._unsub_retry is not None:
            self._unsub_retry()
            self._unsub_retry = None

    async def _async_update_data(self) -> None:
        now = dt_util.utcnow()
        cutoff_dt = now - timedelta(hours=SYNC_CUTOFF_HOURS)
        end_date = cutoff_dt.date()
        failures: list[BaseException] = []

        async def fetch_one(up: Mapping[str, Any]) -> None:
            gsrn = up[CONF_IDENTIFIKATOR]
            routing = up.get(CONF_ROUTING, {})
            start_date = (
                self.last_synced_end.get(gsrn)
                or (cutoff_dt - timedelta(days=self.backfill_days)).date()
            )
            if start_date >= end_date:
                return
            options = _routing_to_options(routing)
            if not options:
                self._advance(gsrn, end_date)
                return

            for chunk_start, chunk_end in _chunk_window(
                start_date, end_date, MAX_FETCH_WINDOW_DAYS
            ):
                try:
                    async with asyncio.timeout(_PER_POINT_TIMEOUT_S):
                        readings = await self.client.get_meter_readings(
                            gsrn, chunk_start, chunk_end, options=options
                        )
                except AuthError as exc:
                    raise ConfigEntryAuthFailed from exc
                except NotFoundError:
                    _LOGGER.warning("Usage point %s not found; skipping this cycle", gsrn)
                    return
                except (TransportError, InvalidRequestError) as exc:
                    _LOGGER.warning(
                        "Error fetching %s for %s..%s: %s",
                        gsrn,
                        chunk_start,
                        chunk_end,
                        exc,
                    )
                    failures.append(exc)
                    return

                try:
                    await self.dispatcher.dispatch(gsrn, readings, dict(routing))
                except Exception as exc:
                    _LOGGER.exception("Sink failure for %s", gsrn)
                    failures.append(exc)
                    return

                # Advance per chunk so a failure halfway through a long backfill
                # preserves progress and the next cycle resumes from here.
                self._advance(gsrn, chunk_end)

        if self.usage_points:
            await asyncio.gather(
                *(fetch_one(up) for up in self.usage_points), return_exceptions=False
            )

        if failures:
            raise UpdateFailed(str(failures[0]))

    async def async_backfill_from(self, start: date) -> int:
        """Manual backfill triggered from the OptionsFlow.

        Re-fetches every routed reading type for every usage point from `start`
        up to the current cutoff and dispatches through the configured sinks.
        Each chunk clears existing sink data in that window before re-import so
        stale or corrected API values replace what was stored earlier.
        Deliberately does NOT touch `last_synced_end` — this is an out-of-band
        operation that should not perturb the regular daily-sync cursor.

        Returns the number of API requests issued (one per (point, chunk))
        so the OptionsFlow can show a confirmation.
        """
        now = dt_util.utcnow()
        cutoff_dt = now - timedelta(hours=SYNC_CUTOFF_HOURS)
        end_date = cutoff_dt.date()
        if start >= end_date:
            return 0
        requests = 0
        for up in self.usage_points:
            gsrn = up[CONF_IDENTIFIKATOR]
            routing = up.get(CONF_ROUTING, {})
            options = _routing_to_options(routing)
            if not options:
                continue
            for chunk_start, chunk_end in _chunk_window(start, end_date, MAX_FETCH_WINDOW_DAYS):
                try:
                    async with asyncio.timeout(_PER_POINT_TIMEOUT_S):
                        readings = await self.client.get_meter_readings(
                            gsrn, chunk_start, chunk_end, options=options
                        )
                    await self.dispatcher.dispatch(
                        gsrn,
                        readings,
                        dict(routing),
                        replace_window=(chunk_start, chunk_end),
                    )
                except (
                    AuthError,
                    NotFoundError,
                    TransportError,
                    InvalidRequestError,
                ) as exc:
                    _LOGGER.warning(
                        "Backfill chunk %s..%s failed for %s: %s",
                        chunk_start,
                        chunk_end,
                        gsrn,
                        exc,
                    )
                requests += 1
        return requests


def _chunk_window(start: date, end: date, max_days: int) -> Iterator[tuple[date, date]]:
    cursor = start
    while cursor < end:
        chunk_end = min(cursor + timedelta(days=max_days), end)
        yield (cursor, chunk_end)
        cursor = chunk_end


def _routing_to_options(routing: Mapping[str, list[str]]) -> list[str]:
    """Translate the user's routing (keyed by ReadingTypeInfo.name) into the
    list of raw `ReadingType=...` codes to pass into `get_meter_readings`.

    A reading type with an empty sink list is omitted (nothing to fetch).
    """
    out: list[str] = []
    for name, sinks in routing.items():
        if not sinks:
            continue
        info = BY_NAME.get(name)
        if info is None:
            continue
        out.append(info.code.value)
    return out
