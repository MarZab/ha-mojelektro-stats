"""Release the integration: bump manifest.json's version, commit, tag and push after confirmation.

Usage: release.py [VERSION | patch | minor | major | beta | rc | final] [--dry-run] [--yes]
                  [--branch]

Without an argument it shows the current version. Pre-releases use Home Assistant's style:
1.2.0b1, 1.2.0rc1. A stable version starts a beta or release candidate of the next minor version.
The current version itself can be released while it has no tag: the first release, or a version
set by hand. Only this script should change the version: a bump pushed without its tag is never
released, so the version is shown with whether it has its tag. Files named in pyproject.toml's
[tool.kit.release] stamp (see release_assets.py) get the version in the same commit.

A release is made on the default branch (origin's HEAD, else main), with everything origin has
of it: the release workflow publishes a stable tag on it as the latest release, which HACS
installs. --branch releases from the branch checked out instead (a fix for an older version);
the workflow does not make such a tag the latest. Never from a detached HEAD.
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys

from packaging.version import InvalidVersion, Version
from release_assets import Extras, ExtrasError, load, stamp_problems, stamped_versions, write_stamps


def _manifest() -> Path:
    """custom_components/<DOMAIN>/manifest.json (DOMAIN from mise.toml)."""
    domain = os.environ.get("DOMAIN")
    if domain:
        return Path("custom_components", domain, "manifest.json")
    found = sorted(Path("custom_components").glob("*/manifest.json"))
    if len(found) != 1:
        raise SystemExit("release: run it through mise (DOMAIN is not set)")
    return found[0]


MANIFEST = _manifest()
NAME = json.loads(MANIFEST.read_text())["name"]
KINDS = ("patch", "minor", "major", "beta", "rc", "final")


class ReleaseError(Exception):
    pass


def next_version(current: str, kind: str, *, released: bool = True) -> str:
    """The version after `current` for a kind, or `kind` itself when it is a version.

    While `current` is not released (no tag yet), it may be released as it is.
    """
    now = Version(current)
    base = f"{now.major}.{now.minor}.{now.micro}"
    if kind not in KINDS:
        try:
            wanted = Version(kind)
        except InvalidVersion as err:
            raise ReleaseError(
                f"{kind} is neither a version nor one of {', '.join(KINDS)}"
            ) from err
        if wanted < now or (wanted == now and released):
            raise ReleaseError(f"{kind} is not newer than {current}")
        return str(wanted)
    stage, number = now.pre or (None, 0)
    if kind == "final":
        if stage is None:
            raise ReleaseError(f"{current} is already final")
        return base
    if kind in ("patch", "minor", "major"):
        if stage is not None:
            raise ReleaseError(
                f"{current} is a pre-release: release it with final, or continue with beta or rc"
            )
        if kind == "patch":
            return f"{now.major}.{now.minor}.{now.micro + 1}"
        if kind == "minor":
            return f"{now.major}.{now.minor + 1}.0"
        return f"{now.major + 1}.0.0"
    letter = "b" if kind == "beta" else "rc"
    if stage is None:
        return f"{now.major}.{now.minor + 1}.0{letter}1"
    if stage == letter:
        return f"{base}{letter}{number + 1}"
    if letter == "rc":
        return f"{base}rc1"
    raise ReleaseError(f"{current} is a release candidate: continue with rc or final")


def version_notes(
    current: str, version: str | None, *, released: bool, changelog: str = ""
) -> list[str]:
    """What to say about `current` before releasing `version` (None: only showing the version).

    A version set without this script (manifest.json edited and pushed) has no tag: GitHub never
    released it, as the release workflow starts on the tag.
    """
    if released:
        return [] if version else [f"{NAME} {current} (released: tag v{current})"]
    if version is None:
        state = f"{NAME} {current}: not released, there is no tag v{current}"
        if has_section(changelog, current):
            return [state, f"release it with: mise run release -- {current}"]
        # its changes were moved on to a newer section: release that version instead
        newer = [v for v in sections(changelog) if Version(v) > Version(current)]
        hint = f"mise run release -- {newer[0]}" if newer else "a newer version"
        return [state, f"CHANGELOG.md has no '## {current}' section: skip it with {hint}"]
    if version != current:
        return [f"warning: {current} has no tag and is skipped: it is never released"]
    return []


def sections(changelog: str) -> list[str]:
    """The versions CHANGELOG.md has sections for, newest first as written."""
    found = []
    for heading in re.findall(r"^## (\S+)\s*$", changelog, re.M):
        try:
            found.append(str(Version(heading)))
        except InvalidVersion:
            continue  # such as "Unreleased"
    return found


def has_section(changelog: str, version: str) -> bool:
    return bool(re.search(rf"^## {re.escape(version)}\s*$", changelog, re.M))


def git(*args: str) -> str:
    return subprocess.run(["git", *args], check=True, capture_output=True, text=True).stdout.strip()


def check_tree(tag: str, extras: Extras | None = None) -> list[str]:
    problems = []
    for stamp in extras.stamps if extras else []:
        if not git("ls-files", stamp.path.as_posix()):
            problems.append(f"{stamp.path} (stamped with the version) is not in git")
    problems += stamp_problems(extras.stamps) if extras else []
    if git("status", "--porcelain"):
        problems.append("the working tree has uncommitted changes")
    if git("tag", "--list", tag):
        problems.append(f"tag {tag} already exists")
    try:  # before anything changes: a push that fails later would leave a commit and a tag
        git("ls-remote", "--heads", "origin")
    except subprocess.CalledProcessError:
        problems.append("origin cannot be reached (git remote add origin <url>?)")
    return problems


def default_branch() -> str:
    """origin's default branch (refs/remotes/origin/HEAD, set by git clone), else main."""
    try:
        ref = git("symbolic-ref", "--quiet", "--short", "refs/remotes/origin/HEAD")
    except subprocess.CalledProcessError:
        return "main"
    return ref.removeprefix("origin/") or "main"


