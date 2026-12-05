"""Diagnostics (the integration's page > Download diagnostics), for bug reports: the entry with
the API token, the meters' identifiers and names and the InfluxDB credentials redacted, and how
far each meter has synced (_kit/diagnostics.py). Never the readings themselves."""

from __future__ import annotations

from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from custom_components.mojelektro_stats._kit.diagnostics import entry_diagnostics
from custom_components.mojelektro_stats.const import (
    CONF_IDENTIFIKATOR,
    CONF_NAZIV,
    CONF_TOKEN,
    DOMAIN,
)
from custom_components.mojelektro_stats.coordinator import MojElektroDataUpdateCoordinator

# On top of the kit's REDACT (token, password, username, url, ...): the Moj Elektro API token, a
# meter's identifier (it names the household) and its name (often the address).
TO_REDACT = {CONF_TOKEN, CONF_IDENTIFIKATOR, CONF_NAZIV}


def _data(hass: HomeAssistant, entry: ConfigEntry) -> dict[str, Any] | None:
    coordinator: MojElektroDataUpdateCoordinator | None = hass.data.get(DOMAIN, {}).get(
        entry.entry_id
    )
    if coordinator is None:
        return None
    return {
        "usage_points": len(coordinator.usage_points),
        "synced_until": sorted(day.isoformat() for day in coordinator.last_synced_end.values()),
        "last_update_success": coordinator.last_update_success,
    }


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: ConfigEntry
) -> dict[str, Any]:
    return entry_diagnostics(hass, entry, to_redact=TO_REDACT, data=_data(hass, entry))
