"""Tests of what a deleted integration leaves behind (_kit/remove.py), from ha-integration-kit.

Do not edit: `mise run kit:update` replaces this folder.
"""

from __future__ import annotations

from datetime import timedelta
import importlib
import logging
from pathlib import Path
from typing import Any

from freezegun.api import FrozenDateTimeFactory
from homeassistant.config_entries import SOURCE_IGNORE
from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store
import pytest
from pytest_homeassistant.common import MockConfigEntry, async_fire_time_changed

from .plugin import component_domain

# a domain without an integration: Home Assistant calls no async_remove_entry of its own for it
DOMAIN = "kit_remove_test"


def _remove_module():  # type: ignore[no-untyped-def]
    return importlib.import_module(f"custom_components.{component_domain()}._kit.remove")


async def _store(hass: HomeAssistant, key: str) -> Store[dict[str, Any]]:
    store: Store[dict[str, Any]] = Store(hass, 1, key)
    await store.async_save({"a": 1})
    return store


async def test_an_entry_takes_its_own_the_last_one_everything_but_the_records(
    hass: HomeAssistant, caplog: pytest.LogCaptureFixture, tmp_path: Path
) -> None:
    kit, domain = _remove_module(), DOMAIN
    hass.config.config_dir = str(tmp_path)
    first, second = (MockConfigEntry(domain=domain) for _ in range(2))
    first.add_to_hass(hass)
    second.add_to_hass(hass)
    stores = {k: await _store(hass, f"{domain}.{k}") for k in ("first", "second", "shared")}
    cache = kit.cache_folder(hass, domain)
    (cache / "frontend" / "1").mkdir(parents=True)
    (cache / "frontend" / "2").mkdir(parents=True)
    (cache / "first").mkdir()
    (cache / "frontend" / "2" / "app.js").write_text("served")
    kit.in_use(hass, cache / "frontend" / "2")
    records = kit.data_folder(hass, domain) / "records.db"
    assert records == tmp_path / ".storage" / domain / "records.db"
    records.parent.mkdir(parents=True)
    records.write_text("years of them")
    other = Path(hass.config.path(".cache", "other"))
    other.mkdir(parents=True)
    cleaned: list[str] = []

    async def cleanup() -> None:
        cleaned.append("grants")

    kit.on_last_removal(hass, domain, cleanup)

    async def delete(entry: MockConfigEntry, name: str) -> None:
        # Home Assistant takes the entry out of its list before async_remove_entry
        await hass.config_entries.async_remove(entry.entry_id)
        await kit.async_remove_data(
            hass,
            entry,
            entry_stores=[f"{domain}.{name}"],
            entry_folders=[cache / name] if name == "first" else [],
            stores=[f"{domain}.shared"],
            kept=[records],
        )

    await delete(second, "second")  # the first one is still there
    assert await stores["second"].async_load() is None
    assert await stores["shared"].async_load() == {"a": 1}
    assert (cache / "frontend" / "1").is_dir()
    assert not cleaned

    await delete(first, "first")
    assert await stores["shared"].async_load() is None
    assert await stores["first"].async_load() is None
    assert cleaned == ["grants"]
    # the cache went, but not the version a page still uses, nor another domain's
    assert sorted(p.relative_to(cache).as_posix() for p in cache.rglob("*")) == [
        "frontend",
        "frontend/2",
        "frontend/2/app.js",
    ]
    assert other.is_dir()
    assert records.read_text() == "years of them"
    assert caplog.text.count(f"its data stays in {records}") == 2  # after each


@pytest.mark.parametrize(
    ("arguments", "message"),
    [
        ({"entry_stores": ["core.config"]}, "not a store of"),
        ({"stores": ["other.x"]}, "not a store of"),
        ({"entry_stores": [f"{DOMAIN}./../core.config"]}, "not a store of"),
        ({"entry_stores": [f"{DOMAIN}.a\\b"]}, "not a store of"),
        ({"stores": [f"{DOMAIN}..x"]}, "not a store of"),
        ({"entry_folders": [".."]}, "not a folder inside"),
    ],
)
async def test_nothing_outside_its_own_places_is_removed(
    hass: HomeAssistant, arguments: dict[str, Any], message: str
) -> None:
    kit, domain = _remove_module(), DOMAIN
    entry = MockConfigEntry(domain=domain)
    if "entry_folders" in arguments:
        cache = kit.cache_folder(hass, domain)
        arguments = {"entry_folders": [cache / f for f in arguments["entry_folders"]]}
    with pytest.raises(ValueError, match=message):
        await kit.async_remove_data(hass, entry, **arguments)