def check_branch(branch: str, *, any_branch: bool = False) -> list[str]:
    """Why the checked-out branch cannot be released: not the default one (unless any_branch),
    a detached HEAD, or origin has commits of it that are not here."""
    if branch == "HEAD":
        return ["HEAD is detached: check out the branch to release"]
    problems = []
    default = default_branch()
    if branch != default and not any_branch:
        problems.append(
            f"on {branch}, not {default}: release from {default} "
            f"(or pass --branch to release {branch}; it is not made the latest release)"
        )
    try:
        found = git("ls-remote", "origin", f"refs/heads/{branch}")
    except subprocess.CalledProcessError:
        return problems  # check_tree says origin cannot be reached
    if found:  # origin has the branch (otherwise the push creates it)
        remote = found.split()[0]
        here = subprocess.run(
            ["git", "merge-base", "--is-ancestor", remote, "HEAD"], capture_output=True, check=False
        )
        if here.returncode != 0:
            problems.append(f"origin's {branch} has commits this {branch} does not: git pull first")
    return problems


def publish(version: str, tag: str, branch: str, extras: Extras | None = None) -> None:
    """Commit the version (if it changed), tag it and push both at once; undo all on failure."""
    head = git("rev-parse", "HEAD")
    try:
        if json.loads(MANIFEST.read_text())["version"] != version:
            write_version(version)
        write_stamps(extras.stamps if extras else [], version)
        if git("status", "--porcelain"):
            git("commit", "--quiet", "-am", f"Release {tag}")
        git("tag", "--annotate", tag, "--message", f"{NAME} {version}")
        git("push", "--quiet", "--atomic", "origin", branch, tag)
    except subprocess.CalledProcessError:
        if git("tag", "--list", tag):
            git("tag", "--delete", tag)
        git("reset", "--quiet", "--hard", head)  # the tree was clean: only the release commit goes
        raise


def write_version(version: str) -> None:
    text = MANIFEST.read_text()
    MANIFEST.write_text(re.sub(r'"version": "[^"]*"', f'"version": "{version}"', text))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("target", nargs="?")
    parser.add_argument("--dry-run", action="store_true", help="show the plan, change nothing")
    parser.add_argument("--yes", action="store_true", help="do not ask before releasing")
    parser.add_argument(
        "--branch",
        action="store_true",
        help="release from the branch checked out, not the default branch",
    )
    args = parser.parse_args()
    current = json.loads(MANIFEST.read_text())["version"]
    released = bool(git("tag", "--list", f"v{current}"))
    try:
        extras = load()
    except ExtrasError as err:
        print(f"error: pyproject.toml: {err}", file=sys.stderr)
        return 1
    if args.target is None:
        changelog = Path("CHANGELOG.md").read_text()
        print("\n".join(version_notes(current, None, released=released, changelog=changelog)))
        for path, says in stamped_versions(extras.stamps).items():
            if says != current:
                print(f"warning: {path} says {says}, not {current} (edited by hand?)")
        return 0
    try:
        version = next_version(current, args.target, released=released)
    except ReleaseError as err:
        print(f"error: {err}", file=sys.stderr)
        return 1
    tag = f"v{version}"
    branch = git("rev-parse", "--abbrev-ref", "HEAD")
    channel = "pre-release" if Version(version).is_prerelease else "full release (latest)"
    if version == current:
        print(f"{version}: tag {tag} (manifest.json already says {version})")
    else:
        print(f"{current} -> {version}: manifest.json, commit 'Release {tag}', tag {tag}")
    for stamp in extras.stamps:
        print(f"{stamp.path}: the version written as {version}, in the same commit")
    print(f"push {branch} and {tag} to origin; GitHub publishes a {channel}")
    for note in version_notes(current, version, released=released):
        print(note)
    if not has_section(Path("CHANGELOG.md").read_text(), version):
        print(f"warning: CHANGELOG.md has no '## {version}' section")
    if problems := check_tree(tag, extras) + check_branch(branch, any_branch=args.branch):
        print("\n".join(f"cannot release: {p}" for p in problems), file=sys.stderr)
        return 1
    if args.dry_run:
        return 0
    if not args.yes and (not sys.stdin.isatty() or input("Release? [y/N] ").strip().lower() != "y"):
        print("nothing changed")
        return 1
    try:
        publish(version, tag, branch, extras)
    except subprocess.CalledProcessError as err:
        print(f"error: {' '.join(err.cmd)} failed: {err.stderr.strip()}", file=sys.stderr)
        print("nothing changed", file=sys.stderr)
        return 1
    print(f"released {tag}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
