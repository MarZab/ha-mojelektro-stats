"""How far each usage point has synced, kept across restarts and reloads in
`.storage/mojelektro_stats.<entry_id>.sync` (a versioned Store from ha-integration-kit).

Without it every restart fetched and re-imported the last `backfill_days`, and an outage longer
than that left a gap that was never fetched.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date
import logging
from typing import Any, Final

from custom_components.mojelektro_stats._kit.store import VersionedStore
from custom_components.mojelektro_stats.const import DOMAIN

_LOGGER: Final = logging.getLogger(__name__)

LAST_SYNCED_END: Final = "last_synced_end"


def sync_store_key(entry_id: str) -> str:
    return f"{DOMAIN}.{entry_id}.sync"


class SyncStore(VersionedStore[dict[str, Any]]):
    """{"last_synced_end": {usage point: "YYYY-MM-DD"}}: the day each one is synced up to
    (exclusive)."""

    VERSION = 1
    MINOR_VERSION = 1


def positions_from(stored: Mapping[str, Any] | None) -> dict[str, date]:
    """The positions in what the store loaded; an entry that is not a date is skipped (that
    point then backfills as on a first sync)."""
    positions: dict[str, date] = {}
    for point, day in ((stored or {}).get(LAST_SYNCED_END) or {}).items():
        try:
            positions[str(point)] = date.fromisoformat(day)
        except TypeError, ValueError:
            _LOGGER.warning("Ignoring the saved sync position of %s: %r is not a date", point, day)
    return positions


def stored_from(positions: Mapping[str, date]) -> dict[str, Any]:
    return {LAST_SYNCED_END: {point: day.isoformat() for point, day in sorted(positions.items())}}
