"""The kit's diagnostics (_kit/diagnostics.py), and the component's: no secret from its forms
reaches a download.

Do not edit: `mise run kit:update` replaces this folder.
"""

from __future__ import annotations

import importlib
import json
from types import MappingProxyType
from typing import Any

from homeassistant.components.diagnostics import REDACTED
from homeassistant.config_entries import SOURCE_USER, ConfigSubentryData
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType, UnknownHandler, section
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.helpers.json import ExtendedJSONEncoder
from homeassistant.helpers.selector import (
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)
import probatio
import pytest
from pytest_homeassistant.common import MockConfigEntry
from pytest_homeassistant.components.diagnostics import (
    get_diagnostics_for_config_entry,
    get_diagnostics_for_device,
)
from pytest_homeassistant.typing import ClientSessionGenerator
import voluptuous as vol

from .plugin import component_domain

kit = importlib.import_module(f"custom_components.{component_domain()}._kit.diagnostics")


def test_secret_fields_are_password_selectors_and_secret_keys() -> None:
    password = TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))
    schema = vol.Schema(
        {
            vol.Required("account"): str,
            vol.Required("passphrase"): password,
            vol.Optional("api_key"): str,
            vol.Required("advanced"): section(vol.Schema({vol.Optional("secret_word"): password})),
        }
    )
    assert kit.secret_fields(schema) == {"passphrase", "api_key", "secret_word"}
    assert kit.secret_fields(None) == set()
    # Home Assistant's own schemas are probatio's, not voluptuous'
    assert kit.secret_fields(
        probatio.Schema({probatio.Required("token"): str, probatio.Optional("name"): str})
    ) == {"token"}


def test_redact_hides_keys_and_the_secret_values_wherever_they_appear() -> None:
    entry = MockConfigEntry(
        domain="x",
        data={"password": "hunter22", "pin": "12", "user_key": "abcd-efgh"},
        options={"nested": [{"token": "tok-123456"}]},
    )
    data = {
        "url": "https://example.com/feed?key=hunter22",
        "note": "logged in with tok-123456 and abcd-efgh",
        "pins": ["12"],
        "hosts": [{"host": "10.0.0.2"}],
        "empty": "",
    }
    result = kit.redact(entry, data, to_redact={"user_key"})
    assert result == {
        "url": REDACTED,
        "note": f"logged in with {REDACTED} and {REDACTED}",
        "pins": ["12"],  # too short to replace by value: only redacted by key
        "hosts": [{"host": REDACTED}],
        "empty": "",
    }
    assert data["note"] == "logged in with tok-123456 and abcd-efgh"  # not changed


async def test_entry_diagnostics_has_the_devices_and_entities(hass: HomeAssistant) -> None:
    entry = MockConfigEntry(domain="x", title="me@example.com", data={"password": "hunter22"})
    entry.add_to_hass(hass)
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={("x", "serial-hunter22")},
        name="Shelf",
        serial_number="SN1",
    )
    on_device = er.async_get(hass).async_get_or_create(
        "sensor", "x", "jars", config_entry=entry, device_id=device.id
    )
    alone = er.async_get(hass).async_get_or_create("sensor", "x", "total", config_entry=entry)
    hass.states.async_set(on_device.entity_id, "3", {"friendly_name": "Shelf jars"})

    result = kit.entry_diagnostics(hass, entry, data={"jars": 3})

    assert result["entry"]["title"] == REDACTED
    assert result["entry"]["data"] == {"password": REDACTED}
    assert result["data"] == {"jars": 3}
    [shelf] = result["devices"]
    assert shelf["device"]["serial_number"] == REDACTED
    assert shelf["device"]["identifiers"] == [["x", f"serial-{REDACTED}"]]
    [jars] = shelf["entities"]
    assert jars["entity"]["entity_id"] == on_device.entity_id
    assert jars["state"]["state"] == "3"
    assert "context" not in jars["state"]
    assert [e["entity"]["entity_id"] for e in result["entities"]] == [alone.entity_id]
    assert result["entities"][0]["state"] is None
    json.dumps(result, cls=ExtendedJSONEncoder)  # what Home Assistant's download uses

    one = kit.device_diagnostics(hass, entry, device)
    assert one["device"]["id"] == device.id
    assert [e["entity"]["entity_id"] for e in one["entities"]] == [on_device.entity_id]


