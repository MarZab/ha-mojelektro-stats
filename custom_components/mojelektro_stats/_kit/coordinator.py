"""Polling a device or service: Home Assistant's DataUpdateCoordinator, with what it leaves to each
integration.

    class ExampleCoordinator(KitCoordinator[Status]):
        async def _async_update_data(self) -> Status:
            try:
                return await self.client.async_status()
            except AuthError as err:
                raise ConfigEntryAuthFailed from err      # Home Assistant asks for a new token
            except TransportError as err:
                raise UpdateFailed(str(err)) from err

    coordinator = ExampleCoordinator(
        hass, entry, name=DOMAIN, update_interval=timedelta(minutes=5),
        quota=Quota(calls=100, per=timedelta(days=1)),
    )
    await coordinator.async_config_entry_first_refresh()

Home Assistant's coordinator already logs an outage once and its end once, honours
`UpdateFailed(retry_after=seconds)`, and starts reauth on ConfigEntryAuthFailed. The kit adds:

- backoff: after a failure the next try comes sooner than the next update (30 s, 1, 2, 4 min, ...
  up to `Backoff.longest`, never later than the normal update), also for a coordinator without
  an update interval that the integration refreshes itself (a daily job);
- a quota: at most `calls` refreshes per window (a day starts at midnight UTC), counted across
  restarts in `.storage/<domain>.<entry id>.quota`; when it is spent, polling pauses until the
  next window, entities keep their last values, and the pause is logged once per window.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
import logging
import random
from typing import Any, Final

from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.core import CALLBACK_TYPE, HassJob, HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryError
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator
from homeassistant.util import dt as dt_util

from .store import VersionedStore, keep_unknown

_LOGGER = logging.getLogger(__name__)
_EPOCH: Final = datetime(1970, 1, 1, tzinfo=dt_util.UTC)


@dataclass(frozen=True)
class Backoff:
    """The wait before try n after failures: first * factor**(n - 1), at most `longest`, give or
    take `jitter` (a share of it), so that many installations do not all retry at once."""

    first: timedelta = timedelta(seconds=30)
    factor: float = 2
    longest: timedelta = timedelta(hours=1)
    jitter: float = 0.1

    def delay(self, failures: int) -> float:
        seconds = min(
            self.first.total_seconds() * self.factor ** max(failures - 1, 0),
            self.longest.total_seconds(),
        )
        return seconds * (1 + random.uniform(-self.jitter, self.jitter))


DEFAULT_BACKOFF: Final = Backoff()


@dataclass(frozen=True)
class Quota:
    """At most `calls` refreshes per window of `per`; windows start at whole multiples of `per`
    since 1970 UTC (a day at midnight UTC, an hour on the hour)."""

    calls: int
    per: timedelta

    def window(self, now: datetime) -> tuple[datetime, datetime]:
        size = self.per.total_seconds()
        start = _EPOCH + timedelta(seconds=(now - _EPOCH).total_seconds() // size * size)
        return start, start + self.per


class QuotaStore(VersionedStore[dict[str, Any]]):
    """{"window": the window's start (ISO), "used": refreshes in it}."""

    VERSION = 1
    MINOR_VERSION = 1


def _period(per: timedelta) -> str:
    for unit, seconds in (("day", 86400), ("hour", 3600), ("minute", 60)):
        count, rest = divmod(per.total_seconds(), seconds)
        if not rest:
            return unit if count == 1 else f"{int(count)} {unit}s"
    return str(per)


def quota_store_key(domain: str, entry_id: str) -> str:
    """The quota's Store key: pass it to async_remove_data(entry_stores=...)."""
    return f"{domain}.{entry_id}.quota"


class KitCoordinator[T](DataUpdateCoordinator[T]):
    """A DataUpdateCoordinator of one config entry, with backoff and an optional quota."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        *,
        name: str,
        update_interval: timedelta | None,
        backoff: Backoff | None = DEFAULT_BACKOFF,
        quota: Quota | None = None,
        logger: logging.Logger = _LOGGER,
        **kwargs: Any,
    ) -> None:
        super().__init__(
            hass,
            logger,
            config_entry=entry,
            name=name,
            update_interval=update_interval,
            **kwargs,
        )
        self.backoff = backoff
        self.quota = quota
        self.failures = 0
        self._unsub_retry: CALLBACK_TYPE | None = None
        self._quota_store = QuotaStore(hass, quota_store_key(entry.domain, entry.entry_id))
        self._quota_loaded = False
        self._quota_stored: dict[str, Any] | None = None
        self._quota_window: datetime | None = None
        self._quota_used = 0
        self._quota_logged: datetime | None = None

    async def async_config_entry_first_refresh(self) -> None:
        if self.quota is not None:
            await self._async_load_quota()
        await super().async_config_entry_first_refresh()

    async def async_shutdown(self) -> None:
        """Unload or stop: no more retries, and the quota's count is written now."""
        self._async_cancel_retry()
        if self.quota is not None and self._quota_window is not None:
            await self._quota_store.async_save(self._quota_data())
        await super().async_shutdown()

    @property
    def quota_left(self) -> int | None:
        """Refreshes left in this window; None without a quota."""
        if self.quota is None:
            return None
        start, _ = self.quota.window(dt_util.utcnow())
        used = self._quota_used if self._quota_window == start else 0
        return max(self.quota.calls - used, 0)

    async def _async_refresh(
        self,
        log_failures: bool = True,
        raise_on_auth_failed: bool = False,
        scheduled: bool = False,
        raise_on_entry_error: bool = False,
    ) -> None:
        if self.quota is not None:
            if not self._quota_loaded:  # refreshed without async_config_entry_first_refresh
                await self._async_load_quota()
            now = dt_util.utcnow()
            start, end = self.quota.window(now)
            if self._quota_window != start:
                self._quota_window, self._quota_used = start, 0
            if self._quota_used >= self.quota.calls:
                self._async_pause(start, end - now)
                return
            self._quota_used += 1
            self._quota_store.async_delay_save(self._quota_data, 1)
        await super()._async_refresh(
            log_failures=log_failures,
            raise_on_auth_failed=raise_on_auth_failed,
            scheduled=scheduled,
            raise_on_entry_error=raise_on_entry_error,
        )

    @callback
    def _async_refresh_finished(self) -> None:
        """After every refresh: count failures and, after one, try again sooner than the next
        update would."""
        self._async_cancel_retry()
        if self.last_update_success:
            self.failures = 0
            return
        error = self.last_exception
        if (
            self.backoff is None
            or isinstance(error, (ConfigEntryAuthFailed, ConfigEntryError, NotImplementedError))
            or self.config_entry is None
            or self.config_entry.state is ConfigEntryState.SETUP_IN_PROGRESS  # setup retries
            or self.hass.is_stopping
        ):
            return
        self.failures += 1
        delay = getattr(error, "retry_after", None) or self.backoff.delay(self.failures)
        interval = self.update_interval.total_seconds() if self.update_interval else None
        if interval is not None and delay >= interval:
            return  # the normal update comes first
        self._async_unsub_refresh()
        self._unsub_retry = async_call_later(self.hass, delay, self._retry_job)

    @property
    def _retry_job(self) -> HassJob[[datetime], None]:
        return HassJob(self._async_retry, f"{self.name} retry", cancel_on_shutdown=True)

    @callback
    def _async_retry(self, _now: datetime) -> None:
        self._unsub_retry = None
        if self.config_entry is not None:
            self.config_entry.async_create_background_task(
                self.hass, self._async_refresh(scheduled=True), f"{self.name} retry"
            )

    @callback
    def _async_cancel_retry(self) -> None:
        if self._unsub_retry is not None:
            self._unsub_retry()
            self._unsub_retry = None

    @callback
    def _async_pause(self, window: datetime, wait: timedelta) -> None:
        """The quota is spent: no refresh until the next window."""
        if self._quota_logged != window:
            self._quota_logged = window
            self.logger.warning(
                "%s: %s updates per %s are used up; the next update is in %s",
                self.name,
                self.quota.calls if self.quota else 0,
                _period(self.quota.per) if self.quota else "",
                timedelta(seconds=round(wait.total_seconds())),
            )
        self._async_cancel_retry()
        self._async_unsub_refresh()
        self._unsub_retry = async_call_later(self.hass, wait, self._retry_job)

    async def _async_load_quota(self) -> None:
        self._quota_loaded = True
        self._quota_stored = await self._quota_store.async_load()
        stored = self._quota_stored or {}
        try:
            self._quota_window = datetime.fromisoformat(stored["window"])
            self._quota_used = int(stored["used"])
        except KeyError, TypeError, ValueError:
            self._quota_window, self._quota_used = None, 0

    def _quota_data(self) -> dict[str, Any]:
        window = self._quota_window.isoformat() if self._quota_window else None
        return keep_unknown(self._quota_stored, {"window": window, "used": self._quota_used})
