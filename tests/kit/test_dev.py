"""The kit's dev tooling without a dev Home Assistant: subentries in the test plugin, the answers
mise run dev:install reads from tools/dev-flow.json, and the subentries it adds on a rerun."""

from __future__ import annotations

from collections.abc import Iterator
import importlib
import json
from pathlib import Path
import sys
from types import ModuleType
from typing import Any

from homeassistant.config_entries import ConfigSubentryData
import pytest
from pytest_homeassistant.common import MockConfigEntry

from .plugin import ROOT, subentry

SCRIPTS = ROOT / "tools/kit/scripts"


@pytest.fixture
def entry_subentries() -> list[ConfigSubentryData]:
    family = subentry("inbox", "Family", {"address": "family@example.com"})
    return [family, subentry("inbox", "Ana")]


async def test_the_entry_has_the_subentries(config_entry: MockConfigEntry) -> None:
    subs = sorted(config_entry.subentries.values(), key=lambda s: s.title)
    assert [(s.subentry_type, s.title) for s in subs] == [("inbox", "Ana"), ("inbox", "Family")]
    assert subs[1].data == {"address": "family@example.com"}
    assert all(s.subentry_id for s in subs)


@pytest.fixture
def dev_install() -> Iterator[ModuleType]:
    sys.path.insert(0, str(SCRIPTS))
    try:
        yield importlib.import_module("dev_install")
    finally:
        sys.path.remove(str(SCRIPTS))


@pytest.mark.parametrize(
    ("content", "config", "subentries"),
    [
        (None, [], {}),
        ([{"name": "x"}], [{"name": "x"}], {}),
        ({"config": [{"name": "x"}]}, [{"name": "x"}], {}),
        ({"subentries": {"inbox": [[{"a": 1}]]}}, [], {"inbox": [[{"a": 1}]]}),
    ],
)
def test_dev_flow_answers(
    dev_install: ModuleType, tmp_path: Path, content: Any, config: Any, subentries: Any
) -> None:
    path = tmp_path / "dev-flow.json"
    if content is not None:
        path.write_text(json.dumps(content))
    assert dev_install.read_answers(path) == (config, subentries)


def test_dev_flow_answers_refuse_unknown_keys(dev_install: ModuleType, tmp_path: Path) -> None:
    path = tmp_path / "dev-flow.json"
    path.write_text(json.dumps({"config": [], "subentry": {}}))
    with pytest.raises(SystemExit, match="config, subentries"):
        dev_install.read_answers(path)


class FakeHA:
    """The DevHA calls add_subentries makes: the entry starts with `have`."""

    def __init__(self, have: list[str], stop_at: int | None = None) -> None:
        self.have = list(have)
        self.added: list[tuple[str, list[dict[str, Any]]]] = []
        self.stop_at = stop_at

    def subentries(self, entry_id: str) -> list[dict[str, Any]]:
        return [{"subentry_type": kind} for kind in self.have]

    def subentry(self, entry_id: str, kind: str, answers: list[dict[str, Any]]) -> Any:
        if self.stop_at is not None and len(self.added) == self.stop_at:
            return {"type": "form", "step_id": "user", "errors": {"base": "x"}}
        self.added.append((kind, answers))
        return {"type": "create_entry", "title": answers[0]["title"]}


def test_install_adds_only_the_missing_subentries(dev_install: ModuleType) -> None:
    wanted = {
        "inbox": [[{"title": "Family"}], [{"title": "Ana"}]],
        "feed": [[{"title": "News"}]],
    }
    ha = FakeHA(have=["inbox"])
    lines = dev_install.add_subentries(ha, "entry", wanted)
    assert ha.added == [("inbox", [{"title": "Ana"}]), ("feed", [{"title": "News"}])]
    assert lines == ["added inbox: Ana", "added feed: News"]
    # a rerun with all of them adds nothing
    assert dev_install.add_subentries(FakeHA(have=["inbox", "inbox", "feed"]), "e", wanted) == []


def test_install_stops_at_a_subentry_that_needs_input(dev_install: ModuleType) -> None:
    wanted = {"inbox": [[{"title": "Family"}], [{"title": "Ana"}]]}
    lines = dev_install.add_subentries(FakeHA(have=[], stop_at=1), "entry", wanted)
    stopped = "inbox: the subentry flow stopped at user {'base': 'x'}"
    assert lines == ["added inbox: Family", stopped]


def test_the_first_configuration_loads_only_what_is_needed() -> None:
    sys.path.insert(0, str(SCRIPTS))
    try:
        devenv = importlib.import_module("devenv")
    finally:
        sys.path.remove(str(SCRIPTS))
    import yaml

    config = yaml.safe_load(devenv.first_config("demo"))
    assert "default_config" not in config
    assert config["homeassistant"]["country"]
    assert config["logger"]["logs"] == {"custom_components.demo": "debug"}
