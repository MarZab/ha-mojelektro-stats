"""Fixtures from ha-integration-kit, loaded by tests/conftest.py.

Do not edit: `mise run kit:update` replaces this folder. Add fixtures in tests/conftest.py.

- custom integrations are enabled in every test with `hass` (pytest-homeassistant does that);
- `domain`: the integration's domain (DOMAIN from mise, or the only one in custom_components);
- `config_entry`: a MockConfigEntry of the domain, added to hass but not set up, with
  `entry_data`, `entry_options` and `entry_subentries` (override them);
- `setup_entry`: that entry, set up (fails the test when setup fails);
- `hass_config_dir`: a temporary configuration folder per test (override it for another).

Every config, options and subentry flow step the component's tests show is checked against
translations/en.json, as Home Assistant checks its own integrations: each field and section,
menu option, error, abort reason and translated selector option needs its text, or the test
fails when it ends.

Subentries: override `entry_subentries` with ConfigSubentryData, e.g.

    @pytest.fixture
    def entry_subentries() -> list[ConfigSubentryData]:
        return [subentry("inbox", "Family", {"address": "family@example.com"})]

each gets a subentry_id (config_entry.subentries); `subentry(...)` builds one.
"""

from __future__ import annotations

from collections.abc import Callable, Generator, Iterator, Mapping
import importlib
import importlib.util
import json
import os
from pathlib import Path
from typing import Any

from homeassistant.config_entries import (
    HANDLERS,
    ConfigEntryState,
    ConfigFlow,
    ConfigSubentryData,
    ConfigSubentryFlow,
    OptionsFlow,
)
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowHandler, section
from homeassistant.helpers.selector import SelectSelector
import pytest
from pytest_homeassistant.common import MockConfigEntry

ROOT = Path(__file__).resolve().parents[2]


def component_domain() -> str:
    if domain := os.environ.get("DOMAIN"):
        return domain
    found = sorted(ROOT.glob("custom_components/*/manifest.json"))
    if len(found) != 1:
        raise RuntimeError("set DOMAIN (run the tests through mise)")
    return str(json.loads(found[0].read_text())["domain"])


# Import the integration now, from this repository: otherwise Home Assistant's test fixtures can
# import `custom_components` first from another folder, and the integration is not found (seen
# when only tests/kit runs).
importlib.import_module(f"custom_components.{component_domain()}")


@pytest.fixture
def hass_config_dir(hass_tmp_config_dir: str) -> str:
    """Home Assistant's configuration folder: a temporary one per test, so what the integration
    writes there (the panel's copies in .cache/, its database) stays out of the repository."""
    return hass_tmp_config_dir


@pytest.fixture
def domain() -> str:
    return component_domain()


@pytest.fixture
def entry_data() -> dict[str, Any]:
    """The config entry's data; override in tests/conftest.py or a test module."""
    return {}


@pytest.fixture
def entry_options() -> dict[str, Any]:
    """The config entry's options; override in tests/conftest.py or a test module."""
    return {}


def subentry(
    subentry_type: str, title: str, data: dict[str, Any] | None = None, unique_id: str | None = None
) -> ConfigSubentryData:
    """A subentry for `entry_subentries`."""
    return ConfigSubentryData(
        subentry_type=subentry_type, title=title, data=data or {}, unique_id=unique_id
    )


@pytest.fixture
def entry_subentries() -> list[ConfigSubentryData]:
    """The config entry's subentries; override in tests/conftest.py or a test module."""
    return []


def entry_version(domain: str) -> tuple[int, int]:
    """The version the config flow gives a new entry. Home Assistant refuses the options of an older
    entry until it is set up."""
    name = f"custom_components.{domain}.config_flow"
    if importlib.util.find_spec(name) is None:
        return 1, 1
    importlib.import_module(name)  # registers the flow
    flow = HANDLERS.get(domain)
    return (flow.VERSION, flow.MINOR_VERSION) if flow else (1, 1)


@pytest.fixture
def config_entry(
    hass: HomeAssistant,
    domain: str,
    entry_data: dict[str, Any],
    entry_options: dict[str, Any],
    entry_subentries: list[ConfigSubentryData],
) -> MockConfigEntry:
    version, minor_version = entry_version(domain)
    entry = MockConfigEntry(
        domain=domain,
        version=version,
        minor_version=minor_version,
        title=domain,
        data=entry_data,
        options=entry_options,
        subentries_data=entry_subentries,
    )
    entry.add_to_hass(hass)
    return entry


