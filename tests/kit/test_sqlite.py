"""Tests of the SQLite kit (_kit/sqlite.py), from ha-integration-kit.

Do not edit: `mise run kit:update` replaces this folder.
"""

from __future__ import annotations

import importlib
from pathlib import Path
import sqlite3
from types import ModuleType

import pytest

from .plugin import component_domain

V1 = "CREATE TABLE IF NOT EXISTS items (id INTEGER PRIMARY KEY, name TEXT);"
V3 = "CREATE TABLE IF NOT EXISTS items (id INTEGER PRIMARY KEY, name TEXT, note TEXT, done INT);"
UPGRADES = {
    2: "ALTER TABLE items ADD COLUMN note TEXT;",
    3: "ALTER TABLE items ADD COLUMN done INT;",
}


def _sqlite() -> ModuleType:
    return importlib.import_module(f"custom_components.{component_domain()}._kit.sqlite")


def _query(path: Path, sql: str) -> list[tuple[object, ...]]:
    conn = sqlite3.connect(path)
    try:
        return conn.execute(sql).fetchall()
    finally:
        conn.close()


def _version(path: Path) -> int:
    return int(_query(path, "PRAGMA user_version")[0][0])  # type: ignore[call-overload]


def _make_v1(path: Path) -> None:
    _sqlite().open_database(path, 1, V1).close()
    conn = sqlite3.connect(path)
    conn.execute("INSERT INTO items (name) VALUES ('kept')")
    conn.commit()
    conn.close()


def test_a_new_database_gets_the_schema_and_no_copy(tmp_path: Path) -> None:
    conn = _sqlite().open_database(tmp_path / "db" / "kit.db", 3, V3, UPGRADES)
    assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "delete"
    conn.execute("INSERT INTO items (name, note, done) VALUES ('a', 'b', 1)")
    conn.close()
    assert _version(tmp_path / "db" / "kit.db") == 3
    assert [p.name for p in (tmp_path / "db").iterdir()] == ["kit.db"]


def test_an_older_database_is_copied_then_upgraded(tmp_path: Path) -> None:
    path = tmp_path / "kit.db"
    _make_v1(path)
    conn = _sqlite().open_database(path, 3, V3, UPGRADES, pragmas=["foreign_keys=ON"])
    assert conn.execute("SELECT name, note, done FROM items").fetchall() == [("kept", None, None)]
    assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    conn.close()
    assert _version(path) == 3
    (copy,) = tmp_path.glob("kit.schema1.*.db")
    assert _version(copy) == 1
    assert _query(copy, "SELECT name FROM items") == [("kept",)]


def test_a_retried_upgrade_makes_one_copy(tmp_path: Path) -> None:
    """Home Assistant retries a failed setup: every try of the same upgrade uses the first
    try's copy, until the database changes."""
    path = tmp_path / "kit.db"
    _make_v1(path)
    broken = {2: UPGRADES[2], 3: "ALTER TABLE missing ADD COLUMN done INT;"}
    for _ in range(3):
        with pytest.raises(sqlite3.OperationalError):
            _sqlite().open_database(path, 3, V3, broken)
    assert len(list(tmp_path.glob("kit.schema1.*.db"))) == 1
    conn = sqlite3.connect(path)
    conn.execute("INSERT INTO items (name) VALUES ('later')")
    conn.commit()
    conn.close()
    _sqlite().open_database(path, 3, V3, UPGRADES).close()  # changed since: a copy of its own
    rows = sorted(
        _query(copy, "SELECT name FROM items") for copy in tmp_path.glob("kit.schema1.*.db")
    )
    assert rows == [[("kept",)], [("kept",), ("later",)]]


def test_upgrades_can_be_a_function_of_the_old_version(tmp_path: Path) -> None:
    path = tmp_path / "kit.db"
    _make_v1(path)
    seen = []

    def upgrade(old: int) -> str:
        seen.append(old)
        return "".join(UPGRADES[v] for v in (2, 3) if old < v)

    _sqlite().open_database(path, 3, V3, upgrade, copy_before_upgrade=False).close()
    assert seen == [1]
    assert _version(path) == 3
    assert not list(tmp_path.glob("kit.schema1.*"))


def test_a_failed_upgrade_changes_nothing(tmp_path: Path) -> None:
    path = tmp_path / "kit.db"
    _make_v1(path)
    broken = {2: UPGRADES[2], 3: "ALTER TABLE missing ADD COLUMN done INT;"}
    with pytest.raises(sqlite3.OperationalError):
        _sqlite().open_database(path, 3, V3, broken)
    assert _version(path) == 1
    columns = [r[1] for r in _query(path, "PRAGMA table_info(items)")]
    assert columns == ["id", "name"]  # the first step rolled back too


def test_a_newer_database_is_refused_and_left_alone(tmp_path: Path) -> None:
    path = tmp_path / "kit.db"
    _sqlite().open_database(path, 3, V3, UPGRADES).close()
    before = path.read_bytes()
    with pytest.raises(_sqlite().SchemaTooNew, match="schema 3"):
        _sqlite().open_database(path, 1, V1)
    assert path.read_bytes() == before
    assert [p.name for p in tmp_path.iterdir()] == ["kit.db"]


def test_database_info(tmp_path: Path) -> None:
    path = tmp_path / "kit.db"
    assert _sqlite().database_info(path) == {"file": "kit.db", "exists": False}
    _make_v1(path)
    info = _sqlite().database_info(path)
    assert info["schema_version"] == 1
    assert info["bytes"] == path.stat().st_size


def test_the_schema_runs_on_every_open(tmp_path: Path) -> None:
    path = tmp_path / "kit.db"
    _make_v1(path)
    index = V1 + " CREATE INDEX IF NOT EXISTS items_name ON items (name);"
    _sqlite().open_database(path, 1, index).close()
    assert _query(path, "SELECT name FROM sqlite_master WHERE type = 'index'") == [("items_name",)]
    assert _query(path, "SELECT name FROM items") == [("kept",)]
    assert not list(tmp_path.glob("kit.schema*"))  # same version: no copy
