"""Move the tests and the dev Home Assistant to another Home Assistant release.

Usage: ha_upgrade.py <version> [--min <version>] [copier update arguments, e.g. --vcs-ref main]
       ha_upgrade.py <version> --trial

<version> is a release, or `stable` / `beta` for the newest one (beta: a beta when one is newer),
or `minimum` for the oldest release the integration claims to support (hacs.json's homeassistant;
without a hacs.json, min_ha_version in .copier-answers.yml).

Checks pytest-homeassistant <version> is published, reads the home-assistant-frontend that
release's frontend integration requires, and runs `mise run kit:update` with ha_version
(and frontend_version, and min_ha_version with --min, also written to hacs.json). Then locks with
the package versions that Home Assistant fixes (ha_lock.py). It first lists every pin of this
component that the new Home Assistant has at another version: fix those in pyproject.toml.

--trial (CI: `minimum` on every push, `stable` and `beta` weekly): no template update; the
pins in pyproject.toml are set for the run (the test group's other exact pins, except the
integration's own requirements, take what that Home Assistant allows), the tests run (mise run
test), and pyproject.toml and uv.lock are put back.
"""

from __future__ import annotations

import json
from pathlib import Path
import re
import subprocess
import sys
from urllib.error import HTTPError
from urllib.request import urlopen

import ha_lock  # next to this file

PYPI = "https://pypi.org/pypi/pytest-homeassistant/{}/json"
RELEASES = "https://pypi.org/pypi/pytest-homeassistant/json"
VERSION = re.compile(r"(\d+)\.(\d+)\.(\d+)(?:b(\d+))?")
FRONTEND = (
    "https://raw.githubusercontent.com/home-assistant/core/{}/homeassistant/components/frontend/"
    "manifest.json"
)


def published(version: str) -> bool:
    try:
        with urlopen(PYPI.format(version), timeout=30):
            return True
    except HTTPError as err:
        if err.code == 404:
            return False
        raise


def _order(version: str) -> tuple[int, ...]:
    found = VERSION.fullmatch(version)
    assert found
    year, month, patch, beta = found.groups()
    return (int(year), int(month), int(patch), int(beta) if beta else 1 << 30)


def newest(channel: str) -> str:
    """The newest pytest-homeassistant: a release (stable), or a release or beta (beta)."""
    with urlopen(RELEASES, timeout=30) as response:
        releases: dict[str, list[object]] = json.load(response)["releases"]
    versions = [
        v
        for v, files in releases.items()
        if files and VERSION.fullmatch(v) and (channel == "beta" or "b" not in v)
    ]
    return max(versions, key=_order)


def set_pins(pins: dict[str, str]) -> None:
    pyproject = Path("pyproject.toml")
    text = pyproject.read_text()
    for name, version in pins.items():
        # with its extras, if any: "pytest-homeassistant[bluetooth]==..."
        text = re.sub(rf'"({re.escape(name)}(?:\[[^\]]*\])?)==[^"]*"', rf'"\g<1>=={version}"', text)
    pyproject.write_text(text)


def own_requirements() -> set[str]:
    """The packages the integration itself requires (manifest.json)."""
    return {
        ha_lock.normal(re.split(r"[^A-Za-z0-9._-]", r.strip())[0])
        for m in Path("custom_components").glob("*/manifest.json")
        for r in json.loads(m.read_text()).get("requirements", [])
    }


def relax_pins(keep: set[str]) -> list[str]:
    """For a trial: the test group's other exact pins (the Home Assistant integrations' own
    requirements a component's tests load, such as hassil) without their version, so uv takes
    what that Home Assistant allows. The integration's own requirements (manifest.json) and
    `keep` stay exact. Returns the relaxed names."""
    own = own_requirements()
    pyproject = Path("pyproject.toml")
    text = pyproject.read_text()
    relaxed = []

    def relax(match: re.Match[str]) -> str:
        name = match.group(1)
        if ha_lock.normal(name) in own or name in keep:
            return match.group(0)
        relaxed.append(name)
        return f'"{name}"'

    start = text.find("test = [")
    end = text.find("\n]", start)  # not the "]" of an extra
    if start < 0:
        return relaxed
    group = re.sub(r'"([A-Za-z0-9_.\-]+)==[^"]*"', relax, text[start:end])
    pyproject.write_text(text[:start] + group + text[end:])
    return relaxed


def tested() -> str | None:
    """The pytest-homeassistant version pyproject.toml pins (the release the tests run on)."""
    found = re.search(
        r'"pytest-homeassistant(?:\[[^\]]*\])?==([^"]+)"',
        Path("pyproject.toml").read_text(),
    )
    return found.group(1) if found else None


def hacs_minimum() -> str:
    """The oldest Home Assistant supported: hacs.json's `homeassistant`, or without a hacs.json
    (no HACS step, no GitHub CI) the min_ha_version answer in .copier-answers.yml."""
    hacs = Path("hacs.json")
    minimum = json.loads(hacs.read_text()).get("homeassistant") if hacs.is_file() else None
    if not minimum and Path(".copier-answers.yml").is_file():
        found = re.search(
            r"^min_ha_version:\s*['\"]?([^'\"\s]+)", Path(".copier-answers.yml").read_text(), re.M
        )
        minimum = found.group(1) if found else None
    if not minimum:
        raise SystemExit(
            "no oldest Home Assistant: neither hacs.json (homeassistant) nor "
            ".copier-answers.yml (min_ha_version) names one"
        )
    return str(minimum)


