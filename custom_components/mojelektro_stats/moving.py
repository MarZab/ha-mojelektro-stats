"""The integration's files moved from <config>/mojelektro_stats/ to
<config>/.storage/mojelektro_stats/, where Home Assistant keeps its own data (2026.12.4).

The setup moves them, before the database opens, and not async_migrate_entry: that does not run
for an entry added again, which must find the files its deleted entry left. A failed move changes
nothing and stops the setup: never start with an empty database next to the real one.
"""

from __future__ import annotations

import logging
from pathlib import Path
import threading
from typing import Final

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryError

from custom_components.mojelektro_stats.const import DB_FILE, DB_FOLDER, DOMAIN, OLD_FOLDER

_LOGGER = logging.getLogger(__name__)

# The meters share the files and set up at the same time: the first one moves them.
_MOVING: Final = threading.Lock()


class _InTwoPlaces(Exception):
    """Both folders have files."""


def _names(folder: Path) -> set[str]:
    """What is in the folder. Only a missing folder is empty: one that cannot be read raises, or
    the integration would start with an empty database. (Path.exists() says no to both.)"""
    try:
        return {path.name for path in folder.iterdir()}
    except FileNotFoundError:
        return set()


def _move(old: Path, new: Path) -> bool:
    """Rename the whole folder: what belongs to the database is next to it. In the executor."""
    with _MOVING:
        if old.is_symlink():  # a renamed link can point nowhere
            raise OSError(f"{old} is a link")
        found = _names(old)
        if DB_FILE not in found:
            # Its journal or copies without it: something is wrong. Other files are not ours.
            if any(name.startswith(f"{Path(DB_FILE).stem}.") for name in found):
                raise OSError(f"{DB_FILE} is missing there, but not its copies")
            return False
        if _names(new):
            raise _InTwoPlaces
        new.parent.mkdir(exist_ok=True)
        old.rename(new)
        return True


async def async_move_files(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Call before anything opens the files."""
    old, new = Path(hass.config.path(OLD_FOLDER)), Path(hass.config.path(DB_FOLDER))
    places = {"old": str(old), "new": str(new)}
    try:
        moved = await hass.async_add_executor_job(_move, old, new)
    except _InTwoPlaces as err:
        raise ConfigEntryError(
            translation_domain=DOMAIN,
            translation_key="files_in_two_places",
            translation_placeholders=places,
        ) from err
    except OSError as err:
        raise ConfigEntryError(
            translation_domain=DOMAIN,
            translation_key="files_not_moved",
            translation_placeholders={**places, "error": err.strerror or str(err)},
        ) from err
    if moved:
        _LOGGER.info("Moved the files from %s to %s", old, new)
    # Only now: an older release would start with an empty database, so it must refuse the entry
    if entry.version < 4:
        hass.config_entries.async_update_entry(entry, version=4, minor_version=1)
