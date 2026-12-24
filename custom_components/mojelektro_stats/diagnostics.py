"""Diagnostics (the integration's page > Download diagnostics), for bug reports: the entry with
the API token, the meters' identifiers and names and the InfluxDB credentials redacted, and how
far each meter has synced and the size of the raw readings' file (_kit/diagnostics.py). Never
the readings themselves."""

from __future__ import annotations

from typing import Any

from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.core import HomeAssistant

from custom_components.mojelektro_stats._kit.diagnostics import entry_diagnostics
from custom_components.mojelektro_stats.const import (
    CONF_IDENTIFIKATOR,
    CONF_NAZIV,
    CONF_TOKEN,
)
from custom_components.mojelektro_stats.coordinator import MojElektroDataUpdateCoordinator

# On top of the kit's REDACT (token, password, username, url, ...): the Moj Elektro API token, a
# meter's identifier (it names the household) and its name (often the address).
TO_REDACT = {CONF_TOKEN, CONF_IDENTIFIKATOR, CONF_NAZIV}


async def _data(entry: ConfigEntry) -> dict[str, Any] | None:
    if entry.state is not ConfigEntryState.LOADED:
        return None
    coordinator: MojElektroDataUpdateCoordinator = entry.runtime_data
    return {
        "usage_points": len(coordinator.usage_points),
        "synced_until": sorted(day.isoformat() for day in coordinator.last_synced_end.values()),
        "last_update_success": coordinator.last_update_success,
        "raw_readings": await coordinator.raw.async_info(),
    }


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: ConfigEntry
) -> dict[str, Any]:
    return entry_diagnostics(hass, entry, to_redact=TO_REDACT, data=await _data(entry))
