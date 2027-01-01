"""Lock the test environment with the package versions Home Assistant fixes.

Usage: ha_lock.py [uv lock arguments, e.g. --upgrade]

Home Assistant fixes the versions of many packages (package_constraints.txt, requirements_all.txt),
but uv does not know them and locks the newest. So those of the packages in uv.lock are written into
pyproject.toml, as [tool.uv] constraint-dependencies: no lock can differ from them then. They are
those of the release the tests run on (pytest-homeassistant's version). A package Home Assistant
does not name stays uv's choice.

Run by `mise run kit:lock`, kit:update, kit:ha (its --trial too) and a new component's first setup.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable
import json
from pathlib import Path
import re
import subprocess
import sys
import tomllib
from urllib.request import urlopen

SOURCES = (
    "https://raw.githubusercontent.com/home-assistant/core/{}/homeassistant/package_constraints.txt",
    "https://raw.githubusercontent.com/home-assistant/core/{}/requirements_all.txt",
)
LINE = re.compile(r"([A-Za-z0-9][A-Za-z0-9._-]*)(?:\[[^\]]*\])?\s*([=!<>~][^;#]*)")
COMMENT = (
    "# The versions Home Assistant fixes, of the packages in uv.lock: `mise run kit:lock` "
    "writes them.\n"
)
BLOCK = re.compile(
    rf"^{re.escape(COMMENT)}constraint-dependencies = \[(?:\]|\n.*?^\])$", re.M | re.S
)
PIN = re.compile(r"([A-Za-z0-9][A-Za-z0-9._-]*)(?:\[[^\]]*\])?\s*(==[^\s;,]+)")
PASSES = 6  # a package's other version may bring packages in


class LockError(Exception):
    pass


def normal(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def tested() -> str:
    """The Home Assistant release the tests run on, from pyproject.toml."""
    text = Path("pyproject.toml").read_text()
    found = re.search(r'"pytest-homeassistant(?:\[[^\]]*\])?==([^"]+)"', text)
    if not found:
        raise LockError("pyproject.toml pins no pytest-homeassistant")
    return found.group(1)


def parse(*texts: str) -> dict[str, list[str]]:
    """What Home Assistant asks of each package, such as {"httpx": ["==0.28.1"]}."""
    fixed: dict[str, list[str]] = {}
    for text in texts:
        for line in text.splitlines():
            if found := LINE.match(line):
                asked = fixed.setdefault(normal(found[1]), [])
                if (spec := found[2].replace(" ", "")) not in asked:
                    asked.append(spec)
    return fixed


def home_assistant(version: str) -> dict[str, list[str]]:
    texts = []
    for source in SOURCES:
        try:
            with urlopen(source.format(version), timeout=30) as response:
                texts.append(response.read().decode())
        except OSError as err:
            raise LockError(f"{source.format(version)}: {err}") from err
    return parse(*texts)


def locked() -> set[str]:
    """The packages in uv.lock, without the component itself."""
    lock = Path("uv.lock")
    if not lock.is_file():
        return set()
    packages = tomllib.loads(lock.read_text())["package"]
    return {normal(p["name"]) for p in packages if "virtual" not in p["source"]}


def other_pins(fixed: dict[str, list[str]]) -> list[str]:
    """The component's own exact pins (the test group, manifest.json) that Home Assistant fixes at
    another version."""
    project = tomllib.loads(Path("pyproject.toml").read_text())
    ours = [r for r in project.get("dependency-groups", {}).get("test", []) if isinstance(r, str)]
    for manifest in Path("custom_components").glob("*/manifest.json"):
        ours += json.loads(manifest.read_text()).get("requirements", [])
    wrong = []
    for requirement in dict.fromkeys(ours):
        if found := PIN.match(requirement):
            theirs = [spec for spec in fixed.get(normal(found[1]), []) if spec.startswith("==")]
            if theirs and found[2] not in theirs:
                wrong.append(f"{found[1]}{found[2]}: Home Assistant has {theirs[0][2:]}")
    return wrong


def constrain(names: Iterable[str], fixed: dict[str, list[str]]) -> bool:
    """Write the constraints of these packages into pyproject.toml; whether they changed."""
    pyproject = Path("pyproject.toml")
    text = pyproject.read_text()
    lines = [f'  "{name}{spec}",\n' for name in sorted(names) for spec in fixed.get(name, [])]
    block = f"constraint-dependencies = [{chr(10) if lines else ''}{''.join(lines)}]"
    if BLOCK.search(text):
        new = BLOCK.sub(lambda _: COMMENT + block, text, count=1)
    elif re.search(r"^\s*constraint-dependencies\b", text, re.M):
        raise LockError(
            "pyproject.toml has constraint-dependencies of its own, which the kit writes: move "
            "them into the test group and delete the list"
        )
    elif re.search(r"^\[tool\.uv\]$", text, re.M):  # from before the kit had it
        head = f"[tool.uv]\n{COMMENT}{block}\n"
        new = re.sub(r"^\[tool\.uv\]$", lambda _: head, text, flags=re.M)
    else:
        new = f"{text.rstrip()}\n\n[tool.uv]\n{COMMENT}{block}\n"
    if new == text:
        return False
    pyproject.write_text(new)
    return True


def lock(version: str, *args: str, own: Collection[str] = ()) -> None:
    """uv.lock with Home Assistant `version`'s own packages. The other packages keep the version
    they have, unless `args` say otherwise (--upgrade); so do the packages in `own`."""
    kept = {normal(name) for name in own}
    fixed = {k: v for k, v in home_assistant(version).items() if k not in kept}
    if wrong := other_pins(fixed):  # all at once: uv names one a run
        raise LockError(
            f"pins that Home Assistant {version} has at another version, change them in "
            f"pyproject.toml (and manifest.json):\n  " + "\n  ".join(wrong)
        )
    constrain(locked(), fixed)
    for _ in range(PASSES):
        if subprocess.run(["uv", "lock", "--quiet", *args], check=False).returncode:
            raise LockError(
                f"uv lock failed (its reason is above): a requirement in pyproject.toml does not "
                f"go with what Home Assistant {version} fixes"
            )
        if not constrain(locked(), fixed):
            return
    raise LockError(f"uv.lock did not settle in {PASSES} passes")


def main(argv: list[str]) -> int:
    try:
        version = tested()
        lock(version, *(arg for arg in argv if arg != "--"))
    except tomllib.TOMLDecodeError as err:  # conflict markers, or a second list of constraints
        print(f"uv.lock: pyproject.toml or uv.lock cannot be read: {err}", file=sys.stderr)
        return 1
    except LockError as err:
        print(f"uv.lock: {err}", file=sys.stderr)
        return 1
    print(f"uv.lock has the package versions of Home Assistant {version}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
