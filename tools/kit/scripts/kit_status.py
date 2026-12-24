"""The kit version this component follows: its version, the newest release, the
kit files edited here, and files added to the kit's folders.

Usage: kit_status.py   (through `mise run kit:status`; standard library only)
"""

from __future__ import annotations

import os
from pathlib import Path
import re
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).parent))
import kitlock  # next to this file

# The kit's releases: the Home Assistant release they are for (v2026.12.0), and a fourth number
# for kit changes before the next one (v2026.12.0.1).
TAG = re.compile(r"^v(\d+)\.(\d+)\.(\d+)(?:\.(\d+))?$")
# A component updated to a commit (kit:update -- --vcs-ref <commit> or main): copier records it
# as git describe does, the release before it and how many commits after (v2026.12.0-3-g5cbcc88).
AFTER = re.compile(r"^(?P<tag>v[\d.]+)-(?P<ahead>\d+)-g(?P<commit>[0-9a-f]+)$")


def version(tag: str) -> tuple[int, ...]:
    found = TAG.match(tag)
    assert found
    return tuple(int(n or 0) for n in found.groups())


def newest_line(current: str, newest: str) -> str:
    """What the newest release means for the version this component follows."""
    after = AFTER.match(current)
    if after and TAG.match(after["tag"]):
        base, ahead = after["tag"], int(after["ahead"])
        if version(newest) > version(base):
            return f"newest     {newest}: mise run kit:update"
        return (
            f"newest     {newest}; this is {ahead} kit commit{'s' * (ahead != 1)} after "
            f"{base} ({after['commit']}): update with mise run kit:update -- --vcs-ref main "
            "(or a commit) until a newer release"
        )
    if not TAG.match(current):
        return (
            f"newest     {newest}; {current} is not a release: "
            f"mise run kit:update -- --vcs-ref {newest}"
        )
    if version(newest) > version(current):
        return f"newest     {newest}: mise run kit:update"
    return f"newest     {newest} (up to date)"


def remote(src: str) -> str:
    """copier's gh:owner/repo as a git URL; paths and URLs as they are."""
    return f"https://github.com/{src[3:]}.git" if src.startswith("gh:") else src


def newest_tag(src: str) -> str | None:
    r = subprocess.run(
        ["git", "ls-remote", "--tags", "--refs", remote(src)],
        capture_output=True,
        text=True,
        timeout=60,
    )
    if r.returncode != 0:
        return None
    tags = [line.rsplit("/", 1)[-1] for line in r.stdout.splitlines()]
    released = [t for t in tags if TAG.match(t)]
    return max(released, key=version, default=None)


def main() -> int:
    root = Path.cwd()
    values = kitlock.answers(root)
    domain = os.environ.get("DOMAIN") or values.get("domain", "")
    lock, have = kitlock.Lock.load(root, domain), kitlock.features(root)
    current, src = values.get("_commit", "?"), values.get("_src_path", "?")
    print(f"kit        {src}")
    print(f"version    {current}")
    newest = newest_tag(src)
    if newest is None:
        print("newest     unknown (no release tags, or the kit cannot be reached)")
    else:
        print(newest_line(current, newest))
    changed = kitlock.edited(root, lock, have)
    missing = [name for name in changed if name.endswith(" (missing)")]
    edits = [name for name in changed if name not in missing]
    if edits:
        # as tests/kit/test_kit.py: an edit warns (a kit change tried here first)
        print("warning: edited here (make the change in the kit; an update keeps the edit):")
        print("\n".join(f"  {name}" for name in edits))
    if missing:
        print(
            "missing (the kit test fails; restore them from git: git checkout <commit> -- <file>):"
        )
        print("\n".join(f"  {name}" for name in missing))
    if not changed:
        print("kit files unchanged")
    extra = kitlock.added(root, lock, have)
    if extra:
        print("added to the kit's folders (move them out, e.g. to tools/):")
        print("\n".join(f"  {name}" for name in extra))
    return 1 if missing or extra else 0


if __name__ == "__main__":
    sys.exit(main())
