"""Tests from ha-integration-kit.

Do not edit: `mise run kit:update` replaces this folder.
"""

from __future__ import annotations

import ast
import json
from pathlib import Path
import re
import sys
import tomllib
from typing import Any
import warnings

import pytest
import yaml

from .plugin import ROOT, component_domain


def _answers() -> dict[str, object]:
    return yaml.safe_load((ROOT / ".copier-answers.yml").read_text())  # type: ignore[no-any-return]


def _lock() -> Any:
    """tools/kit/scripts/kitlock.py's Lock of this component."""
    sys.path.insert(0, str(ROOT / "tools" / "kit" / "scripts"))
    import kitlock

    return kitlock, kitlock.Lock.load(ROOT, component_domain()), kitlock.features(ROOT)


def _kit_files(on: bool = True) -> dict[str, str]:
    """The template's files this component has (some only with the panel or a feature);
    on=False: those it has not."""
    _, lock, have = _lock()
    return lock.kit_files(have, on=on)  # type: ignore[no-any-return]


class KitEditedWarning(UserWarning):
    """A kit file edited in the component: fine to try a kit change ahead of a kit release, but
    the change belongs in the kit, and the next kit:update merges over it."""


def test_kit_files_are_the_template_version() -> None:
    """Template files are not edited here: change the template, then mise run kit:update. An
    edited one is a warning, not a failure, so a kit change can be tried here first; a missing
    one fails."""
    kitlock, _, _ = _lock()
    files = _kit_files()
    missing = [path for path in sorted(files) if not (ROOT / path).is_file()]
    assert not missing, f"missing (from the template): {missing}: mise run kit:update"
    for path in sorted(files):
        if not kitlock.same(ROOT / path, files[path]):
            warnings.warn(
                f"{path} differs from the kit's version: make the change in the kit "
                "(github.com/MarZab/ha-integration-kit), then mise run kit:update",
                KitEditedWarning,
                stacklevel=1,
            )


TASK_FOLDERS = (ROOT / "tools" / "kit", ROOT / "tools" / "tasks")


def _task_files() -> list[Path]:
    """The files in the task folders that start with a shebang: tasks (mise reads the
    shebang on Windows, the execute bit elsewhere)."""
    return [
        path
        for folder in TASK_FOLDERS
        for path in sorted(folder.rglob("*"))
        if path.is_file() and "__pycache__" not in path.parts and path.read_bytes()[:2] == b"#!"
    ]


@pytest.mark.skipif(sys.platform == "win32", reason="Windows has no execute bit")
def test_tasks_are_executable() -> None:
    """A task file without the execute bit is no task on Linux and macOS: mise leaves it out
    of `mise tasks` without a word (git keeps the bit: `git update-index --chmod=+x`)."""
    missing = [
        p.relative_to(ROOT).as_posix() for p in _task_files() if not p.stat().st_mode & 0o111
    ]
    assert not missing, f"not executable (chmod +x): {missing}"


def test_task_folders_hold_no_toml() -> None:
    """Newer mise reads every .toml in a task folder as task definitions (not those whose
    name starts with a dot, such as the kit's .ruff.toml)."""
    found = [
        p.relative_to(ROOT).as_posix()
        for folder in TASK_FOLDERS
        for p in folder.rglob("*.toml")
        if not any(part.startswith(".") for part in p.relative_to(folder).parts)
    ]
    assert not found, f"move these out of the task folders: {found}"


def test_no_module_is_imported_by_a_relative_name() -> None:
    """importlib.import_module(".x", package) in the event loop is reported by Home Assistant as
    a blocking call ("Detected blocking call to import_module ... inside the event loop") even
    when the module is loaded: it only lets names that are in sys.modules through, and a relative
    name never is. Home Assistant skips that check in tests, so only this finds it. Give the
    full name: import_module(f"{__package__}.x")."""
    folder = ROOT / "custom_components" / component_domain()
    found = []
    for source in sorted(folder.rglob("*.py")):
        for node in ast.walk(ast.parse(source.read_text(encoding="utf-8"))):
            if not isinstance(node, ast.Call) or not node.args:
                continue
            func = node.func
            name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")
            first = node.args[0]
            relative = isinstance(first, ast.Constant) and str(first.value).startswith(".")
            if name == "import_module" and (relative or len(node.args) > 1 or node.keywords):
                found.append(f"{source.relative_to(ROOT).as_posix()}:{node.lineno}")
    assert not found, f"import_module with a relative name: {found}"


