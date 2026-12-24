"""How an integration's store reaches its own database file (SQLite, or any file it writes).

Every call runs in the executor. Writes go one at a time under one lock, which a Home Assistant
backup holds while it copies the file (see backup.py), so a backup never sees half a write.
Reads never run during a write: a write waits for the reads already running, and reads that
come while it runs wait for it, so a read never sees a transaction that is later rolled back.
Reads do not run together either: the store shares one connection between the executor's threads,
and threads that run the same SQL on one connection get each other's rows (Python's sqlite3 keeps
one statement for both). So keep slow work beside the database out of `run`.
Closing waits for the calls still running (a read started by an entity's refresh) and refuses
new ones, so nothing touches the file after it is closed.

    class MyStore:
        def __init__(self, hass):
            self.db = Database(path)                   # the integration's own, synchronous
            self.access = DatabaseAccess(hass, name=str(path))

        async def async_open(self):
            await self.access.run(self.db.open)

        async def async_entries(self):
            return await self.access.run(self.db.entries)

        async def async_add(self, item):
            await self.access.write(self.db.add, item)  # or: async with self.access.writing():

        async def async_close(self):                    # entry.async_on_unload(store.async_close)
            await self.access.close(self.db.close)

With SQLite, keep the rollback journal (not WAL) and one transaction per write: then, with the
lock held and no write running, the whole database is in its one file.

A backup waits at most HOLD_WAIT seconds for a running write; then it goes ahead without the hold
and a warning says so, rather than stall the user's backup (as Home Assistant's KNX does).

A closed database raises DatabaseClosed, translated with `exceptions.database_closed` in the
integration's en.json (a kit test asks for it). A disk failure in any call (no space, read-only,
no permission, an I/O error; an OSError, or SQLite's codes for the same) is raised as Home
Assistant's own translated error naming `path` (helpers.os_error), so the panel and the action
say what is wrong; other errors pass unchanged.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
import errno
import logging
import sqlite3
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.os_error import os_read_error, os_write_error

from . import DOMAIN

_LOGGER = logging.getLogger(__name__)

HOLD_WAIT = 30.0
"""Seconds a backup waits for a running write before it goes ahead without the hold."""

# SQLite's primary result codes for disk failures, as the errno Home Assistant's messages know.
_SQLITE_ERRNO = {
    sqlite3.SQLITE_FULL: errno.ENOSPC,
    sqlite3.SQLITE_READONLY: errno.EROFS,
    sqlite3.SQLITE_PERM: errno.EACCES,
    sqlite3.SQLITE_CANTOPEN: errno.EACCES,
    sqlite3.SQLITE_IOERR: errno.EIO,
}


def disk_error(err: BaseException, path: str, *, writing: bool) -> HomeAssistantError | None:
    """Home Assistant's translated error for a disk failure (None for any other error)."""
    if isinstance(err, sqlite3.Error):
        code = getattr(err, "sqlite_errorcode", None)
        number = _SQLITE_ERRNO.get(code & 0xFF) if isinstance(code, int) else None
        if number is None:
            return None
        err = OSError(number, str(err))
    if not isinstance(err, OSError):
        return None
    return os_write_error(err, path) if writing else os_read_error(err, path)


class DatabaseClosed(HomeAssistantError):
    """The store's database is closed (its config entry was unloaded)."""

    def __init__(self, name: str) -> None:
        super().__init__(
            translation_domain=DOMAIN,
            translation_key="database_closed",
            translation_placeholders={"name": name},
        )


