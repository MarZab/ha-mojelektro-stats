"""The kit's options flow (_kit/options.py) and the check that flows have their texts
(tests/kit/plugin.py), on a menu flow of the test's own given to this component's entry."""

from __future__ import annotations

from collections.abc import Iterator, Mapping
import importlib
from typing import Any, ClassVar
from unittest.mock import MagicMock, patch

from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType, section
from homeassistant.helpers.selector import (
    SelectSelector,
    SelectSelectorConfig,
    TextSelector,
)
import probatio
import pytest
from pytest_homeassistant.common import MockConfigEntry

from .plugin import _needed, component_domain

kit = importlib.import_module(f"custom_components.{component_domain()}._kit.options")

FIRST = probatio.Schema({probatio.Required("colour", default="red"): TextSelector()})
SECOND = probatio.Schema(
    {
        probatio.Optional("note"): TextSelector(),
        probatio.Required("more"): section(
            probatio.Schema({probatio.Required("size", default="1"): str})
        ),
    }
)


class MenuFlow(kit.OptionsFlowMenu):  # type: ignore[misc,name-defined]
    STEPS: ClassVar[Mapping[str, Any]] = {"first": FIRST, "second": SECOND}

    async def async_validate(self, step_id: str, user_input: dict[str, Any]) -> dict[str, str]:
        return {"colour": "no_green"} if user_input.get("colour") == "green" else {}


class OwnStepFlow(kit.OptionsFlowMenu):  # type: ignore[misc,name-defined]
    STEPS: ClassVar[Mapping[str, Any]] = {"first": FIRST, "pick": None}

    async def async_step_pick(self, user_input: dict[str, Any] | None = None) -> Any:
        self.options["picked"] = "b"
        return await self.async_step_init()


class OneStepFlow(kit.OptionsFlowMenu):  # type: ignore[misc,name-defined]
    STEPS: ClassVar[Mapping[str, Any]] = {"first": FIRST}


class OwnSchemaFlow(kit.OptionsFlowMenu):  # type: ignore[misc,name-defined]
    """Its form comes from schema() (the integration's state), not from STEPS."""

    STEPS: ClassVar[Mapping[str, Any]] = {"first": None}

    def schema(self, step_id: str) -> Any:
        return probatio.Schema(
            {
                probatio.Required("colour", default="red"): SelectSelector(
                    SelectSelectorConfig(options=["red", "teal"])
                )
            }
        )


@pytest.fixture
def flow_translations(flow_translations: dict[str, Any]) -> dict[str, Any]:
    step = {"data": {"colour": "Colour"}}
    return {
        **flow_translations,
        "options": {
            "step": {
                "init": {
                    "menu_options": {
                        "first": "First",
                        "second": "Second",
                        "pick": "Pick",
                        "save": "Save",
                    }
                },
                "first": step,
                "pick": {},
                "second": {
                    "data": {"note": "Note"},
                    "sections": {"more": {"name": "More", "data": {"size": "Size"}}},
                },
            },
            "error": {"no_green": "Not green"},
        },
    }


def _use(flow: type) -> Iterator[MagicMock]:
    """The test's flow as the component's options flow, on an entry that is added but not set
    up (the component's own setup, such as an update listener, plays no part)."""
    importlib.import_module(f"custom_components.{component_domain()}.config_flow")
    handler = config_entries.HANDLERS[component_domain()]
    with (
        patch.object(handler, "async_get_options_flow", lambda entry: flow(), create=True),
        patch.object(handler, "async_supports_options_flow", lambda entry: True, create=True),
    ):
        yield MagicMock()


@pytest.fixture
def entry_options() -> dict[str, Any]:
    """These tests start without options, whatever tests/conftest.py gives the entry."""
    return {}


@pytest.fixture
def menu(config_entry: MockConfigEntry) -> Iterator[MagicMock]:
    yield from _use(MenuFlow)


@pytest.fixture
def own_step(config_entry: MockConfigEntry) -> Iterator[MagicMock]:
    yield from _use(OwnStepFlow)


@pytest.fixture
def own_schema(config_entry: MockConfigEntry) -> Iterator[MagicMock]:
    yield from _use(OwnSchemaFlow)


@pytest.fixture
def one_step(config_entry: MockConfigEntry) -> Iterator[MagicMock]:
    yield from _use(OneStepFlow)


async def test_a_menu_keeps_each_step_and_saves_them_together(
    hass: HomeAssistant, config_entry: MockConfigEntry, menu: MagicMock
) -> None:
    flows = hass.config_entries.options
    result = await flows.async_init(config_entry.entry_id)
    assert result["type"] is FlowResultType.MENU
    assert result["menu_options"] == ["first", "second", "save"]

    result = await flows.async_configure(result["flow_id"], {"next_step_id": "first"})
    assert result["step_id"] == "first"
    result = await flows.async_configure(result["flow_id"], {"colour": "blue"})
    assert result["type"] is FlowResultType.MENU
    assert config_entry.options == {}  # nothing stored before Save

    result = await flows.async_configure(result["flow_id"], {"next_step_id": "second"})
    result = await flows.async_configure(result["flow_id"], {"note": "x", "more": {"size": "2"}})
    with patch.object(hass.config_entries, "async_schedule_reload") as reload:
        result = await flows.async_configure(result["flow_id"], {"next_step_id": "save"})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert config_entry.options == {"colour": "blue", "note": "x", "more": {"size": "2"}}
    reload.assert_called_once_with(config_entry.entry_id)


