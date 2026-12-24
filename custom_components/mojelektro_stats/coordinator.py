"""DataUpdateCoordinator for the Moj Elektro Stats integration.

Polls once per day at 06:00 local time (the trigger is registered in
`async_setup_entry`). Per-usage-point window `[last_synced_end, cutoff)` where
`cutoff = now - 4h` (the API publishes prior-day data; recent intervals may
still be unstable), and at least the last `REREAD_DAYS`: a day Moj Elektro had not
published yet, or corrected since, is picked up by a later sync. Half-open at the
upper end; first sync starts `backfill_days` before the cutoff.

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
    REREAD_DAYS,
    SYNC_CUTOFF_HOURS,
)
from custom_components.mojelektro_stats.dispatcher import Dispatcher
from custom_components.mojelektro_stats.sinks import RawSink
from custom_components.mojelektro_stats.sync_store import SyncStore, stored_from
from mojelektro_api import (
    BY_NAME,
    AuthError,
    MojElektroClient,
    MojElektroError,
    NotFoundError,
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


BACKFILL_STOPPED_ISSUE: Final = "backfill_stopped"
"""The repair raised when a manual backfill stops early: it names the day to continue from."""


def backfill_issue_id(entry_id: str) -> str:
    """The stopped backfill's per-entry issue id."""
    return f"{BACKFILL_STOPPED_ISSUE}_{entry_id}"


class MojElektroDataUpdateCoordinator(KitCoordinator[None]):
    # Set by async_setup_entry: owns the HTTP clients and the raw database, closed on unload.
    runtime_stack: AsyncExitStack
    raw: RawSink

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
        # A sync and a manual backfill both read stored sums and write new ones: one at a time.
        self._write_lock = asyncio.Lock()

    def _advance(self, gsrn: str, end: date) -> None:
        """A point is synced up to `end`: saved shortly after (and at shutdown at the latest)."""
        self.last_synced_end[gsrn] = end
        if self._store is not None:
            self._store.async_delay_save(
                lambda: keep_unknown(self._stored, stored_from(self.last_synced_end)),
                _SAVE_DELAY_S,
            )

    async def _async_update_data(self) -> None:
        async with self._write_lock:
            await self._sync()

    async def _sync(self) -> None:
        now = dt_util.utcnow()
        cutoff_dt = now - timedelta(hours=SYNC_CUTOFF_HOURS)
        end_date = cutoff_dt.date()
        failures: list[BaseException] = []

        async def fetch_one(up: Mapping[str, Any]) -> None:
            gsrn = up[CONF_IDENTIFIKATOR]
            routing = up.get(CONF_ROUTING, {})
            synced_end = self.last_synced_end.get(gsrn)
            if synced_end is None:
                start_date = end_date - timedelta(days=self.backfill_days)
            elif synced_end < end_date:
                start_date = min(synced_end, end_date - timedelta(days=REREAD_DAYS))
            else:
                return  # synced today already (a restart or reload)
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
                except MojElektroError as exc:  # no connection, 400, 429, 5xx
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

        The first chunk that fails stops it: what is stored after that stays, and a
        repair tells the user the day to continue from.

        Returns the number of API requests issued (one per (point, chunk)).
        """
        try:
            await self._write_lock.acquire()
        except asyncio.CancelledError:  # Home Assistant stops while this waits its turn
            self._backfill_stopped(start, start)
            raise
        try:
            return await self._backfill(start)
        finally:
            self._write_lock.release()

    async def _backfill(self, start: date) -> int:
        end_date = (dt_util.utcnow() - timedelta(hours=SYNC_CUTOFF_HOURS)).date()
        requests = 0
        points = [
            (up[CONF_IDENTIFIKATOR], routing, options)
            for up in self.usage_points
            if (options := _routing_to_options(routing := up.get(CONF_ROUTING, {})))
        ]
        for index, (gsrn, routing, options) in enumerate(points, start=1):
            for chunk_start, chunk_end in _chunk_window(start, end_date, MAX_FETCH_WINDOW_DAYS):
                requests += 1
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
                except (Exception, asyncio.CancelledError) as exc:
                    self._log_backfill_stopped(gsrn, chunk_start, exc)
                    # The points after this one have nothing yet: they need it from the start.
                    self._backfill_stopped(start, chunk_start if index == len(points) else start)
                    if isinstance(exc, asyncio.CancelledError):  # Home Assistant stops
                        raise
                    return requests
        self._backfill_completed(start)
        return requests

    def _log_backfill_stopped(self, gsrn: str, day: date, error: BaseException) -> None:
        """Log why, and ask for a new token when that is the reason."""
        if isinstance(error, asyncio.CancelledError):
            _LOGGER.warning("The backfill of %s was interrupted at %s", gsrn, day)
            return
        expected = isinstance(error, (MojElektroError, ConfigEntryAuthFailed, TimeoutError))
        _LOGGER.error(
            "The backfill of %s stopped at %s: %s",
            gsrn,
            day,
            error or type(error).__name__,
            exc_info=None if expected else error,
        )
        if (entry := self.config_entry) is None:
            return
        if isinstance(error, AuthError):
            entry.async_start_reauth(self.hass)
        elif isinstance(error, ConfigEntryAuthFailed):  # InfluxDB's token, as in a sync
            self._raise_influxdb_issue()

    def _backfill_stopped(self, start: date, day: date) -> None:
        """Raise the repair: a backfill from `start` is to be continued from `day`, or from the
        day an earlier one stopped at when this one started after that."""
        if (entry := self.config_entry) is None:
            return
        earlier = self._backfill_missing_from()
        missing_from = earlier if earlier and earlier < start.isoformat() else day.isoformat()
        ir.async_create_issue(
            self.hass,
            DOMAIN,
            backfill_issue_id(entry.entry_id),
            is_fixable=False,
            is_persistent=True,  # the days are still missing after a restart
            severity=ir.IssueSeverity.WARNING,
            translation_key=BACKFILL_STOPPED_ISSUE,
            translation_placeholders={"name": entry.title, "date": missing_from},
            data={"date": missing_from},
        )

    def _backfill_completed(self, start: date) -> None:
        """Clear the repair, unless this backfill started after the day the last one stopped at."""
        missing_from = self._backfill_missing_from()
        if missing_from and start.isoformat() <= missing_from and (entry := self.config_entry):
            ir.async_delete_issue(self.hass, DOMAIN, backfill_issue_id(entry.entry_id))

    def _backfill_missing_from(self) -> str | None:
        """The day (ISO) the repair names; None without a repair."""
        if (entry := self.config_entry) is None:
            return None
        issue = ir.async_get(self.hass).async_get_issue(DOMAIN, backfill_issue_id(entry.entry_id))
        return None if issue is None else str((issue.data or {}).get("date"))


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