def test_kit_folders_have_only_template_files() -> None:
    """The component's own files go elsewhere (its tasks in tools/tasks/, its fixtures in
    tests/conftest.py): a template update would leave them behind in the template's folders."""
    kitlock, lock, have = _lock()
    added = kitlock.added(ROOT, lock, have)
    assert not added, f"not the template's, move them out of its folders: {sorted(added)}"


def test_features_are_the_chosen_ones() -> None:
    """kit.toml's features are the ones the kit files were written for, and the files of the
    others are not here: mise run kit:update after adding one."""
    path = ROOT / "kit.toml"
    wanted = tomllib.loads(path.read_text()) if path.is_file() else {}
    answers = _answers()
    chosen = sorted(f for f in answers.get("features") or [] if isinstance(f, str))
    if answers.get("panel"):
        chosen = sorted([*chosen, "panel"])
    assert sorted(wanted.get("features", chosen)) == chosen, (
        f"kit.toml asks for {sorted(wanted.get('features', []))}, the kit has {chosen}: "
        "mise run kit:update"
    )
    kitlock, _, _ = _lock()
    left = sorted(path for path in _kit_files(on=False) if (ROOT / path).exists())
    inside = [path for path in left if kitlock.in_kit_folder(path)]
    assert not inside, f"kit files of features not chosen: {inside} (mise run kit:update)"
    for path in sorted(set(left) - set(inside)):
        # outside its folders the kit removes nothing: the component deletes it
        warnings.warn(f"{path}: the settings no longer choose it, delete it", stacklevel=1)


def _name(requirement: str) -> str:
    return re.split(r"[\s<>=!~;\[]", requirement, maxsplit=1)[0].lower().replace("_", "-")


def test_manifest_requirements_are_test_dependencies() -> None:
    """The tests run with what Home Assistant installs: each manifest.json requirement is in the
    test group of pyproject.toml, with the same version."""
    domain = component_domain()
    manifest = json.loads((ROOT / "custom_components" / domain / "manifest.json").read_text())
    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text())
    test_group = {
        _name(req): req.replace(" ", "")
        for req in pyproject["dependency-groups"]["test"]
        if isinstance(req, str)
    }
    for requirement in manifest.get("requirements", []):
        assert test_group.get(_name(requirement)) == requirement.replace(" ", ""), (
            f"add {requirement} to [dependency-groups] test in pyproject.toml"
        )


def _pinned(requirement: str) -> tuple[str, str] | None:
    """(name, version) of a requirement pinned with ==, else None."""
    found = re.fullmatch(r"([A-Za-z0-9._\-\[\],]+)==([^\s;,]+).*", requirement.replace(" ", ""))
    return (_name(found.group(1)), found.group(2)) if found else None


def _home_assistant_pins() -> dict[str, dict[str, set[str]]]:
    """What the installed Home Assistant pins, by package: version -> where (its constraints or
    the integrations whose manifest requires it)."""
    import homeassistant

    base = Path(homeassistant.__file__).parent
    pins: dict[str, dict[str, set[str]]] = {}

    def add(requirement: str, where: str) -> None:
        if pinned := _pinned(requirement):
            pins.setdefault(pinned[0], {}).setdefault(pinned[1], set()).add(where)

    for line in (base / "package_constraints.txt").read_text().splitlines():
        if line and not line.startswith(("#", "-")):
            add(line, "package_constraints.txt")
    for manifest in base.glob("components/*/manifest.json"):
        for requirement in json.loads(manifest.read_text()).get("requirements", []):
            add(requirement, manifest.parent.name)
    return pins


def test_pins_match_home_assistant() -> None:
    """A version pinned in the test group or manifest.json that Home Assistant pins too (its own
    integrations' requirements, such as the frontend, or its constraints) is the same version:
    otherwise the tests run with something Home Assistant does not install, or it cannot install
    the integration. `mise run kit:ha` lists them after an upgrade."""
    from homeassistant.const import __version__

    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text())
    manifest = json.loads(
        (ROOT / "custom_components" / component_domain() / "manifest.json").read_text()
    )
    ours = [r for r in pyproject["dependency-groups"]["test"] if isinstance(r, str)]
    ours += manifest.get("requirements", [])
    ha_pins = _home_assistant_pins()
    wrong = []
    for requirement in ours:
        pinned = _pinned(requirement)
        if not pinned or pinned[0] in ("homeassistant", "pytest-homeassistant"):
            continue
        name, version = pinned
        theirs = ha_pins.get(name, {})
        if theirs and version not in theirs:
            want = ", ".join(f"{v} ({', '.join(sorted(w))})" for v, w in sorted(theirs.items()))
            wrong.append(f"{name}=={version}: Home Assistant {__version__} pins {want}")
    assert not wrong, "\n".join(wrong)


