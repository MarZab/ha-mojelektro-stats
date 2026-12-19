"""Release the integration the way kit.toml's `release` says (as kit:update last wrote the kit's
files for it, .copier-answers.yml): through a pull request or directly. A component with
release = "none" has no release task.

Usage: release.py                    show the version and whether it is released
       release.py VERSION|patch|minor|major|beta|rc|final [--dry-run] [--yes] [--branch]
       release.py --tag              CI, after a merge (kit.py release:tag): tag the version

`mise run release patch` (no `--` needed) writes the version into manifest.json (and the files
pyproject.toml's [tool.kit.release] stamps) and commits it with CHANGELOG.md, which must have the
`## X.Y.Z` section (an edit not yet committed is taken into the release commit). Then, by
kit.toml's `release`:

- "github-pr": the commit goes on a new branch release-X.Y.Z off the default branch, which is
  pushed, and the link for its pull request is printed. Merging it releases: the kit's
  release-on-merge.yaml tags vX.Y.Z (kit.py release:tag) and calls release.yaml with the
  tag. Nothing is pushed to the default branch or tagged here.
- "github": the commit goes on the default branch, is tagged vX.Y.Z, and both are pushed at
  once; the pushed tag starts release.yaml, which publishes the GitHub release.
- "tag": as "github", but nothing publishes: the tag is the release.
- "none": the component is not released, and has no release task.

Either way it starts from the default branch as origin has it. --branch releases a fix for an
older version directly from the branch checked out (not the default one); release.yaml publishes
that tag without making it the latest. Never from a detached HEAD.

Pre-releases use Home Assistant's style: 1.2.0b1, 1.2.0rc1. A stable version starts a beta or
release candidate of the next minor version. The current version itself can be released while
it has no tag (the first release, or a version set by hand).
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
    """What to say about `current` before releasing `version` (None: only showing the version)."""
    if released:
        return [] if version else [f"{NAME} {current} (released: tag v{current})"]
    if version is None:
        state = f"{NAME} {current}: not released, there is no tag v{current}"
        if has_section(changelog, current):
            return [state, f"release it with: mise run release {current}"]
        # its changes were moved on to a newer section: release that version instead
        newer = [v for v in sections(changelog) if Version(v) > Version(current)]
        hint = f"mise run release {newer[0]}" if newer else "a newer version"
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


# A fresh CI checkout configures no git identity, and an annotated tag needs a tagger.
TAGGER = (
    "-c",
    "user.name=github-actions[bot]",
    "-c",
    "user.email=41898282+github-actions[bot]@users.noreply.github.com",
)


_origin: dict[str, str] | None = None
_origin_asked = False


def origin_refs() -> dict[str, str] | None:
    """origin's branches and tags, {ref: commit}; None when it cannot be reached. Asked once a
    run: every connection to origin may ask for a key or a password, so the checks share one,
    and the push is the only other."""
    global _origin, _origin_asked
    if not _origin_asked:
        _origin_asked = True
        try:
            lines = git("ls-remote", "--heads", "--tags", "origin").splitlines()
        except subprocess.CalledProcessError:
            _origin = None
        else:
            _origin = {ref: sha for sha, ref in (line.split(maxsplit=1) for line in lines)}
    return _origin


def tagged(tag: str) -> bool:
    """Whether the tag exists here or on origin (origin unreachable: here only)."""
    if git("tag", "--list", tag):
        return True
    return f"refs/tags/{tag}" in (origin_refs() or {})


def release_branch(version: str) -> str:
    return f"release-{version}"


def dirty(allowed: tuple[str, ...] = ()) -> list[str]:
    """Paths with uncommitted changes, except the allowed ones."""
    status = subprocess.run(
        ["git", "status", "--porcelain"], check=True, capture_output=True, text=True
    ).stdout  # not git(): stripping would cut the first line's status column
    paths = [line[3:] for line in status.splitlines()]
    return [p for p in paths if p not in allowed]


def check_tree(
    tag: str, extras: Extras | None = None, *, allowed: tuple[str, ...] = ()
) -> list[str]:
    problems = []
    for stamp in extras.stamps if extras else []:
        if not git("ls-files", stamp.path.as_posix()):
            problems.append(f"{stamp.path} (stamped with the version) is not in git")
    problems += stamp_problems(extras.stamps) if extras else []
    if dirty(allowed):
        problems.append("the working tree has uncommitted changes")
    if git("tag", "--list", tag):
        problems.append(f"tag {tag} already exists")
    # before anything changes: a push that fails later would leave a commit behind
    refs = origin_refs()
    if refs is None:
        problems.append("origin cannot be reached (git remote add origin <url>?)")
    elif f"refs/tags/{tag}" in refs:
        problems.append(f"origin already has tag {tag}")
    return problems


def default_branch() -> str:
    """origin's default branch (refs/remotes/origin/HEAD, set by git clone), else main."""
    try:
        ref = git("symbolic-ref", "--quiet", "--short", "refs/remotes/origin/HEAD")
    except subprocess.CalledProcessError:
        return "main"
    return ref.removeprefix("origin/") or "main"