async def test_a_step_shows_the_saved_values_and_drops_a_cleared_field(
    hass: HomeAssistant, config_entry: MockConfigEntry, menu: MagicMock
) -> None:
    hass.config_entries.async_update_entry(
        config_entry, options={"colour": "blue", "note": "x", "more": {"size": "2"}}
    )
    flows = hass.config_entries.options
    result = await flows.async_init(config_entry.entry_id)
    result = await flows.async_configure(result["flow_id"], {"next_step_id": "second"})
    shown = {str(key): key.description for key in result["data_schema"].schema}
    assert shown["note"] == {"suggested_value": "x"}

    result = await flows.async_configure(result["flow_id"], {"more": {"size": "3"}})  # no note
    with patch.object(hass.config_entries, "async_schedule_reload"):
        await flows.async_configure(result["flow_id"], {"next_step_id": "save"})
    assert config_entry.options == {"colour": "blue", "more": {"size": "3"}}


async def test_refused_values_show_the_error_and_are_not_kept(
    hass: HomeAssistant, config_entry: MockConfigEntry, menu: MagicMock
) -> None:
    flows = hass.config_entries.options
    result = await flows.async_init(config_entry.entry_id)
    result = await flows.async_configure(result["flow_id"], {"next_step_id": "first"})
    result = await flows.async_configure(result["flow_id"], {"colour": "green"})
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"colour": "no_green"}
    flows.async_abort(result["flow_id"])
    assert config_entry.options == {}


async def test_one_step_shows_its_form_and_saves(
    hass: HomeAssistant, config_entry: MockConfigEntry, one_step: MagicMock
) -> None:
    flows = hass.config_entries.options
    result = await flows.async_init(config_entry.entry_id)
    assert (result["type"], result["step_id"]) == (FlowResultType.FORM, "first")
    with patch.object(hass.config_entries, "async_schedule_reload"):
        result = await flows.async_configure(result["flow_id"], {"colour": "blue"})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert config_entry.options == {"colour": "blue"}


async def test_an_overridden_schema_is_the_form_shown_and_saved(
    hass: HomeAssistant, config_entry: MockConfigEntry, own_schema: MagicMock
) -> None:
    flows = hass.config_entries.options
    result = await flows.async_init(config_entry.entry_id)
    assert (result["type"], result["step_id"]) == (FlowResultType.FORM, "first")
    [field] = result["data_schema"].schema
    assert result["data_schema"].schema[field].config["options"] == ["red", "teal"]
    with patch.object(hass.config_entries, "async_schedule_reload"):
        result = await flows.async_configure(result["flow_id"], {"colour": "teal"})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert config_entry.options == {"colour": "teal"}


async def test_a_step_of_its_own_is_in_the_menu_and_goes_back_to_it(
    hass: HomeAssistant, config_entry: MockConfigEntry, own_step: MagicMock
) -> None:
    flows = hass.config_entries.options
    result = await flows.async_init(config_entry.entry_id)
    assert result["menu_options"] == ["first", "pick", "save"]
    result = await flows.async_configure(result["flow_id"], {"next_step_id": "pick"})
    assert result["type"] is FlowResultType.MENU
    with patch.object(hass.config_entries, "async_schedule_reload"):
        await flows.async_configure(result["flow_id"], {"next_step_id": "save"})
    assert config_entry.options == {"picked": "b"}


def test_the_menu_own_steps_are_not_options() -> None:
    with pytest.raises(TypeError, match="menu's own steps"):
        type("Bad", (kit.OptionsFlowMenu,), {"STEPS": {"save": FIRST}})


def test_the_texts_a_flow_needs() -> None:
    schema = probatio.Schema(
        {
            probatio.Required("kind"): SelectSelector(
                SelectSelectorConfig(options=["a", "b"], translation_key="kind")
            ),
            probatio.Required("more"): section(probatio.Schema({probatio.Optional("size"): str})),
        }
    )
    form = {"step_id": "pick", "data_schema": schema, "errors": {"base": "oops"}}
    assert list(_needed("options", "async_show_form", form)) == [
        "options.step.pick.data.kind",
        "selector.kind.options.a",
        "selector.kind.options.b",
        "options.step.pick.sections.more.name",
        "options.step.pick.sections.more.data.size",
        "options.error.oops",
    ]
    menu = {"step_id": "init", "menu_options": ["a", "save"]}
    assert list(_needed("config", "async_show_menu", menu)) == [
        "config.step.init.menu_options.a",
        "config.step.init.menu_options.save",
    ]
    assert list(_needed("options", "async_abort", {"reason": "gone"})) == ["options.abort.gone"]