@pytest.fixture
async def setup_entry(hass: HomeAssistant, config_entry: MockConfigEntry) -> MockConfigEntry:
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    assert config_entry.state is ConfigEntryState.LOADED
    return config_entry


def _flow_kind(flow: FlowHandler[Any, Any, Any], domain: str) -> str | None:
    """Where a flow of this component keeps its texts (config, options, config_subentries.<x>);
    None for another integration's flow."""
    if isinstance(flow, ConfigFlow):
        return "config" if flow.handler == domain else None
    if isinstance(flow, OptionsFlow):
        entry = flow.hass.config_entries.async_get_entry(flow.handler)
        return "options" if entry is not None and entry.domain == domain else None
    if isinstance(flow, ConfigSubentryFlow):
        entry_id, subentry_type = flow.handler
        entry = flow.hass.config_entries.async_get_entry(entry_id)
        if entry is not None and entry.domain == domain:
            return f"config_subentries.{subentry_type}"
    return None


def _fields(schema: Any, step: str) -> Iterator[tuple[str, Any]]:
    """(translation path, validator) of a form's fields; a section's name has no validator."""
    for key, value in (getattr(schema, "schema", None) or {}).items():
        name = str(getattr(key, "schema", key))
        if isinstance(value, section):
            yield f"{step}.sections.{name}.name", None
            yield from _fields(value.schema, f"{step}.sections.{name}")
        else:
            yield f"{step}.data.{name}", value


def _needed(kind: str, method: str, kwargs: Mapping[str, Any]) -> Iterator[str]:
    step = f"{kind}.step.{kwargs.get('step_id')}"
    if method == "async_show_form":
        for path, validator in _fields(kwargs.get("data_schema"), step):
            yield path
            if not isinstance(validator, SelectSelector):
                continue
            key = validator.config.get("translation_key")
            for option in validator.config.get("options", []) if key else []:
                value = option["value"] if isinstance(option, Mapping) else option
                yield f"selector.{key}.options.{value}"
        for error in (kwargs.get("errors") or {}).values():
            yield f"{kind}.error.{error}"
    elif method == "async_show_menu":
        options = kwargs.get("menu_options") or []
        if not isinstance(options, Mapping):  # a dict brings its own labels
            yield from (f"{step}.menu_options.{option}" for option in options)
    elif method == "async_abort":
        yield f"{kind}.abort.{kwargs.get('reason')}"


def _has(texts: Mapping[str, Any], path: str) -> bool:
    node: Any = texts
    for part in path.split("."):
        if not isinstance(node, Mapping) or part not in node:
            return False
        node = node[part]
    return isinstance(node, str)


@pytest.fixture
def flow_translations(domain: str) -> dict[str, Any]:
    """The texts flows are checked against: translations/en.json."""
    path = ROOT / "custom_components" / domain / "translations" / "en.json"
    return dict(json.loads(path.read_text()))


@pytest.fixture(autouse=True)
def check_flow_translations(
    monkeypatch: pytest.MonkeyPatch, domain: str, flow_translations: dict[str, Any]
) -> Generator[None]:
    """Fail a test that shows a flow step, menu, error or abort without its text in
    translations/en.json (Home Assistant shows the bare key)."""
    texts = flow_translations
    missing: set[str] = set()

    def checked(method: str) -> Callable[..., Any]:
        original = getattr(FlowHandler, method)

        def wrapper(flow: FlowHandler[Any, Any, Any], *args: Any, **kwargs: Any) -> Any:
            if kind := _flow_kind(flow, domain):
                if method == "async_abort" and args:
                    kwargs = {**kwargs, "reason": args[0]}
                missing.update(p for p in _needed(kind, method, kwargs) if not _has(texts, p))
            return original(flow, *args, **kwargs)

        return wrapper

    for method in ("async_show_form", "async_show_menu", "async_abort"):
        monkeypatch.setattr(FlowHandler, method, checked(method))
    yield
    if missing:
        pytest.fail(
            "add to translations/en.json (and the other languages): " + ", ".join(sorted(missing)),
            pytrace=False,
        )
