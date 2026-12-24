"""Tests of the database and backup kit, from ha-integration-kit.

Do not edit: `mise run kit:update` replaces this folder.
"""

from __future__ import annotations

import asyncio
import errno
import importlib
from pathlib import Path
import sqlite3
import threading
from types import ModuleType
from unittest.mock import patch

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
import pytest
from pytest_homeassistant.common import MockConfigEntry

from .plugin import component_domain


def _kit(name: str) -> ModuleType:
    return importlib.import_module(f"custom_components.{component_domain()}._kit.{name}")


class Gate:
    """A call in the executor that runs until released."""

    def __init__(self) -> None:
        self.started, self.go = threading.Event(), threading.Event()
        self.calls: list[str] = []

    def __call__(self, name: str) -> str:
        self.started.set()
        self.go.wait(5)
        self.calls.append(name)
        return name


async def _started(hass: HomeAssistant, gate: Gate) -> None:
    await hass.async_add_executor_job(gate.started.wait, 5)


async def test_close_waits_for_a_running_read_then_refuses(hass: HomeAssistant) -> None:
    db = _kit("database").DatabaseAccess(hass, name="kit.db")
    gate, closed = Gate(), []
    read = hass.async_create_task(db.run(gate, "read"))
    await _started(hass, gate)
    closing = hass.async_create_task(db.close(closed.append, "closed"))
    await asyncio.sleep(0.05)
    assert not closed  # the read is still running
    gate.go.set()
    assert await read == "read"
    await closing
    assert closed == ["closed"]
    assert db.closed
    with pytest.raises(_kit("database").DatabaseClosed):
        await db.run(gate, "late")


async def test_reads_at_the_same_time_get_their_own_rows(
    hass: HomeAssistant, tmp_path: Path
) -> None:
    """Threads that run the same SQL on one connection would get each other's rows."""
    db = _kit("database").DatabaseAccess(hass)
    conn = await db.run(
        _kit("sqlite").open_database,
        tmp_path / "kit.db",
        1,
        "CREATE TABLE IF NOT EXISTS t (id INTEGER PRIMARY KEY, name TEXT);",
    )
    await db.write(conn.executemany, "INSERT INTO t VALUES (?, ?)", [(n, f"{n}") for n in range(8)])

    def read(n: int) -> list[tuple[int, str]]:
        return conn.execute("SELECT id, name FROM t WHERE id = ?", (n,)).fetchall()

    async def often(n: int) -> list[list[tuple[int, str]]]:
        return [await db.run(read, n) for _ in range(100)]

    found = await asyncio.gather(*(often(n) for n in range(8)))
    await db.close(conn.close)
    assert found == [[[(n, f"{n}")]] * 100 for n in range(8)]


@pytest.mark.parametrize("next_call", ["write", "close"])
async def test_a_cancelled_read_still_goes_first(hass: HomeAssistant, next_call: str) -> None:
    """Its thread runs on when its caller is gone; nothing may touch the connection meanwhile."""
    db = _kit("database").DatabaseAccess(hass)
    gate = Gate()
    read = hass.async_create_task(db.run(gate, "read"))
    await _started(hass, gate)
    read.cancel()
    with pytest.raises(asyncio.CancelledError):
        await read
    after = hass.async_create_task(getattr(db, next_call)(gate.calls.append, next_call))
    await asyncio.sleep(0.05)
    assert gate.calls == []
    gate.go.set()
    await after
    assert gate.calls == ["read", next_call]


async def test_waiting_calls_take_no_executor_thread(hass: HomeAssistant) -> None:
    """Home Assistant's integrations share its executor: a slow query must not fill it."""
    db = _kit("database").DatabaseAccess(hass)
    gate = Gate()
    done: list[int] = []
    slow = hass.async_create_task(db.run(gate, "slow"))
    await _started(hass, gate)
    with patch.object(
        hass, "async_add_executor_job", wraps=hass.async_add_executor_job
    ) as executor:
        waiting = [hass.async_create_task(db.run(done.append, n)) for n in range(5)]
        await asyncio.sleep(0.05)
        submitted = executor.call_count
        waiting[0].cancel()  # not started yet: it never runs
        gate.go.set()
        await asyncio.gather(slow, *waiting, return_exceptions=True)
    assert submitted == 0
    assert done == [1, 2, 3, 4]


async def test_a_backup_holds_writes_until_released(hass: HomeAssistant) -> None:
    db = _kit("database").DatabaseAccess(hass)
    written: list[str] = []
    await db.hold_writes()
    write = hass.async_create_task(db.write(written.append, "row"))
    await asyncio.sleep(0.05)
    assert not written
    assert db.held
    assert db.release_writes()
    await write
    assert written == ["row"]
    assert not db.held
    assert not db.release_writes()  # nothing held