def test_lock_has_home_assistants_versions() -> None:
    """uv.lock has the package versions Home Assistant fixes (`mise run kit:lock`)."""
    from homeassistant.const import __version__

    lock = ROOT / "uv.lock"
    if not lock.is_file():
        pytest.skip("no uv.lock")
    ha_pins = _home_assistant_pins()
    # the integration's own requirements: test_pins_match_home_assistant has those
    manifest = json.loads(
        (ROOT / "custom_components" / component_domain() / "manifest.json").read_text()
    )
    for requirement in manifest.get("requirements", []):
        ha_pins.pop(_name(requirement), None)
    wrong = []
    for package in tomllib.loads(lock.read_text())["package"]:
        theirs = ha_pins.get(_name(package["name"]), {})
        if theirs and package.get("version") not in theirs:
            wrong.append(f"{package['name']} {package.get('version')}, not {' or '.join(theirs)}")
    assert not wrong, (
        f"uv.lock differs from Home Assistant {__version__} (mise run kit:lock): {'; '.join(wrong)}"
    )


BRAND_NAMES = {
    f"{dark}{kind}{hdpi}.png"
    for dark in ("", "dark_")
    for kind in ("icon", "logo")
    for hdpi in ("", "@2x")
}


def _png_size(path: Path) -> tuple[int, int]:
    head = path.read_bytes()[:24]
    assert head[:8] == b"\x89PNG\r\n\x1a\n", f"{path.name} is not a PNG"
    return int.from_bytes(head[16:20], "big"), int.from_bytes(head[20:24], "big")


def test_brand_images() -> None:
    """Home Assistant (2026.3+) shows the integration's own brand/ images: an icon.png at least,
    named and sized as the brands repository asks (github.com/home-assistant/brands)."""
    brand = ROOT / "custom_components" / component_domain() / "brand"
    assert (brand / "icon.png").is_file(), (
        f"add {brand.relative_to(ROOT)}/icon.png (256x256) and icon@2x.png (512x512)"
    )
    for image in sorted(brand.iterdir()):
        if image.name.startswith("."):
            continue
        assert image.name in BRAND_NAMES, f"brand/{image.name}: not one of {sorted(BRAND_NAMES)}"
        width, height = _png_size(image)
        hdpi = "@2x" in image.name
        if "icon" in image.name:
            side = 512 if hdpi else 256
            assert (width, height) == (side, side), f"brand/{image.name}: {width}x{height}"
        else:
            low, high = (256, 512) if hdpi else (128, 256)
            assert low <= min(width, height) <= high, f"brand/{image.name}: {width}x{height}"


def _strings(value: object, prefix: str = "") -> dict[str, str]:
    """Every text of a translation file, by its dotted key."""
    if not isinstance(value, dict):
        return {prefix: str(value)}
    return {
        key: text
        for k, v in value.items()
        for key, text in _strings(v, f"{prefix}.{k}" if prefix else k).items()
    }


def _keys(value: object) -> set[str]:
    return set(_strings(value))


PLACEHOLDER = re.compile(r"\{(\w+)\}")


def _placeholders(text: str) -> set[str]:
    return set(PLACEHOLDER.findall(text))


def test_translations_have_the_same_keys() -> None:
    """Every translation has the keys translations/en.json has, no more and no fewer (hassfest
    checks en.json and strings.json, not the other languages); strings.json, when there is one,
    has en.json's keys too."""
    folder = ROOT / "custom_components" / component_domain()
    english = _keys(json.loads((folder / "translations" / "en.json").read_text()))
    others = sorted((folder / "translations").glob("*.json"))
    if (folder / "strings.json").is_file():
        others.append(folder / "strings.json")
    problems = []
    for file in others:
        if file.name == "en.json":
            continue
        keys = _keys(json.loads(file.read_text()))
        if missing := sorted(english - keys):
            problems.append(f"{file.name} lacks {missing}")
        if extra := sorted(keys - english):
            problems.append(f"{file.name} has keys en.json does not: {extra}")
    assert not problems, "\n".join(problems)


