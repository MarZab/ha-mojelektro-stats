"""The raw readings: what is stored, when, and what happens to the file."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import closing
from datetime import UTC, date, datetime
import json
from pathlib import Path
import sqlite3
from typing import Any
from unittest.mock import AsyncMock, patch

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
import pytest
from pytest_homeassistant.common import MockConfigEntry

from custom_components.mojelektro_stats import async_remove_entry
from custom_components.mojelektro_stats.backup import async_post_backup, async_pre_backup
from custom_components.mojelektro_stats.const import (
    CONF_IDENTIFIKATOR,
    CONF_ROUTING,
    CONF_SERVER,
    CONF_TOKEN,
    CONF_USAGE_POINTS,
    DOMAIN,
    SERVER_TEST,
    SINK_RAW,
    SINK_STATISTICS,
)
from custom_components.mojelektro_stats.diagnostics import async_get_config_entry_diagnostics
from custom_components.mojelektro_stats.sinks.raw import RawSink
from mojelektro_api import BY_NAME

pytestmark = pytest.mark.ha

ENERGY = BY_NAME["A_PLUS_15MIN"]
POWER = BY_NAME["P_PLUS_15MIN"]
METER = "4-1234567"
FLAGS = [{"readingQualityType": "1.2.3"}]


def _reading(stamp: str, value: str | None, flags: list[dict[str, Any]] | None = None) -> Any:
    return {"timestamp": stamp, "value": value, "readingQualities": flags or []}


FIRST = _reading("2026-06-19T00:15:00+02:00", "0.25", FLAGS)
SECOND = _reading("2026-06-19T00:30:00+02:00", "0.5")


@pytest.fixture
def path(hass: HomeAssistant, tmp_path: Path) -> Iterator[Path]:
    """Home Assistant's config folder is a new one: the tests share the usual one."""
    with patch.object(hass.config, "config_dir", str(tmp_path)):
        yield tmp_path / ".storage" / DOMAIN / "readings.db"


def _stored(path: Path) -> list[tuple[Any, ...]]:
    with closing(sqlite3.connect(path)) as conn:
        return conn.execute(
            "SELECT usage_point, reading_type, read_at, value, qualities FROM readings"
            " ORDER BY usage_point, reading_type, read_at"
        ).fetchall()


def _us(stamp: str) -> int:
    return int(datetime.fromisoformat(stamp).astimezone(UTC).timestamp()) * 1_000_000


async def test_stores_readings_as_received(hass: HomeAssistant, path: Path) -> None:
    sink = RawSink(hass)
    await sink.write(METER, ENERGY, [FIRST, SECOND])
    await sink.async_close()
    assert _stored(path) == [
        (METER, "A_PLUS_15MIN", _us(FIRST["timestamp"]), 0.25, json.dumps(FLAGS)),
        (METER, "A_PLUS_15MIN", _us(SECOND["timestamp"]), 0.5, None),
    ]


async def test_a_reading_again_replaces_and_a_missing_one_stays(
    hass: HomeAssistant, path: Path
) -> None:
    sink = RawSink(hass)
    await sink.write(METER, ENERGY, [FIRST, SECOND])
    corrected = _reading(FIRST["timestamp"], "0.75")
    window = (date(2026, 6, 19), date(2026, 6, 20))
    await sink.write(METER, ENERGY, [corrected], replace_window=window)  # a backfill
    await sink.async_close()
    assert [(row[3], row[4]) for row in _stored(path)] == [(0.75, None), (0.5, None)]


async def test_the_repeated_hour_in_autumn_keeps_both_readings(
    hass: HomeAssistant, path: Path
) -> None:
    sink = RawSink(hass)
    summer = _reading("2026-10-25T02:15:00+02:00", "1")
    winter = _reading("2026-10-25T02:15:00+01:00", "2")
    await sink.write(METER, ENERGY, [summer, winter])
    await sink.async_close()
    assert [row[3] for row in _stored(path)] == [1.0, 2.0]


async def test_unusable_readings_are_skipped(hass: HomeAssistant, path: Path) -> None:
    sink = RawSink(hass)
    bad = [
        _reading("2026-06-19T00:15:00+02:00", None),
        _reading("2026-06-19T00:30:00+02:00", "x"),
        _reading("2026-06-19T00:45:00", "1"),  # no time zone
        _reading("soon", "1"),
        {},
    ]
    await sink.write(METER, ENERGY, bad)
    assert not path.exists()
    await sink.write(METER, ENERGY, [*bad, SECOND])
    await sink.async_close()
    assert [row[3] for row in _stored(path)] == [0.5]


async def test_two_meters_share_the_file(hass: HomeAssistant, path: Path) -> None:
    one, two = RawSink(hass), RawSink(hass)
    await one.write(METER, ENERGY, [FIRST])
    await two.write("4-7654321", ENERGY, [FIRST])
    await one.write(METER, POWER, [FIRST])
    await one.async_close()
    await two.async_close()
    assert [row[:2] for row in _stored(path)] == [
        (METER, "A_PLUS_15MIN"),
        (METER, "P_PLUS_15MIN"),
        ("4-7654321", "A_PLUS_15MIN"),
    ]


def _entry(hass: HomeAssistant, routing: dict[str, list[str]]) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN,
        version=3,
        minor_version=2,
        title="Home",
        data={
            CONF_TOKEN: "tok",
            CONF_SERVER: SERVER_TEST,
            CONF_USAGE_POINTS: [{CONF_IDENTIFIKATOR: METER}],
        },
        options={CONF_ROUTING: routing},
    )
    entry.add_to_hass(hass)
    return entry


