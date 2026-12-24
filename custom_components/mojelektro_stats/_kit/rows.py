"""Tables as Python: one definition for the database's schema, its upgrades and its rows.

Standard library only, plain synchronous code (run it in the executor, like sqlite.py).

    ITEMS = Table(
        "items",
        (
            text("id", "TEXT PRIMARY KEY"),
            text("name", "TEXT NOT NULL"),
            time("due_at"),
            flag("done"),
            json("tags").added(2),          # schema version 2 added it
        ),
        indexes={"items_due": "due_at"},
    )
    SCHEMA_VERSION = 2
    conn = open_database(path, SCHEMA_VERSION, schema(ITEMS), upgrades(ITEMS))

    conn.execute(ITEMS.upsert("id"), ITEMS.row(item))             # a dict (or dataclass fields)
    ITEMS.select(conn, eq(done=False) & Q("due_at < ?", now), "due_at", limit=10)   # dicts

A column names its SQL type and constraints as they go into CREATE TABLE, how a value is stored
(datetimes as integer microseconds since the epoch, flags as 0/1, JSON as text) and the schema
version that added it. From that come CREATE TABLE and its indexes, the upgrades from every
older version (ALTER TABLE ADD COLUMN; a changed column still needs SQL of its own), the column
list, rows and dicts, and the insert and upsert statements. `Q` is a piece of WHERE clause with
its values; pieces combine with & and |, and values are stored the way columns store them.
Queries the helpers do not cover stay SQL, with `cols` and `load` for the rows.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, timedelta
import json as jsonlib
from pathlib import Path
import sqlite3
from typing import Any

from .sqlite import open_database

EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
MICROSECOND = timedelta(microseconds=1)


def to_us(value: datetime | None) -> int | None:
    """An aware datetime as integer microseconds since the epoch (UTC)."""
    return None if value is None else (value - EPOCH) // MICROSECOND


def from_us(value: int | None) -> datetime | None:
    return None if value is None else EPOCH + value * MICROSECOND


def adapt(value: Any) -> Any:
    """A Python value as the columns store it: datetimes as microseconds, dates as ISO text,
    bools as 0/1."""
    if isinstance(value, datetime):
        return to_us(value)
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, bool):
        return int(value)
    return value


def _same(value: Any) -> Any:
    return value


@dataclass(frozen=True)
class Column:
    name: str
    sql: str = "TEXT"  # its type and constraints in CREATE TABLE: "TEXT NOT NULL"
    load: Callable[[Any], Any] = _same  # a stored value (not NULL) as Python
    store: Callable[[Any], Any] = adapt  # a Python value as stored
    since: int = 1  # the schema version that added it

    def added(self, version: int) -> Column:
        """The column as added by schema `version` (opening an older database adds it)."""
        return replace(self, since=version)


def text(name: str, sql: str = "TEXT") -> Column:
    return Column(name, sql)


def integer(name: str, sql: str = "INTEGER") -> Column:
    return Column(name, sql)


def real(name: str, sql: str = "REAL") -> Column:
    return Column(name, sql)


def time(name: str, sql: str = "INTEGER") -> Column:
    """An aware datetime, stored as integer microseconds since the epoch (UTC): sorts and
    compares in SQL."""
    return Column(name, sql, from_us)


def day(name: str, sql: str = "TEXT") -> Column:
    """A date, stored as ISO text (YYYY-MM-DD: sorts and compares in SQL)."""
    return Column(name, sql, date.fromisoformat)


def flag(name: str, sql: str = "INTEGER NOT NULL DEFAULT 0") -> Column:
    """A bool, stored as 0/1 (None as 0). The DEFAULT is for a flag added later (`.added(n)`):
    SQLite adds no NOT NULL column without one."""
    return Column(name, sql, bool, lambda value: int(bool(value)))


def json(name: str, sql: str = "TEXT", dump: Callable[[Any], Any] = _same) -> Column:
    """A JSON value, stored as its text (None as NULL); `dump` makes it JSON first (e.g. `list`
    for a tuple)."""

    def store(value: Any) -> str | None:
        return None if value is None else jsonlib.dumps(dump(value))

    return Column(name, sql, jsonlib.loads, store)


@dataclass(frozen=True)
class Table:
    name: str
    columns: tuple[Column, ...]
    extra: str = ""  # table constraints: "PRIMARY KEY (id)"
    indexes: Mapping[str, str] = field(default_factory=dict)  # name: "column, column"
    since: int = 1  # the schema version that added the table
    fields: tuple[str, ...] = field(init=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "fields", tuple(c.name for c in self.columns))

    @property
    def cols(self) -> str:
        """The column list, for SELECT and INSERT."""
        return ", ".join(self.fields)

    def without(self, *names: str) -> Table:
        """The same table, for statements that leave these columns alone."""
        kept = tuple(c for c in self.columns if c.name not in names)
        return replace(self, columns=kept, indexes={})

    def create(self, at: int | None = None) -> str:
        """CREATE TABLE and its indexes, IF NOT EXISTS (it runs on every open); `at`: as schema
        version `at` had them (for tests of the upgrades)."""
        if at is not None and at < self.since:
            return ""
        columns = [c for c in self.columns if at is None or c.since <= at]
        parts = [f"{c.name} {c.sql}" for c in columns]
        if self.extra:
            parts.append(self.extra)
        out = [f"CREATE TABLE IF NOT EXISTS {self.name} ({', '.join(parts)});"]
        names = {c.name for c in columns}
        out += [
            f"CREATE INDEX IF NOT EXISTS {name} ON {self.name} ({cols});"
            for name, cols in self.indexes.items()
            if {c.strip().split()[0] for c in cols.split(",")} <= names
        ]
        return "\n".join(out)

    def upgrade(self, old: int) -> str:
        """For a database at schema version `old`: the columns added since. A table added
        since is created whole by create()."""
        if old < self.since:
            return ""
        return "".join(
            f"ALTER TABLE {self.name} ADD COLUMN {c.name} {c.sql}; "
            for c in self.columns
            if c.since > old
        )

    def row(self, data: Mapping[str, Any] | Any) -> tuple[Any, ...]:
        """A dict, or an object with these fields (a dataclass), as a row (missing: None)."""
        if isinstance(data, Mapping):
            return tuple(c.store(data.get(c.name)) for c in self.columns)
        return tuple(c.store(getattr(data, c.name)) for c in self.columns)

    def load(self, row: Iterable[Any]) -> dict[str, Any]:
        """A row (in `cols` order) as a dict."""
        pairs = zip(self.columns, row, strict=True)
        return {c.name: None if v is None else c.load(v) for c, v in pairs}

    def insert(self, verb: str = "INSERT") -> str:
        """INSERT (or "INSERT OR REPLACE") of a whole row, for `row()`."""
        marks = ", ".join("?" for _ in self.columns)
        return f"{verb} INTO {self.name} ({self.cols}) VALUES ({marks})"

    def upsert(self, *key: str, keep: Iterable[str] = ()) -> str:
        """Insert, or update the other columns but `keep` of the row with the same `key`."""
        kept = {*key, *keep}
        rest = ", ".join(f"{f} = excluded.{f}" for f in self.fields if f not in kept)
        return f"{self.insert()} ON CONFLICT ({', '.join(key)}) DO UPDATE SET {rest}"

    def update(self, conn: sqlite3.Connection, values: Mapping[str, Any], where: Q) -> int:
        """Sets these columns, stored as the columns store them, in the rows `where` matches
        (ALL for every row); the number of rows changed."""
        by_name = {c.name: c for c in self.columns}
        unknown = sorted(set(values) - set(by_name))
        if unknown or not values:
            raise ValueError(f"{self.name}: no columns to update, or unknown ones: {unknown}")
        sets = ", ".join(f"{name} = ?" for name in values)
        params = (*(by_name[name].store(v) for name, v in values.items()), *where.params)
        sql = f"UPDATE {self.name} SET {sets} WHERE {where.sql}"
        return conn.execute(sql, params).rowcount

    def select(
        self,
        conn: sqlite3.Connection,
        where: Q | None = None,
        order: str = "",
        limit: int | None = None,
    ) -> list[dict[str, Any]]:
        """Rows as dicts; `order` is SQL ("started_at DESC, id")."""
        where = where or ALL
        sql = f"SELECT {self.cols} FROM {self.name} WHERE {where.sql}"
        if order:
            sql += f" ORDER BY {order}"
        if limit is not None:
            sql += f" LIMIT {int(limit)}"
        return [self.load(row) for row in conn.execute(sql, where.params)]

    def count(self, conn: sqlite3.Connection, where: Q | None = None) -> int:
        where = where or ALL
        sql = f"SELECT COUNT(*) FROM {self.name} WHERE {where.sql}"
        return int(conn.execute(sql, where.params).fetchone()[0])


@dataclass(frozen=True, init=False)
class Q:
    """A piece of WHERE clause (with ? marks) and its values."""

    sql: str
    params: tuple[Any, ...]

    def __init__(self, sql: str, *params: Any) -> None:
        object.__setattr__(self, "sql", sql)
        object.__setattr__(self, "params", tuple(adapt(p) for p in params))

    def __and__(self, other: Q) -> Q:
        if self is ALL:
            return other
        return Q(f"({self.sql}) AND ({other.sql})", *self.params, *other.params)

    def __or__(self, other: Q) -> Q:
        return Q(f"({self.sql}) OR ({other.sql})", *self.params, *other.params)


ALL = Q("1")
"""Every row (a WHERE that is always true)."""


def eq(**values: Any) -> Q:
    """column = value for each (IS NULL for None), all of them."""
    pieces = (Q(f"{k} IS NULL") if v is None else Q(f"{k} = ?", v) for k, v in values.items())
    return all_of(*pieces)


def all_of(*parts: Q) -> Q:
    out = ALL
    for part in parts:
        out &= part
    return out


def one_of(column: str, values: Iterable[Any]) -> Q:
    """column IN (values); no values: no rows."""
    values = list(values)
    if not values:
        return Q("0")
    return Q(f"{column} IN ({', '.join('?' for _ in values)})", *values)


def schema(*tables: Table, at: int | None = None) -> str:
    """The tables' CREATE statements (open_database's `schema`)."""
    return "\n".join(t.create(at) for t in tables)


def upgrades(*tables: Table) -> Callable[[int], str]:
    """The upgrade from any older version (open_database's `upgrades`): the added columns."""
    return lambda old: "".join(t.upgrade(old) for t in tables)


def describe(conn: sqlite3.Connection) -> dict[str, Any]:
    """The schema as SQLite has it: each table's columns and each index's columns."""
    out: dict[str, Any] = {}
    names = conn.execute(
        "SELECT type, name, tbl_name FROM sqlite_master"
        " WHERE type IN ('table', 'index') AND name NOT LIKE 'sqlite_%' ORDER BY name"
    ).fetchall()
    for kind, name, table in names:
        if kind == "table":
            out[name] = [row[1:] for row in conn.execute(f"PRAGMA table_info({name})")]
        else:
            cols = [row[2] for row in conn.execute(f"PRAGMA index_info({name})")]
            out[f"index {name}"] = (table, cols)
    return out


def upgrade_differences(folder: Path, version: int, *tables: Table) -> list[str]:
    """For a test: a database made at every older schema version, with a row in each table, then
    opened (upgraded) has the schema of a new one. Returns what differs (empty when nothing
    does)."""
    newest = max([t.since for t in tables] + [c.since for t in tables for c in t.columns])
    if newest > version:
        return [f"a table or column says version {newest}, the schema is version {version}"]
    folder.mkdir(parents=True, exist_ok=True)
    fresh = open_database(folder / "new.db", version, schema(*tables))
    want = describe(fresh)
    fresh.close()
    out = []
    for old in range(1, version):
        path = folder / f"v{old}.db"
        conn = open_database(path, old, schema(*tables, at=old))
        for table in tables:  # a row in each: some upgrades fail only on a table with rows
            if old >= table.since:
                cols = [c.name for c in table.columns if c.since <= old]
                marks = ", ".join("1" for _ in cols)
                conn.execute(f"INSERT INTO {table.name} ({', '.join(cols)}) VALUES ({marks})")
        conn.close()
        try:
            conn = open_database(path, version, schema(*tables), upgrades(*tables))
        except sqlite3.Error as err:
            out.append(f"from version {old}: {err}")
            continue
        got = describe(conn)
        conn.close()
        for name in sorted(want.keys() | got.keys()):
            if want.get(name) != got.get(name):
                out.append(f"from version {old}: {name} is {got.get(name)}, new: {want.get(name)}")
    return out