def check_branch(branch: str, *, other_branch: bool = False) -> list[str]:
    """Why the checked-out branch cannot be released from: a detached HEAD; the default branch
    with --branch, another one without it; or origin has commits of it that are not here."""
    if branch == "HEAD":
        return ["HEAD is detached: check out the branch to release"]
    problems = []
    default = default_branch()
    if branch != default and not other_branch:
        problems.append(
            f"on {branch}, not {default}: release from {default} "
            f"(or pass --branch to release {branch}; it is not made the latest release)"
        )
    if branch == default and other_branch:
        problems.append(f"--branch is for another branch than {default}: drop it")
    remote = (origin_refs() or {}).get(f"refs/heads/{branch}")
    # None: origin cannot be reached (check_tree says so), or the push creates the branch
    if remote:
        here = subprocess.run(
            ["git", "merge-base", "--is-ancestor", remote, "HEAD"], capture_output=True, check=False
        )
        if here.returncode != 0:
            problems.append(f"origin's {branch} has commits this {branch} does not: git pull first")
    return problems


def check_new_branch(name: str) -> list[str]:
    problems = []
    if git("branch", "--list", name):
        problems.append(f"branch {name} already exists here (git branch -D {name}?)")
    if f"refs/heads/{name}" in (origin_refs() or {}):  # unreachable: check_tree says so
        problems.append(f"origin already has branch {name}: is its pull request open?")
    return problems


MODES = ("none", "tag", "github", "github-pr")


def settings() -> str:
    """How the component releases, as the kit's files were last written for it: `release` in
    .copier-answers.yml, which only kit:update changes. Not kit.toml: a setting changed there
    takes effect with the update that writes its files (release-on-merge.yaml for "github-pr").
    Answers from before the setting: "github"."""
    path = Path(".copier-answers.yml")
    found = re.search(r"^release:\s*(\S+)\s*$", path.read_text(), re.M) if path.is_file() else None
    mode = found.group(1).strip("'\"") if found else "github"
    if mode not in MODES:
        raise ReleaseError(
            f"release: {mode} in .copier-answers.yml is not one of {', '.join(MODES)}"
        )
    return mode


def pull_request_url(base: str, branch: str) -> str | None:
    """GitHub's page that opens a pull request of `branch` into `base`, for a GitHub origin."""
    try:
        url = git("remote", "get-url", "origin")
    except subprocess.CalledProcessError:
        return None
    found = re.match(
        r"^(?:git@github\.com:|https://github\.com/|ssh://git@github\.com/)"
        r"([^/]+/[^/]+?)(?:\.git)?/?$",
        url,
    )
    return (
        f"https://github.com/{found.group(1)}/compare/{base}...{branch}?expand=1" if found else None
    )


def write_release(version: str, extras: Extras | None) -> list[str]:
    """Write the version into manifest.json and the stamps; the paths to commit."""
    if json.loads(MANIFEST.read_text())["version"] != version:
        write_version(version)
    stamps = extras.stamps if extras else []
    write_stamps(stamps, version)
    return [MANIFEST.as_posix(), *(s.path.as_posix() for s in stamps), "CHANGELOG.md"]


def open_release(version: str, tag: str, base: str, extras: Extras | None = None) -> bool:
    """Branch release-X.Y.Z off `base` with the release commit, and push it. Returns whether the
    push went through (the branch and commit stay when it did not). Undone before the push."""
    name = release_branch(version)
    git("switch", "--quiet", "--create", name)
    try:
        paths = write_release(version, extras)
        git("add", "--", *paths)
        git("commit", "--quiet", "-m", f"Release {tag}")
    except subprocess.CalledProcessError:
        git("checkout", "--quiet", "--", MANIFEST.as_posix())
        for stamp in extras.stamps if extras else []:
            git("checkout", "--quiet", "--", stamp.path.as_posix())
        git("switch", "--quiet", base)  # carries an uncommitted CHANGELOG.md edit back
        git("branch", "--quiet", "-D", name)
        raise
    try:
        git("push", "--quiet", "--set-upstream", "origin", name)
    except subprocess.CalledProcessError:
        return False
    return True