async def test_the_cache_folder_itself_is_no_entry_folder(
    hass: HomeAssistant, tmp_path: Path
) -> None:
    """An entry's folder is inside .cache/<domain>/, never that folder itself (the domain's, which
    goes only with its last entry): refused, and nothing is removed."""
    kit, domain = _remove_module(), DOMAIN
    hass.config.config_dir = str(tmp_path)
    MockConfigEntry(domain=domain).add_to_hass(hass)  # another entry: not the last one
    entry = MockConfigEntry(domain=domain)
    cache = kit.cache_folder(hass, domain)
    (cache / "frontend").mkdir(parents=True)
    for folder in (cache, cache / "frontend" / ".."):
        with pytest.raises(ValueError, match="not a folder inside"):
            await kit.async_remove_data(hass, entry, entry_folders=[folder])
    assert (cache / "frontend").is_dir()


async def test_kept_paths_inside_the_cache_stay(hass: HomeAssistant, tmp_path: Path) -> None:
    kit, domain = _remove_module(), DOMAIN
    hass.config.config_dir = str(tmp_path)
    entry = MockConfigEntry(domain=domain)
    cache = kit.cache_folder(hass, domain)
    (cache / "frontend").mkdir(parents=True)
    records = cache / "records" / "my.db"
    records.parent.mkdir()
    records.write_text("years of them")
    await kit.async_remove_data(hass, entry, kept=[records])
    assert records.read_text() == "years of them"
    assert not (cache / "frontend").exists()


async def test_an_ignored_entry_does_not_keep_the_last_ones_data(
    hass: HomeAssistant, tmp_path: Path
) -> None:
    """An ignored discovery is no entry the person uses: the last real one takes everything."""
    kit, domain = _remove_module(), DOMAIN
    hass.config.config_dir = str(tmp_path)
    MockConfigEntry(domain=domain, source=SOURCE_IGNORE).add_to_hass(hass)
    entry = MockConfigEntry(domain=domain)
    shared = await _store(hass, f"{domain}.shared")
    cleaned: list[str] = []

    async def cleanup() -> None:
        cleaned.append("grants")

    kit.on_last_removal(hass, domain, cleanup)
    await kit.async_remove_data(hass, entry, stores=[f"{domain}.shared"])
    assert await shared.async_load() is None
    assert cleaned == ["grants"]


async def test_a_store_given_as_itself_drops_its_pending_save(
    hass: HomeAssistant, tmp_path: Path, freezer: FrozenDateTimeFactory
) -> None:
    """The integration's own Store with a delayed save waiting: removed through that Store, the
    save is dropped and does not write the file again."""
    kit, domain = _remove_module(), DOMAIN
    hass.config.config_dir = str(tmp_path)
    entry = MockConfigEntry(domain=domain)
    store = await _store(hass, f"{domain}.{entry.entry_id}")
    store.async_delay_save(lambda: {"a": 2}, 1)
    await kit.async_remove_data(hass, entry, entry_stores=[store])
    freezer.tick(timedelta(seconds=5))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert await Store[dict[str, Any]](hass, 1, store.key).async_load() is None


async def test_a_removed_store_takes_its_upgrade_copies(
    hass: HomeAssistant, tmp_path: Path
) -> None:
    """A VersionedStore copies its file before an upgrade (<key>.v<major>.<minor>.<time>): the
    copies of a removed store go with it; another store's, and files only named alike, stay."""
    kit, domain = _remove_module(), DOMAIN
    hass.config.config_dir = str(tmp_path)
    entry = MockConfigEntry(domain=domain)
    key = f"{domain}.{entry.entry_id}"
    await _store(hass, key)
    storage = tmp_path / ".storage"
    storage.mkdir(exist_ok=True)  # the tests' stores are kept in memory, the copies are files
    for name in (
        f"{key}.v1.1.20261219T085122",
        f"{key}.v1.1.notes",
        f"{domain}.other.v1.1.20261219T085122",
    ):
        (storage / name).write_text("{}")
    await kit.async_remove_data(hass, entry, entry_stores=[key])
    left = {p.name for p in storage.iterdir() if p.name.startswith(domain)}
    assert left == {f"{domain}.other.v1.1.20261219T085122", f"{key}.v1.1.notes"}


@pytest.fixture(autouse=True)
def _info(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO)
