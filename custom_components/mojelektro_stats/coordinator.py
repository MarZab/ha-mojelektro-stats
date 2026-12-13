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

A failed sync is tried again after 15 minutes, then 30, 1, 2 and every 4 hours until one
succeeds (the kit's KitCoordinator with BACKOFF), not a day later; an expired token is not retried
(Home Assistant asks for a new one). DataUpdateCoordinator logs the outage once and its end once.
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterator, Mapping
from contextlib import AsyncExitStack
from datetime import date, timedelta
import logging
from typing import Any, Final

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.update_coordinator import UpdateFailed
from homeassistant.util import dt as dt_util

from custom_components.mojelektro_stats import (
    _bootstrap,  # noqa: F401  # pyright: ignore[reportUnusedImport]
)
from custom_components.mojelektro_stats._kit.coordinator import Backoff, KitCoordinator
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
BACKOFF: Final = Backoff(first=timedelta(minutes=15), longest=timedelta(hours=4))
"""After a failed sync: 15 and 30 minutes, 1 and 2 hours, then every 4 hours (give or take a
tenth, so that installations do not all ask at once)."""
_SAVE_DELAY_S: Final = 1

INFLUXDB_AUTH_ISSUE: Final = "influxdb_auth"
"""The repair raised when the InfluxDB sink's token is rejected. One issue per entry
(``influxdb_auth_<entry_id>``); the translations live under this key (repairs.py)."""


def influxdb_issue_id(entry_id: str) -> str:
    """The repair's per-entry issue id. Shared with repairs.py."""
    return f"{INFLUXDB_AUTH_ISSUE}_{entry_id}"


class MojElektroDataUpdateCoordinator(KitCoordinator[None]):
    # Set by async_setup_entry: owns the HTTP clients, closed on unload.
    runtime_stack: AsyncExitStack

    def __init__(
        self,
        hass: HomeAssistant,
        config_entry: ConfigEntry,
        *,
        client: MojElektroClient,
        usage_points: list[Mapping[str, Any]],
        dispatcher: Dispatcher,
        last_synced_end: Mapping[str, date] | None = None,
        backfill_days: int = DEFAULT_BACKFILL_DAYS,
        store: SyncStore | None = None,
        stored: Mapping[str, Any] | None = None,
    ) -> None:
        super().__init__(
            hass,
            config_entry,
            name=DOMAIN,
            # No relative interval: refreshes are driven by a fixed 06:00 local
            # wall-clock trigger registered in async_setup_entry.
            update_interval=None,
            backoff=BACKOFF,
            logger=_LOGGER,
        )
        self.client = client
        self.usage_points = list(usage_points)
        self.dispatcher = dispatcher
        self.last_synced_end: dict[str, date] = dict(last_synced_end or {})
        self.backfill_days = backfill_days
        self._store = store
        self._stored = stored

    def _advance(self, gsrn: str, end: date) -> None:
        """A point is synced up to `end`: saved shortly after (and at shutdown at the latest)."""
        self.last_synced_end[gsrn] = end
        if self._store is not None:
            self._store.async_delay_save(
                lambda: keep_unknown(self._stored, stored_from(self.last_synced_end)),
                _SAVE_DELAY_S,
            )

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
                except ConfigEntryAuthFailed as exc:
                    # A sink (InfluxDB) rejected its token. That token is in the entry's
                    # options, not its connection, so this is a repair the user fixes by
                    # re-entering it (repairs.py) — not Home Assistant reauth, which asks for
                    # the Moj Elektro token. Fail the cycle so it backs off and retries.
                    _LOGGER.warning("A sink rejected its credentials for %s: %s", gsrn, exc)
                    self._raise_influxdb_issue()
                    failures.append(exc)
                    return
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

        # A clean cycle means the sink took its token: clear any outstanding repair.
        if (entry := self.config_entry) is not None:
            ir.async_delete_issue(self.hass, DOMAIN, influxdb_issue_id(entry.entry_id))

    def _raise_influxdb_issue(self) -> None:
        """Raise the fixable repair for a rejected InfluxDB token (repairs.py fixes it)."""
        entry = self.config_entry
        if entry is None:
            return
        ir.async_create_issue(
            self.hass,
            DOMAIN,
            influxdb_issue_id(entry.entry_id),
            is_fixable=True,
            severity=ir.IssueSeverity.ERROR,
            translation_key=INFLUXDB_AUTH_ISSUE,
            translation_placeholders={"name": entry.title},
            data={"entry_id": entry.entry_id},
        )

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


type MojElektroConfigEntry = ConfigEntry[MojElektroDataUpdateCoordinator]
"""A loaded entry's runtime_data is its coordinator."""