def test_a_secret_in_a_subentry_is_redacted_by_value() -> None:
    """A subentry's secret (its data, under a SECRETS key) is replaced wherever it turns up."""
    entry = MockConfigEntry(
        domain="x",
        subentries_data=[
            ConfigSubentryData(
                data={"api_key": "sub-key-9876"},
                subentry_type="feed",
                title="Feed",
                unique_id=None,
            )
        ],
    )
    result = kit.redact(entry, {"note": "fetched with sub-key-9876"})
    assert result == {"note": f"fetched with {REDACTED}"}


async def test_device_diagnostics_redacts_the_keys_it_is_given(hass: HomeAssistant) -> None:
    """to_redact applies to a device's download too: its keys and their values in the entry."""
    entry = MockConfigEntry(domain="x", data={"station": "kitchen-42"})
    entry.add_to_hass(hass)
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={("x", "kitchen-42")}, name="Shelf"
    )
    data = {"station": "kitchen-42", "jars": 3}
    plain = kit.device_diagnostics(hass, entry, device, data=data)
    assert plain["data"] == data
    one = kit.device_diagnostics(hass, entry, device, to_redact={"station"}, data=data)
    assert one["data"] == {"station": REDACTED, "jars": 3}
    assert one["device"]["identifiers"] == [["x", REDACTED]]


async def _form_fields(start: Any, manager: Any) -> set[str]:
    """The secret fields of the form a flow shows first, or of each step of the menu it shows
    first (none when it aborts, or when the component has no such flow: UnknownHandler). Any
    other error is a flow that fails, and fails the test."""
    try:
        result = await start()
    except UnknownHandler:  # no such flow (an integration without options)
        return set()
    if result.get("type") == FlowResultType.MENU:
        found: set[str] = set()
        for option in result["menu_options"]:
            if option != "save":
                step = await manager.async_configure(
                    (await start())["flow_id"], {"next_step_id": option}
                )
                if step.get("type") == FlowResultType.FORM:
                    found |= kit.secret_fields(step.get("data_schema"))
        return found
    if result.get("type") != FlowResultType.FORM:
        return set()
    return kit.secret_fields(result.get("data_schema"))


async def test_diagnostics_hide_the_secrets_of_the_component_forms(
    hass: HomeAssistant,
    hass_client: ClientSessionGenerator,
    setup_entry: MockConfigEntry,
    domain: str,
) -> None:
    """Each secret field (a password selector, or a key like password or token) of the config
    flow's and options flow's first form (or each step of its first menu) gets a value in the
    entry; neither the entry's nor a device's diagnostics may show it. Add the key to TO_REDACT
    in diagnostics.py."""
    try:
        diagnostics = importlib.import_module(f"custom_components.{domain}.diagnostics")
    except ModuleNotFoundError:
        pytest.skip("the component has no diagnostics")
    flows = hass.config_entries
    fields = await _form_fields(
        lambda: flows.flow.async_init(domain, context={"source": SOURCE_USER}), flows.flow
    )
    fields |= await _form_fields(
        lambda: flows.options.async_init(setup_entry.entry_id), flows.options
    )
    for manager in (flows.flow, flows.options):
        for progress in manager.async_progress():
            manager.async_abort(progress["flow_id"])
    fields |= kit.SECRETS & {*setup_entry.data, *setup_entry.options}

    secrets = {field: f"kit-secret-{field}-7f3a" for field in fields}
    for name in ("data", "options"):
        values = {**getattr(setup_entry, name), **secrets}
        object.__setattr__(setup_entry, name, MappingProxyType(values))
    setup_entry.clear_storage_cache()

    downloads = [await get_diagnostics_for_config_entry(hass, hass_client, setup_entry)]
    if hasattr(diagnostics, "async_get_device_diagnostics"):
        for device in dr.async_entries_for_config_entry(dr.async_get(hass), setup_entry.entry_id):
            downloads.append(
                await get_diagnostics_for_device(hass, hass_client, setup_entry, device)
            )
    text = json.dumps(downloads)
    shown = sorted(field for field, value in secrets.items() if value in text)
    assert not shown, (
        f"diagnostics show {shown}: build them with _kit.diagnostics and add the keys to "
        "TO_REDACT in diagnostics.py"
    )
