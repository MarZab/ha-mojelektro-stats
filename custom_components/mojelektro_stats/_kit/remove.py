"""What an integration leaves behind when it is deleted (Settings > Devices & services > Delete;
Home Assistant asks first, then calls async_remove_entry).

    async def async_remove_entry(hass, entry):
        await async_remove_data(
            hass,
            entry,
            entry_stores=[f"{DOMAIN}.{entry.entry_id}"],  # this entry's own Store files
            kept=[data_folder(hass, DOMAIN) / "my.db"],    # the person's records
        )

Removed, for the deleted entry: `entry_stores` (Store keys, "<domain>." and more, or the
integration's Store objects) and `entry_folders` (inside .cache/<domain>/). When it was the
domain's last entry (ignored discoveries do not count) also: the folder .cache/<domain>/ (caches
and the frontend's copies; backups leave .cache out anyway), `stores`, and what the kit's own
modules registered (the grants, access.py).

A Store the integration saves with async_delay_save is given as that Store object, not its key:
removing it through the same object drops the save still waiting. Given as a key, that save (or
Home Assistant's final write at shutdown) writes the file again after it was removed.

Kept: everything else. The paths in `kept` (a database, files the person made) are logged as
kept, with where they are, and never removed, even inside .cache/<domain>/: people delete and
add an integration again to fix a problem, and must not lose their records doing it. Nothing
outside .storage/<domain>.* and .cache/<domain>/ is ever removed (anything else, such as
.storage/<domain>/ or a key with "/", "\\" or "..", raises ValueError), and nothing a running page
still uses (in_use: the frontend version served in this run).
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Iterable
import glob
import logging
from pathlib import Path
import re
import shutil
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import STORAGE_DIR, Store
from homeassistant.util.hass_dict import HassKey

_LOGGER = logging.getLogger(__name__)

_CLEANUPS: HassKey[dict[str, list[Callable[[], Awaitable[None]]]]] = HassKey("kit_cleanups")
_IN_USE: HassKey[set[Path]] = HassKey("kit_in_use")
_CACHE_LOCKS: HassKey[dict[str, asyncio.Lock]] = HassKey("kit_cache_locks")


def cache_folder(hass: HomeAssistant, domain: str) -> Path:
    """The domain's cache: .cache/<domain>/ in the configuration folder."""
    return Path(hass.config.path(".cache", domain))


def data_folder(hass: HomeAssistant, domain: str) -> Path:
    """The folder for the integration's own files, such as a database: .storage/<domain>/. It is in
    Home Assistant's backups and never removed here. Name every Store `<domain>.<name>`: the key
    `<domain>` would be a file in the folder's place."""
    return Path(hass.config.path(STORAGE_DIR, domain))


def on_last_removal(
    hass: HomeAssistant, domain: str, cleanup: Callable[[], Awaitable[None]]
) -> None:
    """Run `cleanup` when the domain's last entry is deleted (the kit's modules: their stores
    and what they hold in memory, so adding the integration again starts empty)."""
    hass.data.setdefault(_CLEANUPS, {}).setdefault(domain, []).append(cleanup)


def cache_lock(hass: HomeAssistant, domain: str) -> asyncio.Lock:
    """Held while the domain's cache is removed, and by what makes files there and then marks them
    `in_use`: a delete in between would take them."""
    return hass.data.setdefault(_CACHE_LOCKS, {}).setdefault(domain, asyncio.Lock())


def in_use(hass: HomeAssistant, path: Path) -> None:
    """Never remove `path` (and what is in it) while Home Assistant runs."""
    hass.data.setdefault(_IN_USE, set()).add(path)


def _check_store(domain: str, key: str) -> None:
    if not key.startswith(f"{domain}.") or any(bad in key for bad in ("/", "\\", "..")):
        raise ValueError(f"{key}: not a store of {domain} ({domain}.<name>)")


def _store(hass: HomeAssistant, domain: str, store: str | Store[Any]) -> Store[Any]:
    """The Store to remove: the integration's own (its pending save goes too), or one for a key."""
    if isinstance(store, Store):
        _check_store(domain, store.key)
        return store
    _check_store(domain, store)
    return Store[Any](hass, 1, store)


def _check_folder(cache: Path, folder: Path) -> Path:
    resolved = folder.resolve()
    if not resolved.is_relative_to(cache.resolve()) or resolved == cache.resolve():
        raise ValueError(f"{folder}: not a folder inside {cache}")
    return resolved


def _resolved(paths: Iterable[str | Path]) -> set[Path]:
    return {Path(p).resolve() for p in paths}


def _remove_folder(folder: Path, keep: set[Path]) -> None:
    """Remove `folder`, but not the paths in `keep` (and the folders on their way). Runs in the
    executor."""
    if not folder.exists():
        return
    resolved = folder.resolve()
    if any(resolved.is_relative_to(k) for k in keep):
        return
    if any(k.is_relative_to(resolved) for k in keep):
        for child in folder.iterdir():
            if child.is_dir() and not child.is_symlink():
                _remove_folder(child, keep)
            elif not any(child.absolute().is_relative_to(k) for k in keep):
                child.unlink()
        return
    if folder.is_symlink():
        folder.unlink()
    else:
        shutil.rmtree(folder)


# A VersionedStore's copy from before an upgrade (store.py): <key>.v<major>.<minor>.<time>.
_UPGRADE_COPY = re.compile(r"\.v\d+\.\d+\.\d{8}T\d{6}$")


def _remove_upgrade_copies(storage: str, key: str) -> None:
    """Remove the copies a removed store's upgrades left next to it (they hold the same data,
    and nothing would ever remove them). Runs in the executor."""
    for path in Path(storage).glob(f"{glob.escape(key)}.v*"):
        if path.is_file() and _UPGRADE_COPY.fullmatch(path.name[len(key) :]):
            path.unlink()


async def async_remove_data(
    hass: HomeAssistant,
    entry: ConfigEntry,
    *,
    entry_stores: Iterable[str | Store[Any]] = (),
    entry_folders: Iterable[Path] = (),
    stores: Iterable[str | Store[Any]] = (),
    kept: Iterable[str | Path] = (),
) -> None:
    """Remove what the deleted entry, or the domain's last entry, leaves behind (the module's
    docstring). Call from async_remove_entry."""
    domain = entry.domain
    cache = cache_folder(hass, domain)
    folders = [_check_folder(cache, Path(f)) for f in entry_folders]
    entry_removed = [_store(hass, domain, s) for s in entry_stores]
    removed = [_store(hass, domain, s) for s in stores]
    last = not hass.config_entries.async_entries(domain, include_ignore=False)
    if last:
        folders.append(cache)
        entry_removed += removed
    kept = list(kept)

    for store in entry_removed:
        await store.async_remove()
        await hass.async_add_executor_job(
            _remove_upgrade_copies, hass.config.path(STORAGE_DIR), store.key
        )
    async with cache_lock(hass, domain):
        used = hass.data.get(_IN_USE, set())
        keep = await hass.async_add_executor_job(_resolved, [*used, *kept])
        for folder in folders:
            await hass.async_add_executor_job(_remove_folder, folder, keep)
    if last:
        for cleanup in hass.data.get(_CLEANUPS, {}).get(domain, []):
            await cleanup()
    for path in kept:
        if await hass.async_add_executor_job(Path(path).exists):
            _LOGGER.info(
                "%s was deleted; its data stays in %s (adding it again uses it; delete it to "
                "start over)",
                domain,
                path,
            )