@pytest.fixture
def api() -> Iterator[AsyncMock]:
    client = AsyncMock()
    client.__aenter__.return_value = client
    client.get_meter_readings.return_value = {
        "intervalBlocks": [
            {
                "readingType": info.code.value.removeprefix("ReadingType="),
                "intervalReadings": [FIRST, SECOND],
            }
            for info in (ENERGY, POWER)
        ]
    }
    with patch("custom_components.mojelektro_stats._make_client", return_value=client):
        yield client


async def test_a_sync_stores_only_the_measurements_set_to_raw(
    recorder_mock: object,
    enable_custom_integrations: object,
    hass: HomeAssistant,
    path: Path,
    api: AsyncMock,
) -> None:
    entry = _entry(hass, {ENERGY.name: [SINK_STATISTICS, SINK_RAW], POWER.name: [SINK_STATISTICS]})
    assert await hass.config_entries.async_setup(entry.entry_id)
    assert {row[1] for row in _stored(path)} == {ENERGY.name}

    diagnostics = await async_get_config_entry_diagnostics(hass, entry)
    info = diagnostics["data"]["raw_readings"]
    assert info["schema_version"] == 1
    assert info["bytes"] > 0

    # During a backup a write waits; afterwards it goes on.
    raw = entry.runtime_data.raw
    await async_pre_backup(hass)
    assert raw.access.held
    write = hass.async_create_task(
        raw.write(METER, ENERGY, [_reading(FIRST["timestamp"], "9")]), eager_start=True
    )
    assert _stored(path)[0][3] == 0.25
    assert not write.done()
    await async_post_backup(hass)
    await write
    assert _stored(path)[0][3] == 9.0

    # Unloading closes the file; deleting the integration leaves it.
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert raw.access.closed
    await async_remove_entry(hass, entry)
    assert len(_stored(path)) == 2


async def test_configure_offers_and_saves_raw_readings(
    recorder_mock: object,
    enable_custom_integrations: object,
    hass: HomeAssistant,
    path: Path,
    api: AsyncMock,
) -> None:
    entry = _entry(hass, {})
    assert await hass.config_entries.async_setup(entry.entry_id)
    menu = await hass.config_entries.options.async_init(entry.entry_id)
    form = await hass.config_entries.options.async_configure(
        menu["flow_id"], {"next_step_id": "edit_measurements"}
    )
    schema = form["data_schema"]
    assert schema is not None
    offered = {str(key): field.config["options"] for key, field in schema.schema.items()}
    assert SINK_RAW in [option["value"] for option in offered[ENERGY.name]]
    await hass.config_entries.options.async_configure(menu["flow_id"], {ENERGY.name: [SINK_RAW]})
    await hass.config_entries.options.async_configure(menu["flow_id"], {"next_step_id": "save"})
    await hass.async_block_till_done()
    assert entry.options[CONF_ROUTING][ENERGY.name] == [SINK_RAW]
    for language in ("en", "sl"):
        file = (
            Path(__file__).parents[2] / f"custom_components/{DOMAIN}/translations/{language}.json"
        )
        assert json.loads(file.read_text())["selector"]["sink"]["options"][SINK_RAW]


async def test_no_file_while_nothing_is_stored_raw(
    recorder_mock: object,
    enable_custom_integrations: object,
    hass: HomeAssistant,
    path: Path,
    api: AsyncMock,
) -> None:
    entry = _entry(hass, {ENERGY.name: [SINK_STATISTICS]})
    assert await hass.config_entries.async_setup(entry.entry_id)
    diagnostics = await async_get_config_entry_diagnostics(hass, entry)
    assert diagnostics["data"]["raw_readings"]["exists"] is False
    await async_pre_backup(hass)
    await async_post_backup(hass)
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert not path.parent.exists()


async def test_a_broken_file_fails_the_sync_and_keeps_its_position(
    recorder_mock: object,
    enable_custom_integrations: object,
    hass: HomeAssistant,
    path: Path,
    api: AsyncMock,
) -> None:
    entry = _entry(hass, {ENERGY.name: [SINK_RAW]})
    assert await hass.config_entries.async_setup(entry.entry_id)
    coordinator = entry.runtime_data
    coordinator.last_synced_end[METER] = date(2026, 6, 1)
    with patch.object(coordinator.raw, "_db") as database:
        database.put.side_effect = sqlite3.OperationalError("broken")
        await coordinator.async_refresh()
    assert not coordinator.last_update_success
    assert coordinator.last_synced_end[METER] == date(2026, 6, 1)

    await coordinator.async_refresh()
    assert coordinator.last_update_success
    assert coordinator.last_synced_end[METER] > date(2026, 6, 1)
    assert entry.state is ConfigEntryState.LOADED


async def test_a_failed_write_stores_nothing(hass: HomeAssistant, path: Path) -> None:
    sink = RawSink(hass)
    await sink.write(METER, ENERGY, [FIRST])
    good = (METER, ENERGY.name, 1, 1.0, None)
    with pytest.raises(sqlite3.IntegrityError):
        await sink.access.write(sink._db.put, [good, (METER, ENERGY.name, 2, None, None)])
    await sink.write(METER, ENERGY, [SECOND])
    await sink.async_close()
    assert [row[3] for row in _stored(path)] == [0.25, 0.5]