async def test_a_write_under_way_finishes_when_closing_starts(hass: HomeAssistant) -> None:
    db = _kit("database").DatabaseAccess(hass)
    gate, done = Gate(), []

    async def two_steps() -> None:
        async with db.writing():
            await db.run(gate, "first")
            done.append(await db.run(str, "second"))  # after close() has started

    write = hass.async_create_task(two_steps())
    await _started(hass, gate)
    closing = hass.async_create_task(db.close())
    await asyncio.sleep(0.05)
    gate.go.set()
    await write
    await closing
    assert done == ["second"]


async def test_backup_hooks_hold_every_loaded_entry(hass: HomeAssistant) -> None:
    database, backup = _kit("database"), _kit("backup")
    loaded = MockConfigEntry(domain="kit_test")
    other = MockConfigEntry(domain="kit_test")
    for entry, state in ((loaded, ConfigEntryState.LOADED), (other, ConfigEntryState.NOT_LOADED)):
        entry.add_to_hass(hass)
        entry.mock_state(hass, state)
        entry.runtime_data = database.DatabaseAccess(hass)
    pre, post = backup.hold_writes_during_backup("kit_test", lambda e: e.runtime_data)
    await pre(hass)
    assert loaded.runtime_data.held
    assert not other.runtime_data.held
    await post(hass)
    assert not loaded.runtime_data.held


async def test_closing_while_a_backup_waits_for_a_write_does_not_hang(hass: HomeAssistant) -> None:
    """The entry is unloaded while a backup waits for a running write: the backup does not get
    the hold (the database is closed), and closing finishes."""
    db = _kit("database").DatabaseAccess(hass, name="kit.db")
    gate, closed = Gate(), []
    write = hass.async_create_task(db.write(gate, "row"))
    await _started(hass, gate)
    hold = hass.async_create_task(db.hold_writes(wait=5))
    await asyncio.sleep(0.05)
    closing = hass.async_create_task(db.close(closed.append, "closed"))
    await asyncio.sleep(0.05)
    gate.go.set()
    await write
    assert not await hold
    assert not db.held
    async with asyncio.timeout(2):
        await closing
    assert closed == ["closed"]


async def test_the_backup_releases_what_it_held_whatever_the_entry_state(
    hass: HomeAssistant,
) -> None:
    """An entry being unloaded when the backup ends is still released."""
    database, backup = _kit("database"), _kit("backup")
    entry = MockConfigEntry(domain="kit_test")
    entry.add_to_hass(hass)
    entry.mock_state(hass, ConfigEntryState.LOADED)
    entry.runtime_data = database.DatabaseAccess(hass)
    pre, post = backup.hold_writes_during_backup("kit_test", lambda e: e.runtime_data)
    await pre(hass)
    assert entry.runtime_data.held
    entry.mock_state(hass, ConfigEntryState.UNLOAD_IN_PROGRESS)
    await post(hass)
    assert not entry.runtime_data.held


async def test_a_backup_does_not_wait_forever_for_a_write(hass: HomeAssistant) -> None:
    db = _kit("database").DatabaseAccess(hass, name="kit.db")
    gate = Gate()
    write = hass.async_create_task(db.write(gate, "slow"))
    await _started(hass, gate)
    assert not await db.hold_writes(wait=0.05)  # the backup goes ahead
    assert not db.held
    assert not db.release_writes()
    gate.go.set()
    await write
    assert await db.hold_writes()
    assert db.release_writes()


def _fail(error: BaseException) -> None:
    raise error


def _write_read_only(path: Path) -> None:
    conn = sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True)
    try:
        conn.execute("INSERT INTO t VALUES (1)")
    finally:
        conn.close()


async def test_disk_errors_are_translated(hass: HomeAssistant, tmp_path: Path) -> None:
    path = tmp_path / "kit.db"
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE t (x INTEGER)")
    conn.close()
    db = _kit("database").DatabaseAccess(hass, name="kit.db", path=str(path))
    cases = [
        (db.write(_fail, OSError(errno.ENOSPC, "full")), "os_write_no_space"),
        (db.run(_fail, OSError(errno.EACCES, "denied")), "os_read_permission_denied"),
        (db.write(_write_read_only, path), "os_write_read_only"),  # SQLite's own code
    ]
    for call, key in cases:
        with pytest.raises(HomeAssistantError) as caught:
            await call
        assert (caught.value.translation_domain, caught.value.translation_key) == (
            "homeassistant",
            key,
        )
        assert caught.value.translation_placeholders == {"path": str(path)}
    with pytest.raises(sqlite3.OperationalError):  # not a disk failure: unchanged
        await db.run(_fail, sqlite3.OperationalError("no such table: nothing"))
