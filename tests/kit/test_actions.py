"""Tests of the integration's actions, from ha-integration-kit.

Do not edit: `mise run kit:update` replaces this folder.
"""

from __future__ import annotations

import json

from homeassistant.core import HomeAssistant
from pytest_homeassistant.common import MockConfigEntry
import yaml

from .plugin import ROOT


async def test_registered_actions_are_described(
    hass: HomeAssistant, setup_entry: MockConfigEntry, domain: str
) -> None:
    """Every action the integration registers (once set up) is in services.yaml and has a name in
    translations/en.json, which the action editor shows; services.yaml lists no action that is not
    registered. hassfest sees only the files, not what the code registers."""
    folder = ROOT / "custom_components" / domain
    registered = set(hass.services.async_services_for_domain(domain))
    services = folder / "services.yaml"
    described = set(yaml.safe_load(services.read_text()) or {}) if services.is_file() else set()
    english = json.loads((folder / "translations" / "en.json").read_text())
    named = {name for name, text in (english.get("services") or {}).items() if text.get("name")}
    problems = []
    if missing := sorted(registered - described):
        problems.append(f"registered, not in services.yaml: {missing}")
    if stale := sorted(described - registered):
        problems.append(f"in services.yaml, never registered: {stale}")
    if unnamed := sorted(registered - named):
        problems.append(f"no services.<action>.name in translations/en.json: {unnamed}")
    assert not problems, "\n".join(problems)
