"""The kit's lock, .kit-lock.json (the template writes it; standard library only):

    {
      "files": {"custom_components/{domain}/_kit/access.py": "<sha256, first 16 hex>", ...},
      "needs": {"grants": ["custom_components/{domain}/_kit/access.py", ...], "panel": [...]},
      "starters": ["custom_components/{domain}/sensor.py", "frontend/src/{domain_dash}-cards.ts"]
    }

`starters` are the component's own first files, which copier writes once (a feature added
later does not get them). `files` are the template's files a component may not edit; a file
listed under `needs` is there only with that feature (under two: with both). The kit's folders
are the `kit` and `_kit` folders of those files: a component adds no files of its own there.
Used by tests/kit/test_kit.py, `mise run kit:status` and `mise run kit:update`; so are the
settings the kit's files need in the component's manifest.json and hacs.json (at the end).
"""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import re
from typing import Any

LOCK = ".kit-lock.json"
IGNORED = {
    "__pycache__",
    ".DS_Store",
    ".ruff_cache",
    ".mypy_cache",
    ".pytest_cache",
    "node_modules",
}


def digest(path: Path) -> str:
    """sha256 of the file, its first 16 hex digits. In a text file (no NUL byte in its first
    8000, as git decides) CRLF counts as LF: a Windows checkout with core.autocrlf=true hashes as
    the template's LF files do (.gitattributes asks for LF anyway)."""
    data = path.read_bytes()
    if b"\0" not in data[:8000]:
        data = data.replace(b"\r\n", b"\n")
    return hashlib.sha256(data).hexdigest()[:16]


def same(file: Path, sha: str) -> bool:
    """Whether the file is the kit's: its digest is the lock's, or one of them (a workflow the
    kit writes differently with and without a frontend has both, joined by "|"). "*" is a file
    the kit writes for the component's features (tools/kit/AGENTS.md): any content."""
    return sha == "*" or digest(file) in sha.split("|")


# answer lists whose items are switches, and the prefix each item gets
LISTS = {"features": "", "ci_github_steps": "", "ci_checks": "ci_", "ci_weekly": "weekly_"}
# answers from before the settings: every check of the kit
CHECKS_BEFORE = ("ci_check", "ci_oldest_ha", "ci_hassfest", "weekly_stable", "weekly_beta")


def answers(root: Path) -> dict[str, str]:
    """The top-level `key: value` lines of .copier-answers.yml (all this needs of YAML), each
    item of its features and ci_github_steps lists as `<item>: true`, and of its ci_checks and
    ci_weekly lists as `ci_<item>` and `weekly_<item>` (- as _), copier.yml's computed names."""
    out: dict[str, str] = {}
    in_list: str | None = None
    for line in (root / ".copier-answers.yml").read_text(encoding="utf-8").splitlines():
        if in_list is not None and line.startswith("- "):
            item = line[2:].strip().strip("'\"")
            out[f"{in_list}{item}".replace("-", "_")] = "true"
            continue
        in_list = None
        if m := re.match(r"^([\w-]+):\s*(.*?)\s*$", line):
            out[m.group(1)] = m.group(2).strip("'\"")
            in_list = LISTS.get(m.group(1))
    return out


def features(root: Path) -> set[str]:
    """The features the component's kit was written for (the panel answer is one of them),
    `frontend` (the frontend build) with the panel or cards, `websocket` with the panel (its
    starter command is one), and `variants` (the shared variant cache) with imaging or video.
    And the repository's switches (copier.yml's computed ones): `releases`, and with GitHub CI
    (`ci_github`; answers from before the setting have it) `github_release` and `release_pr`
    from `release`, and its steps (hacs, codeql, ...). Answers from before the settings:
    HACS."""
    given = answers(root)
    have = {name for name, value in given.items() if value.lower() == "true"}
    if "ci_checks" not in given:
        have.update(CHECKS_BEFORE)
    release = given.get("release", "github")  # answers from before the setting: GitHub releases
    if release != "none":
        have.add("releases")  # the release tasks
    if given.get("ci_github", "true").lower() == "true":
        have.add("ci_github")
        if "ci_github_steps" not in given:
            have.add("hacs")  # answers from before the settings: always on GitHub, with HACS
        if release in ("github", "github-pr"):
            have.add("github_release")
        if release == "github-pr":
            have.add("release_pr")
    else:
        have -= {"hacs", "codeql", "dependabot", "dependency_review", "scorecard", "windows"}
    if have & {"panel", "cards"}:
        have.add("frontend")
    if "panel" in have:
        have.add("websocket")
    if have & {"imaging", "video"}:
        have.add("variants")
    return have


