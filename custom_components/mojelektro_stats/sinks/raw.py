"""RawSink: every reading as Moj Elektro sent it, in the integration's own database
`/config/.storage/mojelektro_stats/readings.db` (SQLite, shared by all meters).

One row per meter, reading type and time: the value and the quality flags, at the API's own
timestamp (15-minute readings are stamped at the end of their slot). A reading fetched again
replaces the stored one. A reading missing from a later response stays, also in a backfill
(`replace_window` is ignored): the API goes back two years, this file as long as it exists.

The file is opened (and made) by the first write, so there is none until a measurement is
stored here.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import date
import logging
from pathlib import Path
import sqlite3
import threading
from typing import Any, Final

from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from custom_components.mojelektro_stats import (
    _bootstrap,  # noqa: F401  # pyright: ignore[reportUnusedImport]
)
from custom_components.mojelektro_stats._kit.database import DatabaseAccess
from custom_components.mojelektro_stats._kit.rows import Table, json, real, schema, text, time
from custom_components.mojelektro_stats._kit.sqlite import database_info, open_database
from custom_components.mojelektro_stats.const import DB_FILE, DB_FOLDER
from mojelektro_api import IntervalReading, ReadingTypeInfo

_LOGGER: Final = logging.getLogger(__name__)

SCHEMA_VERSION: Final = 1
READINGS: Final = Table(
    "readings",
    (
        text("usage_point", "TEXT NOT NULL"),
        text("reading_type", "TEXT NOT NULL"),
        time("read_at", "INTEGER NOT NULL"),
        real("value", "REAL NOT NULL"),
        json("qualities"),  # the API's readingQualities; NULL when it sent none
    ),
    extra="PRIMARY KEY (usage_point, reading_type, read_at)",
)
# Entries set up at the same time open the same file: making its tables goes one at a time.
_OPENING: Final = threading.Lock()


def database_path(hass: HomeAssistant) -> Path:
    return Path(hass.config.path(DB_FOLDER, DB_FILE))


class RawDatabase:
    """The file itself: synchronous, reached through DatabaseAccess."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._conn: sqlite3.Connection | None = None

    def put(self, rows: Iterable[tuple[Any, ...]]) -> None:
        """All of `rows` or, when one fails, none."""
        if self._conn is None:
            with _OPENING:
                self._conn = open_database(self.path, SCHEMA_VERSION, schema(READINGS))
        conn = self._conn
        conn.execute("BEGIN IMMEDIATE")  # another meter's write: wait for it
        try:
            conn.executemany(READINGS.upsert("usage_point", "reading_type", "read_at"), rows)
            conn.execute("COMMIT")
        except BaseException:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise

    def close(self) -> None:
        if self._conn is not None:
            self._conn.close()
            self._conn = None


class RawSink:
    def __init__(self, hass: HomeAssistant) -> None:
        self._db = RawDatabase(database_path(hass))
        self.access = DatabaseAccess(hass, name=self._db.path.name, path=str(self._db.path))

    async def write(
        self,
        usage_point: str,
        reading_type: ReadingTypeInfo,
        readings: list[IntervalReading],
        *,
        replace_window: tuple[date, date] | None = None,
    ) -> None:
        rows = []
        for reading in readings:
            read_at = dt_util.parse_datetime(reading.get("timestamp") or "")
            try:
                value = float(reading["value"])
            except KeyError, TypeError, ValueError:
                continue
            if read_at is None or read_at.tzinfo is None:
                continue
            rows.append(
                READINGS.row(
                    {
                        "usage_point": usage_point,
                        "reading_type": reading_type.name,
                        "read_at": read_at,
                        "value": value,
                        "qualities": reading.get("readingQualities") or None,
                    }
                )
            )
        if not rows:
            return
        await self.access.write(self._db.put, rows)
        _LOGGER.debug("Stored %d raw readings of %s", len(rows), reading_type.name)

    async def async_info(self) -> dict[str, object]:
        """The file's size and schema version, for diagnostics."""
        return await self.access.run(database_info, self._db.path)

    async def async_close(self) -> None:
        await self.access.close(self._db.close)
