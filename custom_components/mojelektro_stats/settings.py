"""Where an entry keeps what (entry version 3).

- `entry.data`: the account and the meter: the API token, the server and `usage_points`
  (`[{identifikator, naziv}]`, one meter per entry). Set when the integration is added; the token
  and server change with reauth and Reconfigure.
- `entry.options`: how the meter is synced, changed with Configure: `routing`
  (`{reading type: [sink, ...]}`), the daily sync (`sync_enabled`, `sync_time`) and `influxdb`.
  Empty keys fall back to the defaults.

Version 2 kept everything in `entry.data`, the routing inside each usage point.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from homeassistant.config_entries import ConfigEntry

from custom_components.mojelektro_stats.const import (
    CONF_INFLUXDB,
    CONF_ROUTING,
    CONF_SYNC_ENABLED,
    CONF_SYNC_TIME,
    CONF_USAGE_POINTS,
)

# Top-level keys of version 2's data that are options now (the routing came from the points).
_OPTIONS = (CONF_SYNC_ENABLED, CONF_SYNC_TIME, CONF_INFLUXDB)


class CannotSplit(ValueError):
    """The usage points route their readings differently: one routing cannot hold them."""


def split(data: Mapping[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    """Version 2's data (or the config flow's) as version 3's (data, options)."""
    points: list[Mapping[str, Any]] = list(data.get(CONF_USAGE_POINTS) or [])
    routings = [dict(point.get(CONF_ROUTING) or {}) for point in points]
    if any(routing != routings[0] for routing in routings[1:]):
        raise CannotSplit("the usage points route their readings differently")
    options = {key: data[key] for key in _OPTIONS if key in data}
    if routings:
        options[CONF_ROUTING] = routings[0]
    kept = {key: value for key, value in data.items() if key not in _OPTIONS}
    kept[CONF_USAGE_POINTS] = [
        {key: value for key, value in point.items() if key != CONF_ROUTING} for point in points
    ]
    return kept, options


def usage_points(entry: ConfigEntry) -> list[Mapping[str, Any]]:
    """The entry's usage points with their routing, as the coordinator takes them."""
    routing = dict(entry.options.get(CONF_ROUTING) or {})
    return [{**point, CONF_ROUTING: routing} for point in entry.data.get(CONF_USAGE_POINTS) or []]
