"""Diagnostics (the integration's page > Download diagnostics) with secrets redacted, on Home
Assistant's own helpers (async_redact_data, device_entry_as_dict, entity_entry_as_dict).

    async def async_get_config_entry_diagnostics(hass, entry):
        return entry_diagnostics(hass, entry, to_redact=TO_REDACT, data={...})

Keys in REDACT and `to_redact` are replaced by "**REDACTED**" anywhere in the result. The values
the entry keeps under secret keys (SECRETS and `to_redact`) are also replaced wherever they turn
up: in a title, a unique id, a URL or the integration's own data.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

from homeassistant.components.diagnostics import REDACTED, async_redact_data
from homeassistant.components.diagnostics.util import device_entry_as_dict, entity_entry_as_dict
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.helpers.selector import TextSelector, TextSelectorType

SECRETS = frozenset(
    {
        "access_token",
        "api_key",
        "api_token",
        "client_secret",
        "password",
        "pin",
        "refresh_token",
        "secret",
        "token",
        "webhook_id",
    }
)
"""Keys whose values are secrets: redacted by key, and their values wherever they appear."""

REDACT = SECRETS | {
    "email",
    "host",
    "latitude",
    "longitude",
    "mac",
    "serial_number",
    "ssid",
    "title",
    "unique_id",
    "url",
    "username",
}
"""Keys redacted wherever they appear (Home Assistant's integrations redact these most)."""

_SHORTEST_VALUE = 4
"""Shorter secret values are only redacted by key: replacing "1" everywhere hides too much."""


def secret_fields(schema: Any) -> set[str]:
    """The fields of a flow form that hold secrets: password text selectors and keys in
    SECRETS, sections included. Takes a probatio or voluptuous schema, or its dict."""
    found: set[str] = set()
    fields = getattr(schema, "schema", schema)
    if not isinstance(fields, Mapping):
        return found
    for key, value in fields.items():
        name = str(getattr(key, "schema", key))
        if inner := getattr(value, "schema", None):  # a section
            found |= secret_fields(inner)
        elif name in SECRETS or (
            isinstance(value, TextSelector)
            and value.config.get("type") == TextSelectorType.PASSWORD
        ):
            found.add(name)
    return found


def _secret_values(entry: ConfigEntry, secret_keys: set[str]) -> set[str]:
    values: set[str] = set()

    def collect(data: Any) -> None:
        if isinstance(data, Mapping):
            for key, value in data.items():
                if key not in secret_keys:
                    collect(value)
                elif (
                    isinstance(value, str | int)
                    and not isinstance(value, bool)
                    and len(text := str(value)) >= _SHORTEST_VALUE
                ):
                    values.add(text)
        elif isinstance(data, list | tuple):
            for item in data:
                collect(item)

    collect(entry.data)
    collect(entry.options)
    for subentry in entry.subentries.values():
        collect(subentry.data)
    return values


def _replace_values(data: Any, values: set[str]) -> Any:
    if not values:
        return data
    if isinstance(data, str):
        for value in sorted(values, key=len, reverse=True):
            data = data.replace(value, REDACTED)
        return data
    if isinstance(data, Mapping):
        return {
            (_replace_values(key, values) if isinstance(key, str) else key): _replace_values(
                value, values
            )
            for key, value in data.items()
        }
    if isinstance(data, list | tuple | set | frozenset):
        return [_replace_values(item, values) for item in data]
    return data


def redact(entry: ConfigEntry, data: Any, to_redact: Iterable[str] = ()) -> Any:
    """`data` with REDACT and `to_redact` keys redacted and the entry's secret values replaced."""
    extra = set(to_redact)
    redacted = async_redact_data(data, REDACT | extra)
    return _replace_values(redacted, _secret_values(entry, set(SECRETS) | extra))


def _entities(hass: HomeAssistant, entries: list[er.RegistryEntry]) -> list[dict[str, Any]]:
    result = []
    for entity in entries:
        state = hass.states.get(entity.entity_id)
        state_dict = None
        if state is not None:
            state_dict = dict(state.as_dict())
            state_dict.pop("context", None)
        result.append({"entity": entity_entry_as_dict(entity), "state": state_dict})
    return result


def _device(hass: HomeAssistant, device: dr.DeviceEntry) -> dict[str, Any]:
    entities = er.async_entries_for_device(
        er.async_get(hass), device.id, include_disabled_entities=True
    )
    return {"device": device_entry_as_dict(device), "entities": _entities(hass, entities)}


def entry_diagnostics(
    hass: HomeAssistant,
    entry: ConfigEntry,
    *,
    to_redact: Iterable[str] = (),
    data: Any = None,
) -> dict[str, Any]:
    """The entry, `data` (what the integration knows about its own state: counts, versions,
    the last update; never the user's data), its devices and their entities, and its entities
    without a device; redacted."""
    entities = er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
    devices = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
    result: dict[str, Any] = {"entry": entry.as_dict()}
    if data is not None:
        result["data"] = data
    result["devices"] = [_device(hass, device) for device in devices]
    result["entities"] = _entities(hass, [e for e in entities if e.device_id is None])
    return redact(entry, result, to_redact)  # type: ignore[no-any-return]


def device_diagnostics(
    hass: HomeAssistant,
    entry: ConfigEntry,
    device: dr.DeviceEntry,
    *,
    to_redact: Iterable[str] = (),
    data: Any = None,
) -> dict[str, Any]:
    """One device (the device's page > Download diagnostics): it, its entities and `data`;
    redacted."""
    result = _device(hass, device)
    if data is not None:
        result["data"] = data
    return redact(entry, result, to_redact)  # type: ignore[no-any-return]