def trial(version: str, panel: bool) -> int:
    """The tests on `version`, with pyproject.toml and uv.lock put back afterwards."""
    if version == tested():
        print(f"The tests already run on Home Assistant {version}")
        return 0
    pins = {"pytest-homeassistant": version}
    if panel:
        pins["home-assistant-frontend"] = frontend_of(version)
    saved = {f: Path(f).read_bytes() for f in ("pyproject.toml", "uv.lock") if Path(f).is_file()}
    try:
        set_pins(pins)
        relaxed = relax_pins(set(pins))
        print(f"Home Assistant {version}: {pins}", flush=True)
        if relaxed:
            print(f"as that Home Assistant allows: {', '.join(relaxed)}", flush=True)
        try:
            # the integration's own requirements stay as it ships them
            ha_lock.lock(version, "--prerelease", "allow", own=own_requirements())
        except ha_lock.LockError as err:
            print(err)
            return 1
        tests = subprocess.run(["mise", "run", "test", "--", "-q", "--no-header"], check=False)
        result = "pass" if not tests.returncode else "fail"
        print(f"\nThe tests {result} on Home Assistant {version}")
        return tests.returncode
    finally:
        for name, data in saved.items():
            Path(name).write_bytes(data)


def frontend_of(version: str) -> str:
    with urlopen(FRONTEND.format(version), timeout=30) as response:
        requirements: list[str] = json.load(response)["requirements"]
    return next(r.split("==")[1] for r in requirements if r.startswith("home-assistant-frontend=="))


def set_hacs_minimum(minimum: str) -> None:
    hacs = Path("hacs.json")
    if hacs.is_file():
        text = re.sub(r'("homeassistant":\s*")[^"]*(")', rf"\g<1>{minimum}\g<2>", hacs.read_text())
        hacs.write_text(text)


def conflicted() -> list[str]:
    """The files copier could not merge: git has them as unmerged, or (--conflict rej) there is
    a .rej file."""
    found: list[str] = []
    for args in (
        ["diff", "--name-only", "--diff-filter=U"],
        ["ls-files", "--others", "--exclude-standard", "--", "*.rej"],
    ):
        done = subprocess.run(["git", *args], capture_output=True, text=True, check=True)
        found += done.stdout.splitlines()
    return found


def kit_version(answers: str) -> list[str]:
    """Which kit the update goes to: the newest release, which is copier's own choice. But a
    component on kit commits after that release (v1.2-3-gabc1234) stays on them: copier refuses
    to go back."""
    import kit_status  # next to this file

    found = re.search(r"^_commit:\s*['\"]?(\S+-\d+-g[0-9a-f]+)['\"]?\s*$", answers, re.M)
    after = kit_status.AFTER.match(found.group(1)) if found else None
    if not found or not after or not kit_status.TAG.match(after["tag"]):
        return []
    src = re.search(r"^_src_path:\s*(.+?)\s*$", answers, re.M)
    newest = kit_status.newest_tag(src.group(1).strip("'\"")) if src else None
    if newest and kit_status.version(newest) > kit_status.version(after["tag"]):
        return []
    return ["--vcs-ref", found.group(1)]


def main(argv: list[str]) -> int:
    if not argv or argv[0].startswith("-"):
        print(__doc__, file=sys.stderr)
        return 2
    version, rest = argv[0], [a for a in argv[1:] if a != "--"]
    minimum = None
    if "--min" in rest:
        i = rest.index("--min")
        minimum, rest = rest[i + 1], rest[:i] + rest[i + 2 :]
    if version in ("stable", "beta"):
        version = newest(version)
    elif version == "minimum":
        version = hacs_minimum()
    if not published(version):
        print(f"pytest-homeassistant {version} is not on PyPI (yet)", file=sys.stderr)
        return 1
    answers = Path(".copier-answers.yml").read_text()
    panel = "panel: true" in answers or "\n- cards" in answers  # the frontend build
    if "--trial" in rest:
        return trial(version, panel)
    rest = [arg for arg in rest if arg != "--defaults"]  # given below: copier takes it once
    data = ["--data", f"ha_version={version}"]
    if panel:
        data += ["--data", f"frontend_version={frontend_of(version)}"]
    if minimum:
        data += ["--data", f"min_ha_version={minimum}"]
    if "--vcs-ref" not in rest and not any(a.startswith("--vcs-ref=") for a in rest):
        rest = [*rest, *kit_version(answers)]
    done = subprocess.run(
        ["mise", "run", "kit:update", "--", "--defaults", *data, *rest], check=False
    )
    if done.returncode:
        return done.returncode
    if minimum:
        set_hacs_minimum(minimum)
    if conflicts := conflicted():
        print(
            f"the update left conflicts in {', '.join(conflicts)}: solve them, "
            "run mise run kit:lock, then mise run check",
            file=sys.stderr,
        )
        return 1
    try:
        ha_lock.lock(version)
    except ha_lock.LockError as err:
        print(f"{err}\nthen: mise run kit:lock, mise run check")
        return 1
    check = ["uv", "run", "--exact", "--group", "test", "pytest", "-q", "--no-header"]
    pins = subprocess.run([*check, "tests/kit/test_kit.py", "-k", "pins"], check=False)
    if pins.returncode:
        print("\nfix the pins above in pyproject.toml (and manifest.json), then mise run check")
        return 1
    print(f"\nHome Assistant {version}: review the diff, then mise run check")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
