"""_kit/connection.py on a flow of the test's own, put in place of the component's: adding checks
the connection, reauth asks only for the secret fields and keeps the account, reconfigure changes
the connection and keeps a secret left empty."""

from __future__ import annotations

from collections.abc import Iterator
import importlib
import json
from typing import Any, ClassVar
from unittest.mock import patch

from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers.selector import TextSelector, TextSelectorConfig, TextSelectorType
import probatio
import pytest
from pytest_homeassistant.common import MockConfigEntry

from .plugin import ROOT, component_domain

kit = importlib.import_module(f"custom_components.{component_domain()}._kit.connection")

TOKENS = {"good": "account-1", "other": "account-2"}


class Flow(kit.ConnectionFlow):  # type: ignore[misc,name-defined]
    """Host and token; the token names the account."""

    CONNECTION: ClassVar[Any] = probatio.Schema(
        {
            probatio.Required("host"): str,
            probatio.Required("token"): TextSelector(
                TextSelectorConfig(type=TextSelectorType.PASSWORD)
            ),
        }
    )
    seen: ClassVar[list[dict[str, Any]]] = []

    async def async_connect(self, data: dict[str, Any]) -> Any:
        self.seen.append(data)
        if data["host"] == "down":
            raise kit.CannotConnect("down")
        if data["host"] == "broken":
            raise RuntimeError("bug")
        if data["token"] == "elsewhere":  # works, but cannot see this entry's things
            raise kit.WrongAccount("no")
        if data["token"] not in TOKENS:
            raise kit.InvalidAuth("no")
        return kit.Connected(unique_id=TOKENS[data["token"]], title=f"Account {data['token']}")


@pytest.fixture(autouse=True)
def flow() -> Iterator[None]:
    """The test's flow in place of the component's (imported first: importing it later would put
    it back)."""
    importlib.import_module(f"custom_components.{component_domain()}.config_flow")
    Flow.seen.clear()
    with (
        patch.dict(config_entries.HANDLERS, {component_domain(): Flow}),
        patch.object(config_entries.ConfigEntries, "async_schedule_reload"),
    ):
        yield


@pytest.fixture
def flow_translations(flow_translations: dict[str, Any]) -> dict[str, Any]:
    fields = {"host": "Host", "token": "Token"}
    return {
        **flow_translations,
        "config": {
            "step": {
                "user": {"data": fields},
                "reauth_confirm": {"data": {"token": "Token"}},
                "reconfigure": {"data": fields},
            },
            "error": {
                "invalid_auth": "a",
                "cannot_connect": "b",
                "unknown": "c",
                "wrong_account": "h",
            },
            "abort": {
                "already_configured": "d",
                "reauth_successful": "e",
                "reconfigure_successful": "f",
                "wrong_account": "g",
            },
        },
    }


def _entry(hass: HomeAssistant, unique_id: str | None = "account-1") -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=component_domain(),
        title="Account",
        unique_id=unique_id,
        data={"host": "h", "token": "good"},
    )
    entry.add_to_hass(hass)
    return entry


async def _user(hass: HomeAssistant, data: dict[str, Any]) -> Any:
    flows = hass.config_entries.flow
    result = await flows.async_init(
        component_domain(), context={"source": config_entries.SOURCE_USER}
    )
    return await flows.async_configure(result["flow_id"], data)


@pytest.mark.parametrize(
    ("data", "error"),
    [
        ({"host": "h", "token": "bad"}, "invalid_auth"),
        ({"host": "down", "token": "good"}, "cannot_connect"),
        ({"host": "broken", "token": "good"}, "unknown"),
        ({"host": "h", "token": "elsewhere"}, "wrong_account"),
    ],
)
async def test_adding_shows_what_failed(
    hass: HomeAssistant, data: dict[str, Any], error: str
) -> None:
    result = await _user(hass, data)
    assert (result["type"], result["errors"]) == (FlowResultType.FORM, {"base": error})
    shown = {str(key): key.description for key in result["data_schema"].schema}
    assert shown["host"] == {"suggested_value": data["host"]}
    assert shown["token"] is None  # a secret is never sent back to the browser


async def test_adding_an_account_once(hass: HomeAssistant) -> None:
    manifest = ROOT / "custom_components" / component_domain() / "manifest.json"
    if json.loads(manifest.read_text(encoding="utf-8")).get("single_config_entry"):
        pytest.skip("the component takes one entry: Home Assistant offers no second flow")
    result = await _user(hass, {"host": "h", "token": "good"})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert (result["title"], result["result"].unique_id) == ("Account good", "account-1")
    again = await _user(hass, {"host": "h2", "token": "good"})
    assert (again["type"], again["reason"]) == (FlowResultType.ABORT, "already_configured")


@pytest.mark.parametrize(
    ("token", "reason", "saved"),
    [("good", "reauth_successful", "good"), ("other", "wrong_account", "good")],
)
async def test_reauth_asks_for_the_secret_and_keeps_the_account(
    hass: HomeAssistant, token: str, reason: str, saved: str
) -> None:
    entry = _entry(hass)
    hass.config_entries.async_update_entry(entry, data={"host": "h", "token": "expired"})
    result = await entry.start_reauth_flow(hass)
    assert [str(k) for k in result["data_schema"].schema] == ["token"]
    assert result["description_placeholders"]["title"] == "Account"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"token": token})
    assert (result["type"], result["reason"]) == (FlowResultType.ABORT, reason)
    assert Flow.seen[-1] == {"host": "h", "token": token}  # checked with the saved host
    assert entry.data["token"] == (saved if reason == "reauth_successful" else "expired")


async def test_reconfigure_keeps_a_secret_left_empty(hass: HomeAssistant) -> None:
    entry = _entry(hass)
    result = await entry.start_reconfigure_flow(hass)
    shown = {str(key): key.description for key in result["data_schema"].schema}
    assert shown == {"host": {"suggested_value": "h"}, "token": None}
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"host": "h2"})
    assert result["reason"] == "reconfigure_successful"
    assert entry.data == {"host": "h2", "token": "good"}


async def test_an_entry_without_an_account_id_is_not_checked_for_one(hass: HomeAssistant) -> None:
    entry = _entry(hass, unique_id=None)
    result = await entry.start_reauth_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"token": "elsewhere"}
    )  # a token that cannot see the entry is still refused
    assert (result["type"], result["errors"]) == (FlowResultType.FORM, {"base": "wrong_account"})
    assert entry.data["token"] == "good"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"token": "other"})
    assert result["reason"] == "reauth_successful"
    assert entry.data["token"] == "other"


class MoreSteps(Flow):
    """Asks which device after the connection."""

    async def async_connected(self, data: dict[str, Any], connected: Any) -> Any:
        self.data = data
        return self.async_show_form(
            step_id="device", data_schema=probatio.Schema({probatio.Required("device"): str})
        )

    async def async_step_device(self, user_input: dict[str, Any]) -> Any:
        return self.async_create_entry(title="Device", data={**self.data, **user_input})


async def test_the_integration_can_ask_for_more_after_the_connection(
    hass: HomeAssistant, flow_translations: dict[str, Any]
) -> None:
    flow_translations["config"]["step"]["device"] = {"data": {"device": "Device"}}
    with patch.dict(config_entries.HANDLERS, {component_domain(): MoreSteps}):
        result = await _user(hass, {"host": "h", "token": "good"})
        assert result["step_id"] == "device"
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {"device": "d"})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert (result["data"], result["result"].unique_id) == (
        {"host": "h", "token": "good", "device": "d"},
        "account-1",
    )
