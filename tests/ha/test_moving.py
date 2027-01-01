"""The raw readings' move from <config>/mojelektro_stats/ to <config>/.storage/ (moving.py)."""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from pathlib import Path
from unittest.mock import AsyncMock, patch

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
import pytest
from pytest_homeassistant.common import MockConfigEntry

from custom_components.mojelektro_stats.const import (
    CONF_SERVER,
    CONF_TOKEN,
    CONF_USAGE_POINTS,
    DB_FILE,
    DOMAIN,
    SERVER_TEST,
)
from custom_components.mojelektro_stats.moving import async_move_files

pytestmark = [
    pytest.mark.ha,
    pytest.mark.usefixtures("recorder_mock", "enable_custom_integrations"),
]


@pytest.fixture
def folders(hass: HomeAssistant, tmp_path: Path) -> Iterator[tuple[Path, Path]]:
    """The old and the new folder, in a configuration folder of the test's own."""
    client = AsyncMock()
    client.__aenter__.return_value = client
    with (
        patch.object(hass.config, "config_dir", str(tmp_path)),
        patch("custom_components.mojelektro_stats._make_client", return_value=client),
    ):
        yield tmp_path / DOMAIN, tmp_path / ".storage" / DOMAIN


def _entry(hass: HomeAssistant, version: int = 3) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN,
        version=version,
        minor_version=2 if version == 3 else 1,
        data={CONF_TOKEN: "tok", CONF_SERVER: SERVER_TEST, CONF_USAGE_POINTS: []},
    )
    entry.add_to_hass(hass)
    return entry


def _fill(folder: Path) -> dict[str, bytes]:
    folder.mkdir(parents=True)
    (folder / DB_FILE).write_bytes(b"readings")
    (folder / "readings.db-journal").write_bytes(b"a write cut short")
    return _files(folder)


def _files(folder: Path) -> dict[str, bytes]:
    return {p.name: p.read_bytes() for p in folder.iterdir()}


@pytest.mark.parametrize("version", [3, 4])  # 4: added again after it was deleted
async def test_the_first_start_moves_the_whole_folder(
    hass: HomeAssistant, folders: tuple[Path, Path], version: int
) -> None:
    old, new = folders
    files = _fill(old)
    entry = _entry(hass, version)
    assert await hass.config_entries.async_setup(entry.entry_id)
    assert not old.exists()
    assert _files(new) == files
    assert (entry.version, entry.minor_version) == (4, 1)  # an older release refuses it

    assert await hass.config_entries.async_reload(entry.entry_id)  # moved already
    assert _files(new) == files


async def test_without_raw_readings_there_is_nothing_to_move(
    hass: HomeAssistant, folders: tuple[Path, Path]
) -> None:
    entry = _entry(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    assert entry.version == 4
    assert not any(folder.exists() for folder in folders)


async def test_meters_starting_at_once_move_the_shared_file_once(
    hass: HomeAssistant, folders: tuple[Path, Path]
) -> None:
    old, new = folders
    files = _fill(old)
    entries = [_entry(hass) for _ in range(6)]
    await asyncio.gather(*(async_move_files(hass, entry) for entry in entries))
    assert not old.exists()
    assert _files(new) == files
    assert {entry.version for entry in entries} == {4}


async def test_files_in_both_places_stop_the_setup_and_stay(
    hass: HomeAssistant, folders: tuple[Path, Path]
) -> None:
    before = [_fill(folder) for folder in folders]
    entry = _entry(hass)
    assert not await hass.config_entries.async_setup(entry.entry_id)
    assert entry.state is ConfigEntryState.SETUP_ERROR
    assert entry.error_reason_translation_key == "files_in_two_places"
    assert [_files(folder) for folder in folders] == before
    assert entry.version == 3  # the older release still works


async def test_a_failed_move_stops_the_setup_until_it_works(
    hass: HomeAssistant, folders: tuple[Path, Path]
) -> None:
    old, new = folders
    files = _fill(old)
    entry = _entry(hass)
    with patch.object(Path, "rename", side_effect=PermissionError(13, "Permission denied")):
        assert not await hass.config_entries.async_setup(entry.entry_id)
    assert entry.state is ConfigEntryState.SETUP_ERROR
    assert entry.error_reason_translation_key == "files_not_moved"
    assert "Permission denied" in (entry.reason or "")
    assert _files(old) == files
    assert not new.exists()
    assert entry.version == 3

    assert await hass.config_entries.async_reload(entry.entry_id)
    assert _files(new) == files


@pytest.mark.parametrize("problem", ["unreadable", "link", "no database"])
async def test_an_old_folder_it_cannot_judge_stops_the_setup(
    hass: HomeAssistant,
    folders: tuple[Path, Path],
    monkeypatch: pytest.MonkeyPatch,
    problem: str,
) -> None:
    """Never taken for a missing one: that would start with an empty database."""
    old, new = folders
    _fill(old)
    if problem == "unreadable":
        iterdir = Path.iterdir

        def refuse(self: Path) -> Iterator[Path]:
            if self == old:
                raise PermissionError(13, "Permission denied")
            return iterdir(self)

        monkeypatch.setattr(Path, "iterdir", refuse)
    elif problem == "link":
        old.rename(old.with_name("elsewhere"))
        old.symlink_to("elsewhere")
    else:
        (old / DB_FILE).unlink()  # its journal is still there
    entry = _entry(hass)
    assert not await hass.config_entries.async_setup(entry.entry_id)
    assert entry.error_reason_translation_key == "files_not_moved"
    assert not new.exists()
    assert entry.version == 3
