"""Fixtures of this component; the template's are in tests/kit/plugin.py."""

from __future__ import annotations

from typing import Any

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
import pytest
from pytest_homeassistant.common import MockConfigEntry

from custom_components.mojelektro_stats.const import (
    CONF_SERVER,
    CONF_TOKEN,
    CONF_USAGE_POINTS,
    SERVER_TEST,
)

pytest_plugins = ["tests.kit.plugin"]


@pytest.fixture
def entry_data() -> dict[str, Any]:
    """An entry with no usage points: it sets up without calling Moj Elektro."""
    return {CONF_TOKEN: "test-api-token", CONF_SERVER: SERVER_TEST, CONF_USAGE_POINTS: []}


@pytest.fixture(autouse=True)
def recorder_before_hass(request: pytest.FixtureRequest) -> None:
    """The integration depends on the recorder, whose test fixture must come before `hass`: the
    kit's tests (tests/kit) get it here; this component's own request `recorder_mock` first."""
    if "tests/kit/" in request.node.path.as_posix() and "hass" in request.fixturenames:
        request.getfixturevalue("recorder_mock")


@pytest.fixture
async def setup_entry(hass: HomeAssistant, config_entry: MockConfigEntry) -> MockConfigEntry:
    """The kit's `setup_entry` for an entry at config version 2."""
    hass.config_entries.async_update_entry(config_entry, version=2)
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    assert config_entry.state is ConfigEntryState.LOADED
    return config_entry
