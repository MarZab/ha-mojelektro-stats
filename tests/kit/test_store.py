"""The kit's versioned Store (_kit/store.py), and every one the component declares: a saved file
of each version loads as the newest.

Do not edit: `mise run kit:update` replaces this folder.
"""

from __future__ import annotations

import importlib
import json
from pathlib import Path
import pkgutil
from typing import Any, ClassVar

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.storage import Store
import pytest

from .plugin import ROOT, component_domain

DOMAIN = component_domain()
kit = importlib.import_module(f"custom_components.{DOMAIN}._kit.store")
KEY = "kit_test.notes"


def _add_colour(data: dict[str, Any]) -> dict[str, Any]:
    return {**data, "notes": [{"colour": "yellow", **n} for n in data["notes"]]}


def _to_by_id(data: dict[str, Any]) -> dict[str, Any]:
    return {"by_id": {n["id"]: n for n in data["notes"]}}


class Notes(kit.VersionedStore[dict[str, Any]]):  # type: ignore[name-defined,misc]
    VERSION = 2
    MINOR_VERSION = 1
    UPGRADES: ClassVar[kit.Upgrades] = {
        (1, 2): _add_colour,  # 1.2: notes have a colour
        (2, 1): _to_by_id,  # 2.1: notes by id
    }


def _saved(hass_storage: dict[str, Any], version: tuple[int, int], data: Any) -> None:
    envelope = {"version": version[0], "minor_version": version[1], "key": KEY}
    hass_storage[KEY] = {**envelope, "data": data}


async def test_an_old_file_is_upgraded_step_by_step_after_a_copy(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    _saved(hass_storage, (1, 1), {"notes": [{"id": "a"}]})
    store = Notes(hass, KEY)

    data = await store.async_load()

    assert data == {"by_id": {"a": {"id": "a", "colour": "yellow"}}}
    assert hass_storage[KEY]["version"] == 2
    assert hass_storage[KEY]["data"] == data
    assert store.copied is not None
    assert store.copied.startswith(f"{KEY}.v1.1.")
    assert hass_storage[store.copied]["data"] == {"notes": [{"id": "a"}]}
    copy = hass_storage[store.copied]
    assert (copy["version"], copy["minor_version"]) == (1, 1)


async def test_the_current_version_loads_as_it_is(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    _saved(hass_storage, (2, 1), {"by_id": {}})
    store = Notes(hass, KEY)
    assert await store.async_load() == {"by_id": {}}
    assert store.copied is None
    assert await Notes(hass, "kit_test.none").async_load() is None


async def test_a_newer_minor_version_keeps_what_this_release_does_not_know(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    newer = {"by_id": {}, "pinned": ["a"]}
    _saved(hass_storage, (2, 5), newer)
    store = Notes(hass, KEY)
    assert await store.async_load() == newer
    assert store.copied is None
    await store.async_save(kit.keep_unknown(newer, {"by_id": {"b": {"id": "b"}}}))
    assert hass_storage[KEY]["data"] == {"by_id": {"b": {"id": "b"}}, "pinned": ["a"]}


async def test_a_newer_major_version_is_refused_and_never_written(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    _saved(hass_storage, (3, 1), {"shape": "new"})
    before = dict(hass_storage[KEY])
    store = Notes(hass, KEY)

    with pytest.raises(kit.StoreTooNew) as raised:
        await store.async_load()

    assert raised.value.translation_key == "store_too_new"
    assert raised.value.translation_placeholders == {"name": KEY, "version": "3"}
    await store.async_save({"by_id": {}})
    assert hass_storage[KEY] == before


async def test_an_upgrade_waits_for_its_copy(
    hass: HomeAssistant, hass_storage: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    _saved(hass_storage, (1, 1), {"notes": []})

    original = Store.async_load

    async def load(self: Store[Any]) -> Any:
        return None if ".v1.1." in self.key else await original(self)  # the copy went missing

    monkeypatch.setattr(Store, "async_load", load)
    with pytest.raises(HomeAssistantError, match="its copy"):
        await Notes(hass, KEY).async_load()
    assert hass_storage[KEY]["version"] == 1


def test_versions_are_checked_when_a_store_is_declared() -> None:
    with pytest.raises(TypeError, match=r"no upgrade makes version 1\.3"):

        class Skipped(kit.VersionedStore[Any]):  # type: ignore[name-defined,misc]
            MINOR_VERSION = 3
            UPGRADES: ClassVar[kit.Upgrades] = {(1, 2): dict}

    with pytest.raises(TypeError, match=r"upgrades start at 1\.2"):

        class First(kit.VersionedStore[Any]):  # type: ignore[name-defined,misc]
            UPGRADES: ClassVar[kit.Upgrades] = {(1, 1): dict}


async def test_upgrade_differences_finds_a_step_that_is_not_repeatable(
    hass: HomeAssistant, tmp_path: Path
) -> None:
    def write(version: str, data: Any) -> None:
        major, minor = version.split(".")
        envelope = {"version": int(major), "minor_version": int(minor), "key": "x", "data": data}
        (tmp_path / f"v{version}.json").write_text(json.dumps(envelope))

    assert await kit.upgrade_differences(hass, Notes, tmp_path) == [
        f"{tmp_path}: no v1.1.json, v1.2.json, v2.1.json (a file saved at each version)"
    ]
    write("1.1", {"notes": [{"id": "a"}]})
    write("1.2", {"notes": [{"id": "a", "colour": "yellow"}]})
    write("2.1", {"by_id": {"a": {"id": "a", "colour": "yellow"}}})
    assert await kit.upgrade_differences(hass, Notes, tmp_path) == []

    class Counter(kit.VersionedStore[Any]):  # type: ignore[name-defined,misc]
        MINOR_VERSION = 2
        UPGRADES: ClassVar[kit.Upgrades] = {(1, 2): lambda d: {"n": d["n"] + 1}}  # repeats

    write("1.1", {"n": 1})
    write("1.2", {"n": 2})
    [problem] = await kit.upgrade_differences(hass, Counter, tmp_path)
    assert "saved back as 1.1" in problem


def _stores() -> list[type[Any]]:
    """The versioned stores the component declares (in its modules and the kit's)."""
    package = importlib.import_module(f"custom_components.{DOMAIN}")
    for module in pkgutil.walk_packages(package.__path__, f"{package.__name__}."):
        importlib.import_module(module.name)
    found, todo = [], list(kit.VersionedStore.__subclasses__())
    while todo:
        cls = todo.pop()
        todo += cls.__subclasses__()
        if cls.__module__.startswith(f"custom_components.{DOMAIN}."):
            found.append(cls)
    return sorted(found, key=lambda c: c.__name__)


async def test_each_store_upgrades_from_every_version(hass: HomeAssistant) -> None:
    """A file saved at each version of each store: tests/fixtures/stores/<Class>/v<major>.<minor>
    .json (the kit's own in tests/kit/fixtures/stores/), copied from .storage/ when the version
    was released."""
    problems = []
    for cls in _stores():
        kit_store = "._kit." in cls.__module__
        tests = ROOT / "tests" / ("kit" if kit_store else "")
        folder = tests / "fixtures" / "stores" / cls.__name__
        found = await kit.upgrade_differences(hass, cls, folder)
        problems += [f"{cls.__name__}: {problem}" for problem in found]
    assert not problems, "\n".join(problems)
