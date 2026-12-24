"""Home Assistant's backup platform for an integration with its own database file: while a backup
copies the files, writes wait (database.DatabaseAccess.hold_writes), as the recorder does for its
database. A write still running after HOLD_WAIT seconds does not stall the backup: it goes ahead
and a warning says so.

In the integration's backup.py:

    from ._kit.backup import hold_writes_during_backup

    async_pre_backup, async_post_backup = hold_writes_during_backup(
        DOMAIN, lambda entry: entry.runtime_data.access
    )
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable

from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.core import HomeAssistant

from .database import DatabaseAccess

type Hook = Callable[[HomeAssistant], Awaitable[None]]


def hold_writes_during_backup(
    domain: str, access: Callable[[ConfigEntry], DatabaseAccess]
) -> tuple[Hook, Hook]:
    """async_pre_backup and async_post_backup for every loaded entry's database. The post hook
    releases exactly the databases the pre hook held, whatever their entry's state by then (one
    being unloaded is released too, so its close does not wait for ever)."""
    held: list[DatabaseAccess] = []

    async def async_pre_backup(hass: HomeAssistant) -> None:
        for entry in hass.config_entries.async_entries(domain):
            if entry.state is ConfigEntryState.LOADED:
                db = access(entry)
                if await db.hold_writes():
                    held.append(db)

    async def async_post_backup(hass: HomeAssistant) -> None:
        while held:
            held.pop().release_writes()

    return async_pre_backup, async_post_backup