class DatabaseAccess:
    def __init__(
        self, hass: HomeAssistant, *, name: str = "database", path: str | None = None
    ) -> None:
        self.hass = hass
        self.name = name
        self.path = path or name  # shown in disk errors
        self._lock = asyncio.Lock()
        self._turn = asyncio.Lock()  # held while a call runs in its thread, see _alone
        self._held = False  # by a backup
        self._closed = False
        self._writer: asyncio.Task[Any] | None = None  # the task in writing()
        self._running = 0
        self._idle = asyncio.Event()
        self._idle.set()
        self._reads = 0  # running calls outside the writer
        self._no_reads = asyncio.Event()
        self._no_reads.set()
        self._no_write = asyncio.Event()  # no writing() block under way
        self._no_write.set()

    @property
    def closed(self) -> bool:
        return self._closed

    @property
    def held(self) -> bool:
        """A backup holds the writes."""
        return self._held

    async def _alone[T](self, func: Callable[..., T], *args: Any) -> T:
        """`func(*args)` in the executor when no other call runs. Calls wait here, in the event
        loop, so they do not fill Home Assistant's executor threads. The turn ends with the
        thread, not with the caller: a cancelled caller's call still runs to its end."""
        await self._turn.acquire()
        try:
            job = self.hass.async_add_executor_job(func, *args)
        except BaseException:
            self._turn.release()
            raise
        job.add_done_callback(lambda _: self._turn.release())
        return await asyncio.shield(job)

    async def run[T](self, func: Callable[..., T], *args: Any) -> T:
        """`func(*args)` in the executor, one call at a time (a read, or a step of writing());
        DatabaseClosed once closing has started, except inside a write that was already under
        way."""
        writer = self._writer is not None and asyncio.current_task() is self._writer
        if self._closed and not writer:
            raise DatabaseClosed(self.name)
        if not writer:
            while not self._no_write.is_set():
                await self._no_write.wait()
            if self._closed:
                raise DatabaseClosed(self.name)
            self._reads += 1
            self._no_reads.clear()
        self._running += 1
        self._idle.clear()
        try:
            return await self._alone(func, *args)
        except (OSError, sqlite3.Error) as err:
            if (translated := disk_error(err, self.path, writing=writer)) is None:
                raise
            raise translated from err
        finally:
            self._running -= 1
            if not self._running:
                self._idle.set()
            if not writer:
                self._reads -= 1
                if not self._reads:
                    self._no_reads.set()

    @asynccontextmanager
    async def writing(self) -> AsyncIterator[None]:
        """Hold the write lock for several calls (`await access.run(...)` inside)."""
        if self._closed:
            raise DatabaseClosed(self.name)
        async with self._lock:
            if self._closed:
                raise DatabaseClosed(self.name)
            self._no_write.clear()
            try:
                await self._no_reads.wait()
                self._writer = asyncio.current_task()
                yield
            finally:
                self._writer = None
                self._no_write.set()

    async def write[T](self, func: Callable[..., T], *args: Any) -> T:
        """`func(*args)` in the executor under the write lock."""
        async with self.writing():
            return await self.run(func, *args)

    async def hold_writes(self, wait: float = HOLD_WAIT) -> bool:
        """Wait for a running write (at most `wait` seconds), then hold new ones until
        release_writes (a backup copies the file meanwhile). False when not held: closed (also when
        closing started during the wait), or a write still running after the wait (the backup
        goes ahead; a warning says so)."""
        if self._held:
            return True
        if self._closed:
            return False
        try:
            async with asyncio.timeout(wait):
                await self._lock.acquire()
        except TimeoutError:
            _LOGGER.warning(
                "A write to %s has run for over %s s; the backup goes ahead without waiting for "
                "it, so its copy of the file may be from the middle of that write",
                self.name,
                wait,
            )
            return False
        if self._closed:  # closing started while the backup waited: close() goes next
            self._lock.release()
            return False
        self._held = True
        _LOGGER.debug("Backup starting: writes to %s wait", self.name)
        return True

    def release_writes(self) -> bool:
        if not self._held:
            return False
        self._held = False
        self._lock.release()
        _LOGGER.debug("Backup finished: writes to %s resume", self.name)
        return True

    async def close(self, func: Callable[..., Any] | None = None, *args: Any) -> None:
        """Refuse new calls, let a backup's hold go, wait for the running calls and the running
        write, then `func(*args)` in the executor (the database's own close)."""
        self._closed = True
        self.release_writes()
        async with self._lock:
            await self._idle.wait()
            if func is not None:
                await self._alone(func, *args)