@dataclass(frozen=True)
class Lock:
    files: dict[str, str]
    needs: dict[str, list[str]]
    domain: str
    starters: tuple[str, ...] = ()

    @classmethod
    def load(cls, root: Path, domain: str) -> Lock:
        data = json.loads((root / LOCK).read_text(encoding="utf-8"))
        return cls(
            data.get("files", {}), data.get("needs", {}), domain, tuple(data.get("starters", ()))
        )

    def starter_paths(self) -> set[str]:
        """The component's paths of the starter files."""
        dash = self.domain.replace("_", "-")
        return {
            entry.replace("{domain}", self.domain).replace("{domain_dash}", dash)
            for entry in self.starters
        }

    def path(self, entry: str) -> str:
        return entry.replace("{domain}", self.domain)

    def wanted(self, entry: str, have: set[str]) -> bool:
        return all(feature in have for feature, paths in self.needs.items() if entry in paths)

    def kit_files(self, have: set[str], *, on: bool = True) -> dict[str, str]:
        """The component's paths of the kit files it has (on=False: the ones it has not), with
        their digests."""
        return {
            self.path(entry): sha
            for entry, sha in self.files.items()
            if self.wanted(entry, have) is on
        }

    def folders(self, have: set[str]) -> set[str]:
        """The kit's folders the component has: the first `kit` or `_kit` folder of each file."""
        found = set()
        for path in self.kit_files(have):
            parts = path.split("/")
            for i, part in enumerate(parts[:-1]):
                if part in ("kit", "_kit"):
                    found.add("/".join(parts[: i + 1]))
                    break
        return found

    def by_feature(self) -> dict[str, list[str]]:
        return {f: [self.path(p) for p in paths] for f, paths in self.needs.items()}


def in_kit_folder(path: str) -> bool:
    """Whether a path is in one of the kit's folders (tools/kit/, tests/kit/, the _kit ones):
    the only places a kit update removes files. Elsewhere (.github/workflows/, vite.config.ts)
    a kit file the settings no longer choose stays, for the component to delete."""
    return bool({"kit", "_kit"} & set(path.split("/")[:-1]))


def edited(root: Path, lock: Lock, have: set[str]) -> list[str]:
    """Kit files that differ here, or are missing."""
    out = []
    for path, sha in sorted(lock.kit_files(have).items()):
        file = root / path
        if not file.is_file():
            out.append(f"{path} (missing)")
        elif not same(file, sha):
            out.append(path)
    return out


def added(root: Path, lock: Lock, have: set[str]) -> list[str]:
    """Files in the kit's folders that are not the template's."""
    known = {lock.path(entry) for entry in lock.files}
    out = []
    for folder in sorted(lock.folders(have)):
        for file in sorted((root / folder).rglob("*")):
            rel = file.relative_to(root).as_posix()
            if file.is_file() and not set(file.parts) & IGNORED and rel not in known:
                out.append(rel)
    return out


# --- the component's settings the kit's files need ----------------------------------------
# copier writes manifest.json and hacs.json once: a feature added later (cards, http, the panel)
# needs these in them. The kit tests (tests/kit/test_kit.py) name what is missing, kit:update
# adds it, key by key, leaving the rest of the files alone.

# What Home Assistant sets up before the integration, for each kit module the component has.
DEPENDENCIES = {
    "frontend.py": ("frontend", "http"),
    "panel.py": ("frontend", "http", "panel_custom", "websocket_api"),
    "http.py": ("http",),
    "websocket.py": ("websocket_api",),  # commands without a panel: nothing else brings it
    "video.py": ("ffmpeg",),  # the ffmpeg half runs Home Assistant's ffmpeg integration binary
}


def _kit_module(root: Path, domain: str, name: str) -> bool:
    return (root / "custom_components" / domain / "_kit" / name).is_file()