def test_translations_have_the_same_placeholders() -> None:
    """A text names the same {placeholders} in every language as in en.json: Home Assistant
    fails to show a text whose placeholder it is not given."""
    folder = ROOT / "custom_components" / component_domain()
    english = _strings(json.loads((folder / "translations" / "en.json").read_text()))
    problems = []
    for file in sorted((folder / "translations").glob("*.json")):
        for key, text in _strings(json.loads(file.read_text())).items():
            if key not in english or "[%key:" in text + english[key]:
                continue
            if _placeholders(text) != _placeholders(english[key]):
                problems.append(f"{file.name} {key}: {text!r}, en.json {english[key]!r}")
    assert not problems, "\n".join(problems)


def _raised_translations() -> list[tuple[str, int, str, set[str] | None]]:
    """(file, line, translation_key, placeholder names or None when not literal) of every call
    with translation_domain (not Home Assistant's own) and a literal translation_key: the
    integration's exceptions."""
    domain = component_domain()
    folder = ROOT / "custom_components" / domain
    found = []
    for source in sorted(folder.rglob("*.py")):
        if "_kit" in source.relative_to(folder).parts:
            continue
        for node in ast.walk(ast.parse(source.read_text())):
            if not isinstance(node, ast.Call):
                continue
            kwargs = {k.arg: k.value for k in node.keywords if k.arg}
            where, key = kwargs.get("translation_domain"), kwargs.get("translation_key")
            if where is None or not isinstance(key, ast.Constant):
                continue
            if isinstance(where, ast.Constant) and where.value != domain:
                continue
            names: set[str] | None = None
            values = kwargs.get("translation_placeholders")
            if values is None:
                names = set()
            elif isinstance(values, ast.Dict) and all(
                isinstance(k, ast.Constant) for k in values.keys
            ):
                names = {str(k.value) for k in values.keys if isinstance(k, ast.Constant)}
            found.append((source.relative_to(ROOT).as_posix(), node.lineno, str(key.value), names))
    return found


def test_raised_exceptions_are_translated() -> None:
    """Every translation_key an exception of the integration is raised with is in
    translations/en.json under exceptions (exception-translations rule), with the placeholders
    the code gives it."""
    folder = ROOT / "custom_components" / component_domain()
    exceptions = json.loads((folder / "translations" / "en.json").read_text()).get("exceptions", {})
    problems = []
    for file, line, key, names in _raised_translations():
        message = exceptions.get(key, {}).get("message")
        if message is None:
            problems.append(f"{file}:{line}: add exceptions.{key}.message to en.json")
        elif names is not None and names != _placeholders(message):
            problems.append(
                f"{file}:{line}: {key} is given {sorted(names)}, its message uses "
                f"{sorted(_placeholders(message))}"
            )
    assert not problems, "\n".join(problems)


def test_the_oldest_home_assistant_is_a_release_not_newer_than_the_tested_one() -> None:
    """The oldest supported Home Assistant (hacs.json, or the min_ha_version answer) is a release,
    no newer than the one the tests run on."""
    from homeassistant.const import __version__
    from packaging.version import Version

    hacs = ROOT / "hacs.json"
    minimum = json.loads(hacs.read_text()).get("homeassistant") if hacs.is_file() else None
    where = "hacs.json homeassistant" if minimum else ".copier-answers.yml min_ha_version"
    minimum = str(minimum or _answers().get("min_ha_version"))
    assert re.fullmatch(r"20\d\d\.([1-9]|1[0-2])\.\d+(b\d+)?", minimum), (
        f"{where} {minimum} is no Home Assistant release: "
        f"mise run kit:ha -- <version> --min <oldest>"
    )
    assert Version(minimum) <= Version(__version__), (
        f"{where} {minimum} is newer than the tested {__version__}: mise run kit:ha -- <version>"
    )


def test_manifest_and_hacs_json_have_what_the_kit_needs() -> None:
    """manifest.json and hacs.json are the component's (copier writes them once): a kit feature
    added later (http, cards, the panel) needs Home Assistant's http, frontend, panel_custom or
    websocket_api set up first; and with a frontend (a panel or cards) the built files are not in
    git: hacs.json has zip_release and filename <domain>.zip (the release workflow's zip), or HACS
    installs from source and users get no frontend. mise run kit:update adds them."""
    kitlock, _, _ = _lock()
    problems = kitlock.setting_problems(ROOT, component_domain())
    assert not problems, "\n".join(problems)


