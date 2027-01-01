"""A component's release extras, from [tool.kit.release] in its pyproject.toml:

    [tool.kit.release]
    build = "release:assets"        # a task of the component that builds the extra files
    assets = ["dist/*.zip"]         # attached to the GitHub release next to <domain>.zip
    stamp = [                       # the version is written into these by `mise run release`
      { path = "custom_components/pantry/const.py", pattern = 'VERSION = "([^"]*)"' },
    ]

`pattern` is a regular expression with one group, the version; it must match exactly once.

Usage (the release workflow): release_assets.py build   the build task, or nothing
                               release_assets.py files   the files to attach, one per line
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import re
import sys
import tomllib
from typing import Any


@dataclass(frozen=True)
class Stamp:
    path: Path
    pattern: re.Pattern[str]


@dataclass(frozen=True)
class Extras:
    build: str | None
    assets: list[str]
    stamps: list[Stamp]


class ExtrasError(Exception):
    pass


def load(pyproject: Path = Path("pyproject.toml")) -> Extras:
    data: dict[str, Any] = tomllib.loads(pyproject.read_text()) if pyproject.is_file() else {}
    table = data.get("tool", {}).get("kit", {}).get("release", {})
    build = table.get("build") or None
    assets = table.get("assets", [])
    if build is not None and not isinstance(build, str):
        raise ExtrasError("[tool.kit.release] build: the name of a mise task")
    if not isinstance(assets, list) or not all(isinstance(a, str) for a in assets):
        raise ExtrasError("[tool.kit.release] assets: a list of paths (globs allowed)")
    stamps = []
    for item in table.get("stamp", []):
        if not isinstance(item, dict) or not {"path", "pattern"} <= item.keys():
            raise ExtrasError("[tool.kit.release] stamp: entries need path and pattern")
        try:
            pattern = re.compile(item["pattern"], re.M)
        except re.error as err:
            raise ExtrasError(f"stamp {item['path']}: pattern: {err}") from err
        if pattern.groups != 1:
            raise ExtrasError(f"stamp {item['path']}: the pattern needs one group, the version")
        stamps.append(Stamp(Path(item["path"]), pattern))
    return Extras(build, assets, stamps)


def stamp_problems(stamps: list[Stamp]) -> list[str]:
    """Why a stamp could not be written (missing file, no single match)."""
    problems = []
    for stamp in stamps:
        if not stamp.path.is_file():
            problems.append(f"{stamp.path} (stamped with the version) does not exist")
            continue
        found = len(stamp.pattern.findall(stamp.path.read_text()))
        if found != 1:
            problems.append(f"{stamp.path}: the stamp pattern matches {found} times, not once")
    return problems


def stamped_versions(stamps: list[Stamp]) -> dict[Path, str]:
    """The version each stamped file says now (files the pattern matches once)."""
    out = {}
    for stamp in stamps:
        if stamp.path.is_file():
            found = stamp.pattern.findall(stamp.path.read_text())
            if len(found) == 1:
                out[stamp.path] = found[0]
    return out


def write_stamps(stamps: list[Stamp], version: str) -> None:
    for stamp in stamps:
        text = stamp.path.read_text()
        match = stamp.pattern.search(text)
        if match is None:
            raise ExtrasError(f"{stamp.path}: the stamp pattern does not match")
        stamp.path.write_text(text[: match.start(1)] + version + text[match.end(1) :])


def asset_files(patterns: list[str]) -> list[Path]:
    """The files to attach; each pattern must match at least one file."""
    files: list[Path] = []
    for pattern in patterns:
        found = sorted(p for p in Path().glob(pattern) if p.is_file())
        if not found:
            raise ExtrasError(f"release asset {pattern}: no such file (was it built?)")
        files.extend(p for p in found if p not in files)
    return files


def main(argv: list[str]) -> int:
    if argv not in (["build"], ["files"]):
        print(__doc__, file=sys.stderr)
        return 2
    try:
        extras = load()
        if argv == ["build"]:
            if extras.build:
                print(extras.build)
        else:
            for path in asset_files(extras.assets):
                print(path.as_posix())
    except ExtrasError as err:
        print(f"error: {err}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
