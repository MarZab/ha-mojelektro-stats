"""Opening an integration's own SQLite database: its schema version, upgrades and a copy first.

Plain synchronous code (run it in the executor, e.g. `DatabaseAccess.run(db.open)`).

    SCHEMA_VERSION = 3
    SCHEMA = "CREATE TABLE IF NOT EXISTS ...;"          # the current schema, idempotent
    UPGRADES = {2: "ALTER TABLE ...;", 3: "..."}       # from version v-1 to v

    def open(self):
        try:
            self.conn = open_database(self.path, SCHEMA_VERSION, SCHEMA, UPGRADES)
        except sqlite3.DatabaseError as err:            # SchemaTooNew is one
            raise DatabaseError(f"{self.path}: {err}") from err

The schema version is `PRAGMA user_version` (0: a new database, which gets only SCHEMA). SCHEMA
runs on every open, so a new table or index needs no new version (a changed column does). An
older database is copied first (`<name>.schema<old>.<time>.db` next to it, never removed), then
upgraded in one transaction: the upgrades after its version, SCHEMA, the new version. A database
written by a newer version (a downgrade) is refused and left as it is. The connection uses the
rollback journal (not WAL) and full sync, so with no transaction open the whole database is in
its one file (what database.py and backup.py rely on), and autocommit: write with BEGIN/COMMIT.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from datetime import datetime
import glob
import logging
from pathlib import Path
import sqlite3

_LOGGER = logging.getLogger(__name__)

type Upgrades = Mapping[int, str] | Callable[[int], str]
"""SQL per version (from v-1 to v), or a function of the old version that returns the SQL."""


class SchemaTooNew(sqlite3.DatabaseError):
    """The database was written by a newer version of the integration."""


def open_database(
    path: Path,
    version: int,
    schema: str,
    upgrades: Upgrades | None = None,
    *,
    pragmas: Sequence[str] = (),
    copy_before_upgrade: bool = True,
) -> sqlite3.Connection:
    """A connection to `path` at schema `version` (created, or upgraded from an older one).
    `pragmas` (e.g. "foreign_keys=ON") are set on the connection first."""
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
    try:
        conn.execute("PRAGMA journal_mode=DELETE")
        conn.execute("PRAGMA synchronous=FULL")
        for pragma in pragmas:
            conn.execute(f"PRAGMA {pragma}")
        old = conn.execute("PRAGMA user_version").fetchone()[0]
        if old > version:
            raise SchemaTooNew(
                f"{path.name} has schema {old}, this version of the integration knows {version}:"
                " install the version that wrote it (or newer)"
            )
        upgrade = ""
        if 0 < old < version:
            if copy_before_upgrade:
                copy = _copy_once(conn, path, f"schema{old}")
                _LOGGER.warning(
                    "Upgrading %s from schema %s to %s; the database as it was: %s",
                    path,
                    old,
                    version,
                    copy,
                )
            upgrade = _upgrade_sql(upgrades, old, version)
        conn.executescript(f"BEGIN; {upgrade}\n{schema}\nPRAGMA user_version={version}; COMMIT;")
    except BaseException:
        conn.close()  # an open transaction rolls back
        raise
    return conn


def _copy_once(conn: sqlite3.Connection, path: Path, label: str) -> Path:
    """The copy before an upgrade: the one an earlier, failed try of this upgrade made, while
    the database still holds the same (Home Assistant retries a failed setup again and again,
    and each try would add one more copy of the whole database); else a new one."""
    for earlier in path.parent.glob(f"{glob.escape(path.stem)}.{label}.*{path.suffix}"):
        if _same_pages(earlier, path):
            return earlier
    return copy_database(conn, path, label)


def _same_pages(one: Path, other: Path) -> bool:
    """Whether two database files hold the same pages. The first 100 bytes, SQLite's header,
    are left out: its change counter differs in a copy."""
    if one.stat().st_size != other.stat().st_size:
        return False
    with one.open("rb") as a, other.open("rb") as b:
        a.seek(100)
        b.seek(100)
        while True:
            left, right = a.read(1 << 20), b.read(1 << 20)
            if left != right:
                return False
            if not left:
                return True


def copy_database(conn: sqlite3.Connection, path: Path, label: str) -> Path:
    """A consistent copy of the open database next to it, `<name>.<label>.<time><suffix>`."""
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    copy = path.with_name(f"{path.stem}.{label}.{stamp}{path.suffix}")
    n = 1
    while copy.exists():
        n += 1
        copy = path.with_name(f"{path.stem}.{label}.{stamp}-{n}{path.suffix}")
    target = sqlite3.connect(copy)
    try:
        conn.backup(target)
    finally:
        target.close()
    return copy


def _upgrade_sql(upgrades: Upgrades | None, old: int, version: int) -> str:
    if upgrades is None:
        return ""
    if callable(upgrades):
        return upgrades(old)
    return "\n".join(upgrades[v] for v in range(old + 1, version + 1) if v in upgrades)


def database_info(path: Path) -> dict[str, object]:
    """The database file's size and schema version, for diagnostics and system health (opened
    read-only; no data)."""
    if not path.is_file():
        return {"file": path.name, "exists": False}
    conn = sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True)
    try:
        schema = conn.execute("PRAGMA user_version").fetchone()[0]
    finally:
        conn.close()
    return {"file": path.name, "bytes": path.stat().st_size, "schema_version": schema}