def needed_dependencies(root: Path, domain: str) -> list[str]:
    return sorted(
        {
            dep
            for name, deps in DEPENDENCIES.items()
            if _kit_module(root, domain, name)
            for dep in deps
        }
    )


def hacs_needs(root: Path, domain: str) -> dict[str, object]:
    """hacs.json with a frontend: the built files are not in git, so HACS installs the release's
    zip (release_zip.py writes <domain>.zip) and hides the default branch, which has none. Only
    with the hacs step ([ci.github] steps): otherwise there is no hacs.json. And only when a
    GitHub release publishes that zip (release = github or github-pr)."""
    if not _kit_module(root, domain, "frontend.py"):
        return {}
    if (root / ".copier-answers.yml").is_file():
        have = features(root)
        if "hacs" not in have:
            return {}
        if "github_release" not in have:
            # release = tag or none: nothing builds or publishes the zip, and a hacs.json that
            # asks for one would leave HACS with nothing to install
            return {}
    return {"zip_release": True, "filename": f"{domain}.zip", "hide_default_branch": True}


# What the kit tests require of hacs.json (hide_default_branch is only added).
HACS_REQUIRED = ("zip_release", "filename")


def _read_json(path: Path) -> dict[str, Any]:
    data = json.loads(path.read_text(encoding="utf-8"))
    return data if isinstance(data, dict) else {}


def setting_problems(root: Path, domain: str) -> list[str]:
    """What manifest.json and hacs.json lack for the kit files here, each saying what to add."""
    problems = []
    manifest = root / "custom_components" / domain / "manifest.json"
    if manifest.is_file():
        have = _read_json(manifest).get("dependencies", [])
        missing = [dep for dep in needed_dependencies(root, domain) if dep not in have]
        if missing:
            problems.append(
                f"custom_components/{domain}/manifest.json: add {missing} to dependencies "
                "(the kit's modules here need them set up first)"
            )
    wanted = {key: value for key, value in hacs_needs(root, domain).items() if key in HACS_REQUIRED}
    if wanted:
        hacs = root / "hacs.json"
        text = ", ".join(f"{json.dumps(key)}: {json.dumps(v)}" for key, v in wanted.items())
        if not hacs.is_file():
            problems.append(
                f"add hacs.json with {text}: with a frontend HACS must install the release zip "
                "(the built files are not in git)"
            )
        else:
            have = _read_json(hacs)
            wrong = {key: v for key, v in wanted.items() if have.get(key) != v}
            if wrong:
                text = ", ".join(f"{json.dumps(key)}: {json.dumps(v)}" for key, v in wrong.items())
                problems.append(
                    f"hacs.json: add {text}: with a frontend HACS must install the release zip "
                    "(the built files are not in git, users would get no frontend)"
                )
    return problems


def _write_json(path: Path, data: dict[str, Any]) -> None:
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def complete_settings(root: Path, domain: str) -> list[str]:
    """Add what manifest.json and hacs.json lack for the kit files here (setting_problems): the
    dependencies, and hacs.json's zip release keys that are not there. A key the component set
    to something else is left alone (setting_problems still names it). Returns what changed."""
    changes = []
    manifest = root / "custom_components" / domain / "manifest.json"
    if manifest.is_file():
        data = _read_json(manifest)
        have = data.get("dependencies", [])
        missing = [dep for dep in needed_dependencies(root, domain) if dep not in have]
        if missing and isinstance(have, list):
            new_key = "dependencies" not in data
            data["dependencies"] = sorted({*have, *missing})
            if new_key:  # hassfest's order: domain, name, then the rest sorted
                first = [key for key in ("domain", "name") if key in data]
                rest = sorted(key for key in data if key not in first)
                data = {key: data[key] for key in [*first, *rest]}
            _write_json(manifest, data)
            changes.append(
                f"custom_components/{domain}/manifest.json: added {missing} to dependencies"
            )
    hacs = root / "hacs.json"
    wanted = hacs_needs(root, domain)
    if wanted and hacs.is_file():
        data = _read_json(hacs)
        added = {key: value for key, value in wanted.items() if key not in data}
        if added:
            _write_json(hacs, data | added)
            changes.append(f"hacs.json: added {', '.join(added)} (HACS installs the release zip)")
    return changes