def publish_direct(version: str, tag: str, branch: str, extras: Extras | None = None) -> None:
    """Directly: commit the version and CHANGELOG.md (if they changed) on `branch`, tag it and
    push both at once. On failure all is undone, and an uncommitted CHANGELOG.md edit is kept."""
    head = git("rev-parse", "HEAD")
    written: list[str] = []
    try:
        written = write_release(version, extras)
        if git("status", "--porcelain"):
            git("add", "--", *written)
            git("commit", "--quiet", "-m", f"Release {tag}")
        git("tag", "--annotate", tag, "--message", f"{NAME} {version}")
        git("push", "--quiet", "--atomic", "origin", branch, tag)
    except subprocess.CalledProcessError:
        if git("tag", "--list", tag):
            git("tag", "--delete", tag)
        git("reset", "--quiet", head)  # the release commit goes; its changes stay in the tree
        restore = [p for p in written if p != "CHANGELOG.md"]  # the version, not the notes
        if restore:
            git("checkout", "--quiet", "--", *restore)
        raise


def release_commit(tag: str) -> bool:
    """Whether the commits since the previous version tag (all of them without one) hold the
    release task's commit, `Release vX.Y.Z` (as a squash merge names it too, with ` (#12)`)."""
    try:
        previous = git("describe", "--tags", "--abbrev=0", "--match", "v[0-9]*", "HEAD")
    except subprocess.CalledProcessError:
        previous = ""
    subjects = git("log", "--format=%s", f"{previous}..HEAD" if previous else "HEAD")
    wanted = re.compile(rf"{re.escape(f'Release {tag}')}( \(#\d+\))?")
    return any(wanted.fullmatch(subject) for subject in subjects.splitlines())


def tag_merged() -> tuple[str, bool]:
    """--tag (CI, on the default branch after a merge): tag manifest.json's version on HEAD, here
    only (the workflow's push job makes the same tag and pushes it: the only job with a token
    that can write). Only
    what the release task made is tagged: the tag is new, CHANGELOG.md has the version's
    section, and the push brought the commit `Release vX.Y.Z`. A new component's first push
    and a version set by hand tag nothing. Returns the tag and whether it was created."""
    version = json.loads(MANIFEST.read_text())["version"]
    tag = f"v{version}"
    if tagged(tag):
        print(f"{tag} already exists: nothing to release")
        return tag, False
    if not has_section(Path("CHANGELOG.md").read_text(), version):
        print(f"CHANGELOG.md has no '## {version}' section: {tag} is not released")
        return tag, False
    if not release_commit(tag):
        print(
            f"no commit 'Release {tag}' since the last release: {tag} is not released "
            "(`mise run release` makes it)"
        )
        return tag, False
    git(*TAGGER, "tag", "--annotate", tag, "--message", f"{NAME} {version}")
    print(f"tagged {tag}")
    return tag, True


def write_version(version: str) -> None:
    text = MANIFEST.read_text()
    MANIFEST.write_text(re.sub(r'"version": "[^"]*"', f'"version": "{version}"', text))


