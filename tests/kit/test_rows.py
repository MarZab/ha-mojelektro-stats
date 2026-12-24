"""Tests of the table helpers (_kit/rows.py), from ha-integration-kit.

Do not edit: `mise run kit:update` replaces this folder.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime
import importlib
from pathlib import Path
import sqlite3
from types import ModuleType
from typing import Any

import pytest

from .plugin import component_domain

AT = datetime(2026, 12, 4, 8, 30, 1, 123456, tzinfo=UTC)


def _rows() -> ModuleType:
    return importlib.import_module(f"custom_components.{component_domain()}._kit.rows")


def _items(r: ModuleType) -> Any:
    return r.Table(
        "items",
        (
            r.text("id", "TEXT PRIMARY KEY"),
            r.text("name", "TEXT NOT NULL"),
            r.time("due_at"),
            r.day("day"),
            r.flag("done"),
            r.real("position").added(2),
            r.json("tags", dump=list).added(3),
            r.integer("size", "INTEGER NOT NULL DEFAULT 0").added(3),
        ),
        indexes={"items_due": "due_at", "items_position": "position, id"},
    )


def _open(r: ModuleType, path: Path) -> sqlite3.Connection:
    sqlite = importlib.import_module(f"custom_components.{component_domain()}._kit.sqlite")
    items = _items(r)
    conn: sqlite3.Connection = sqlite.open_database(path, 3, r.schema(items), r.upgrades(items))
    return conn


@dataclass
class Item:
    id: str
    name: str
    due_at: datetime | None
    day: date | None
    done: bool
    position: float | None
    tags: tuple[str, ...]
    size: int


def test_rows_store_values_as_sql_compares_them_and_load_them_back(tmp_path: Path) -> None:
    r = _rows()
    items, conn = _items(r), _open(r, tmp_path / "items.db")
    item = Item("a", "Milk", AT, date(2026, 12, 4), True, 1.5, ("x", "y"), 2)
    conn.execute(items.insert(), items.row(item))  # a dataclass
    conn.execute(items.insert(), items.row({"id": "b", "name": "Eggs", "size": 0}))  # a dict

    stored = conn.execute("SELECT * FROM items WHERE id = 'a'").fetchone()
    assert stored == ("a", "Milk", 1796373001123456, "2026-12-04", 1, 1.5, '["x", "y"]', 2)
    assert items.select(conn, r.eq(id="a")) == [
        {**item.__dict__, "tags": ["x", "y"]}  # JSON lists load as lists
    ]
    assert items.select(conn, r.eq(id="b"))[0] | {"done": None} == {
        "id": "b", "name": "Eggs", "due_at": None, "day": None, "done": None,
        "position": None, "tags": None, "size": 0,
    }  # fmt: skip
    conn.close()


@pytest.mark.parametrize(
    ("where", "ids"),
    [
        ("all", ["a", "b", "c"]),
        ("eq_none", ["c"]),
        ("before", ["a", "b"]),
        ("or", ["a", "c"]),
        ("one_of", ["b", "c"]),
        ("one_of_nothing", []),
    ],
)
def test_where_pieces_combine_and_store_their_values(
    tmp_path: Path, where: str, ids: list[str]
) -> None:
    r = _rows()
    items, conn = _items(r), _open(r, tmp_path / "items.db")
    for n, (done, due) in enumerate([(True, AT), (False, AT.replace(hour=7)), (False, None)]):
        row = {"id": "abc"[n], "name": "x", "done": done, "due_at": due, "size": 0}
        conn.execute(items.insert(), items.row(row))
    pieces = {
        "all": None,
        "eq_none": r.eq(due_at=None, done=False),
        "before": r.Q("due_at <= ?", AT),
        "or": r.eq(done=True) | r.eq(due_at=None),
        "one_of": r.one_of("id", ["b", "c"]) & r.ALL,
        "one_of_nothing": r.one_of("id", []),
    }
    assert [row["id"] for row in items.select(conn, pieces[where], "id")] == ids
    assert items.count(conn, pieces[where]) == len(ids)
    conn.close()


def test_upsert_keeps_what_it_is_told_to(tmp_path: Path) -> None:
    r = _rows()
    items, conn = _items(r), _open(r, tmp_path / "items.db")
    conn.execute(items.upsert("id"), items.row({"id": "a", "name": "first", "size": 1}))
    second = items.row({"id": "a", "name": "second", "size": 9})
    conn.execute(items.upsert("id", keep=["size"]), second)
    assert conn.execute("SELECT name, size FROM items").fetchall() == [("second", 1)]
    narrow = items.without("tags", "size")
    assert "tags" not in narrow.cols
    conn.execute(narrow.insert("INSERT OR REPLACE"), narrow.row({"id": "a", "name": "third"}))
    assert conn.execute("SELECT name, size FROM items").fetchall() == [("third", 0)]
    conn.close()


def test_update_sets_some_columns_of_the_rows_it_matches(tmp_path: Path) -> None:
    r = _rows()
    items, conn = _items(r), _open(r, tmp_path / "items.db")
    for id_ in ("a", "b"):
        conn.execute(items.insert(), items.row({"id": id_, "name": id_, "size": 1}))
    assert items.update(conn, {"due_at": AT, "tags": ("x",)}, r.eq(id="a")) == 1
    row = items.select(conn, r.eq(id="a"))[0]
    assert (row["name"], row["due_at"], row["tags"], row["size"]) == ("a", AT, ["x"], 1)
    assert items.select(conn, r.eq(id="b"))[0]["due_at"] is None
    assert items.update(conn, {"done": True}, r.ALL) == 2
    with pytest.raises(ValueError, match="nope"):
        items.update(conn, {"nope": 1}, r.ALL)
    with pytest.raises(ValueError, match="no columns"):
        items.update(conn, {}, r.ALL)
    conn.close()


def test_upgrades_come_from_the_versions_the_columns_were_added_in(tmp_path: Path) -> None:
    r = _rows()
    items = _items(r)
    assert items.upgrade(1) == (
        "ALTER TABLE items ADD COLUMN position REAL; ALTER TABLE items ADD COLUMN tags TEXT; "
        "ALTER TABLE items ADD COLUMN size INTEGER NOT NULL DEFAULT 0; "
    )
    assert items.upgrade(3) == ""
    assert "position" not in r.schema(items, at=1)
    assert "items_position" not in r.schema(items, at=1)  # its column is newer
    assert r.Table("later", (r.text("id"),), since=2).upgrade(1) == ""  # created whole
    assert r.upgrade_differences(tmp_path, 3, items) == []


def test_upgrade_differences_names_what_an_upgrade_gets_wrong(tmp_path: Path) -> None:
    r = _rows()
    no_default = r.Table("t", (r.text("id"), r.integer("n", "INTEGER NOT NULL").added(2)))
    (problem,) = r.upgrade_differences(tmp_path / "a", 2, no_default)
    assert problem.startswith("from version 1: Cannot add a NOT NULL column")
    too_new = r.Table("t", (r.text("id"), r.text("note").added(3)))
    assert r.upgrade_differences(tmp_path / "b", 2, too_new) == [
        "a table or column says version 3, the schema is version 2"
    ]


def test_a_flag_added_later_upgrades_an_older_file(tmp_path: Path) -> None:
    """flag() is NOT NULL with a DEFAULT: SQLite adds no NOT NULL column without one, so a flag
    with .added(n) would fail every upgrade."""
    r = _rows()
    sqlite = importlib.import_module(f"custom_components.{component_domain()}._kit.sqlite")
    first = r.Table("notes", (r.text("id", "TEXT PRIMARY KEY"),))
    conn = sqlite.open_database(tmp_path / "notes.db", 1, r.schema(first), r.upgrades(first))
    conn.execute(first.insert(), first.row({"id": "a"}))
    conn.close()
    second = r.Table("notes", (r.text("id", "TEXT PRIMARY KEY"), r.flag("done").added(2)))
    conn = sqlite.open_database(tmp_path / "notes.db", 2, r.schema(second), r.upgrades(second))
    assert second.select(conn) == [{"id": "a", "done": False}]
    conn.close()