def _created_issues() -> list[tuple[str, int, str, set[str] | None]]:
    """(file, line, translation_key, placeholder names or None when not literal) of every repair
    issue the integration creates (async_create_issue / create_issue with a literal key)."""
    domain = component_domain()
    folder = ROOT / "custom_components" / domain
    found = []
    for source in sorted(folder.rglob("*.py")):
        for node in ast.walk(ast.parse(source.read_text())):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")
            if name not in ("async_create_issue", "create_issue"):
                continue
            kwargs = {k.arg: k.value for k in node.keywords if k.arg}
            key, where = kwargs.get("translation_key"), kwargs.get("issue_domain")
            if not isinstance(key, ast.Constant):
                continue
            if where is None and len(node.args) > 1:
                where = node.args[1]  # the issue's domain, also its translations' domain
            if isinstance(where, ast.Constant) and where.value != domain:
                continue
            names: set[str] | None = None
            values = kwargs.get("translation_placeholders")
            if values is None:
                names = set()
            elif isinstance(values, ast.Dict) and all(
                isinstance(k, ast.Constant) for k in values.keys
            ):
                names = {str(k.value) for k in values.keys if isinstance(k, ast.Constant)}
            found.append((source.relative_to(ROOT).as_posix(), node.lineno, str(key.value), names))
    return found


def test_repair_issues_are_translated() -> None:
    """Every repair issue the integration creates has issues.<key>.title (and a description, or
    a fix_flow) in translations/en.json, using only the placeholders the code gives it."""
    folder = ROOT / "custom_components" / component_domain()
    issues = json.loads((folder / "translations" / "en.json").read_text()).get("issues", {})
    problems = []
    for file, line, key, names in _created_issues():
        issue = issues.get(key, {})
        if "title" not in issue or not ("description" in issue or "fix_flow" in issue):
            problems.append(f"{file}:{line}: add issues.{key}.title and description to en.json")
            continue
        used = _placeholders(issue["title"]) | _placeholders(issue.get("description", ""))
        if names is not None and not used <= names:
            problems.append(f"{file}:{line}: {key} uses {sorted(used)}, given {sorted(names)}")
    assert not problems, "\n".join(problems)


STORE_TOO_NEW = (
    "{name} was saved by a newer release of the integration (version {version}): install that "
    "release again, or restore a backup."
)
# The errors each kit module raises, translated with the integration's exceptions.<key>.
KIT_ERRORS = {
    "access": {
        "not_allowed": "You are not allowed to do this.",
        "invalid_grant": "Not a valid grant: {error}",
        "store_too_new": STORE_TOO_NEW,
    },
    "store": {"store_too_new": STORE_TOO_NEW},
    "coordinator": {"store_too_new": STORE_TOO_NEW},  # its quota is a VersionedStore
    "database": {"database_closed": "{name} is closed; reload the integration."},
    "panel": {"frontend_missing": "The panel is missing ({module}): reinstall the integration."},
    "frontend": {"frontend_missing": "The frontend is missing ({module}): reinstall it."},
    "cards": {"frontend_missing": "The cards are missing ({module}): reinstall the integration."},
}


def test_errors_the_kit_raises_are_translated() -> None:
    """The kit modules the integration uses raise translated errors: their keys are in
    translations/en.json under exceptions (with the placeholders they give)."""
    folder = ROOT / "custom_components" / component_domain()
    own = [
        source.read_text()
        for source in folder.rglob("*.py")
        if "_kit" not in source.relative_to(folder).parts
    ]
    exceptions = json.loads((folder / "translations" / "en.json").read_text()).get("exceptions", {})
    missing = []
    for module, keys in KIT_ERRORS.items():
        # the component's own `from .store import ...` is its own module, never the kit's
        pattern = re.compile(rf"_kit(\.{module}\b|\s+import\s+.*\b{module}\b)")
        if not any(pattern.search(text) for text in own):
            continue
        missing += [
            f'"{key}": {{"message": "{text}"}}'
            for key, text in keys.items()
            if key not in exceptions
        ]
    assert not missing, "add to exceptions in translations/en.json: " + ", ".join(missing)