def main() -> int:
    # Without a terminal (CI, an agent) stdout is buffered and stderr is not: a refusal would be
    # printed before the plan it refuses.
    sys.stdout.reconfigure(line_buffering=True)  # type: ignore[union-attr]
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("target", nargs="?")
    parser.add_argument("--dry-run", action="store_true", help="show the plan, change nothing")
    parser.add_argument("--yes", action="store_true", help="do not ask before releasing")
    parser.add_argument(
        "--branch",
        action="store_true",
        help="release a fix directly from the branch checked out (not the default one)",
    )
    parser.add_argument(
        "--tag", action="store_true", help="CI after a merge: tag the version when it is new"
    )
    args = parser.parse_args()
    if args.tag:
        try:
            tag, created = tag_merged()
        except subprocess.CalledProcessError as err:
            print(f"error: {' '.join(err.cmd)} failed: {err.stderr.strip()}", file=sys.stderr)
            return 1
        if output := os.environ.get("GITHUB_OUTPUT"):
            with open(output, "a") as file:
                file.write(f"tag={tag}\ncreated={'true' if created else 'false'}\n")
                if created:
                    file.write(f"message={NAME} {tag[1:]}\n")
        return 0
    try:
        mode = settings()
    except ReleaseError as err:
        print(f"error: {err}", file=sys.stderr)
        return 1
    current = json.loads(MANIFEST.read_text())["version"]
    released = bool(git("tag", "--list", f"v{current}"))
    try:
        extras = load()
    except ExtrasError as err:
        print(f"error: pyproject.toml: {err}", file=sys.stderr)
        return 1
    if args.target is None:
        if mode == "none":
            print(f"{NAME} {current} (not released: release is none)")
            return 0
        changelog = Path("CHANGELOG.md").read_text()
        print("\n".join(version_notes(current, None, released=released, changelog=changelog)))
        for path, says in stamped_versions(extras.stamps).items():
            if says != current:
                print(f"warning: {path} says {says}, not {current} (edited by hand?)")
        return 0
    if mode == "none":
        print(
            "error: this component is not released (release is none): set release in kit.toml "
            '("tag", "github" or "github-pr"), then mise run kit:update',
            file=sys.stderr,
        )
        return 1
    try:
        version = next_version(current, args.target, released=released)
    except ReleaseError as err:
        print(f"error: {err}", file=sys.stderr)
        return 1
    tag = f"v{version}"
    branch = git("rev-parse", "--abbrev-ref", "HEAD")
    name = release_branch(version)
    pr = mode == "github-pr" and not args.branch
    github = mode in ("github", "github-pr")  # release.yaml publishes the tag
    if Version(version).is_prerelease:
        channel = "pre-release"
    elif args.branch:
        channel = "release that is not the latest (not the default branch)"
    else:
        channel = "full release (latest)"
    change = (
        f"manifest.json already says {version}"
        if version == current
        else f"{current} -> {version} in manifest.json"
    )
    if pr:
        print("through a pull request (release: github-pr)")
        print(f"branch {name} off {branch}: {change}, CHANGELOG.md, commit 'Release {tag}'")
        print(f"push {name}; merging its pull request publishes a {channel}")
    else:
        if not args.branch:
            print(f"directly (release: {mode})")
        print(f"on {branch}: {change}, CHANGELOG.md, commit 'Release {tag}', tag {tag}")
        published = f"GitHub publishes a {channel}" if github else "the tag is the release"
        print(f"push {branch} and {tag} to origin; {published}")
    for stamp in extras.stamps:
        print(f"{stamp.path}: the version written as {version}, in the same commit")
    for note in version_notes(current, version, released=released):
        print(note)
    problems = check_branch(branch, other_branch=args.branch)
    problems += check_tree(tag, extras, allowed=("CHANGELOG.md",))
    if pr:
        problems += check_new_branch(name)
    if not has_section(Path("CHANGELOG.md").read_text(), version):
        problems.append(
            f"CHANGELOG.md has no '## {version}' section (its text is the release's): "
            "write it, committed or not"
        )
    if problems:
        print("\n".join(f"cannot release: {p}" for p in problems), file=sys.stderr)
        return 1
    if args.dry_run:
        return 0
    if not args.yes and not sys.stdin.isatty():
        print("cannot release: no terminal to confirm at; pass --yes", file=sys.stderr)
        return 1
    if not args.yes and input("Release? [y/N] ").strip().lower() != "y":
        print("nothing changed")
        return 1
    try:
        if not pr:
            publish_direct(version, tag, branch, extras)
            print(f"released {tag}" + (": release.yaml publishes it" if github else ""))
            return 0
        pushed = open_release(version, tag, branch, extras)
    except subprocess.CalledProcessError as err:
        print(f"error: {' '.join(err.cmd)} failed: {err.stderr.strip()}", file=sys.stderr)
        print("nothing changed", file=sys.stderr)
        return 1
    if not pushed:
        print(f"{name} is ready but the push failed: git push --set-upstream origin {name}")
    url = pull_request_url(branch, name)
    print(f"open the pull request{f': {url}' if url else f' of {name} into {branch}'}")
    print(f"merging it releases {tag}; then: git switch {branch} && git pull")
    return 0 if pushed else 1


if __name__ == "__main__":
    sys.exit(main())
