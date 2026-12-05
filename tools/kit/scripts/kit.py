"""The kit's tasks: each file task in tools/kit/ (tools/kit/dev/up is dev:up) calls
`kit.main(["dev:up", *args])`, in Python so they run the same on Linux, macOS and Windows. Only
the standard library: it runs before any install.

A component's own task (a file in tools/tasks/) uses the same helpers (`from kit import run`,
and `devenv` for the dev Home Assistant).
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tomllib
from typing import Any
from urllib.request import urlopen

sys.path.insert(0, str(Path(__file__).parent))

SCRIPTS = Path("tools/kit/scripts")
COPIER_VERSION = "9.19.1"
ZIZMOR_VERSION = "1.33.1"
NPM_QUIET = ["--no-audit", "--no-fund", "--loglevel=error"]

type Task = Callable[[list[str]], int]
TASKS: dict[str, Task] = {}


class TaskError(Exception):
    """A task cannot go on: its message is printed, the exit code is 1."""


def task(name: str) -> Callable[[Task], Task]:
    def register(func: Task) -> Task:
        TASKS[name] = func
        return func

    return register


def run(*command: str | Path, env: dict[str, str] | None = None, cwd: Path | None = None) -> None:
    """Run a command (found on PATH, also npm.cmd and the like on Windows); fail on non-zero."""
    args = [str(part) for part in command]
    found = shutil.which(args[0])
    if found:
        args[0] = found
    result = subprocess.run(args, env={**os.environ, **(env or {})}, cwd=cwd, check=False)
    if result.returncode:
        raise SystemExit(result.returncode)


def script(name: str, *args: str) -> None:
    """One of the kit's scripts, with tools/kit/scripts importable (devha, ...)."""
    old = os.environ.get("PYTHONPATH")
    path = os.pathsep.join([str(SCRIPTS.resolve()), *([old] if old else [])])
    run(sys.executable, SCRIPTS / name, *args, env={"PYTHONPATH": path})


def has_frontend() -> bool:
    """The frontend build (the panel or cards)."""
    return Path("package.json").is_file()


def domain() -> str:
    value = os.environ.get("DOMAIN")
    if not value:
        raise TaskError("DOMAIN is not set: run tasks with mise (mise.toml sets it)")
    return value


# --- Python ---------------------------------------------------------------------------------


@task("lint")
def lint(args: list[str]) -> int:
    """ruff check and format check, and zizmor on the workflows (offline, no GitHub token)."""
    run("uv", "run", "ruff", "check", ".", *args)
    run("uv", "run", "ruff", "format", "--check", ".")
    run(
        "uvx",
        f"zizmor=={ZIZMOR_VERSION}",
        "--offline",
        "--quiet",
        "--min-severity",
        "low",
        "--persona",
        "regular",
        ".github/workflows",
    )
    return 0


@task("format")
def format_(args: list[str]) -> int:
    # formatted first: ruff check fails on what only the formatter fixes (a long line)
    run("uv", "run", "ruff", "format", ".", *args)
    run("uv", "run", "ruff", "check", "--fix", ".")
    run("uv", "run", "ruff", "format", ".", *args)
    return 0


@task("type")
def type_(args: list[str]) -> int:
    run("uv", "run", "--exact", "--group", "test", "mypy", *args)
    return 0


@task("test")
def test(args: list[str]) -> int:
    """pytest (the integration's tests load the built frontend; --exact drops packages the lock no
    longer has, so an old pytest plugin does not load)."""
    if has_frontend():
        frontend_build([])
    run("uv", "run", "--exact", "--group", "test", "pytest", *args)
    return 0


@task("check")
def check(args: list[str]) -> int:
    """What CI runs (after lint and type, its mise dependencies): the frontend's types and build,
    pytest with coverage, the frontend's tests, then the component's own check:<name> tasks."""
    if has_frontend():
        frontend_type([])
        frontend_build([])
    run("uv", "run", "--exact", "--group", "test", "pytest", "--cov", "--cov-report=term-missing")
    if has_frontend():
        frontend_test([])
    for name in own_checks():
        run("mise", "run", name)
    return 0


def own_checks() -> list[str]:
    listed = subprocess.run(
        [shutil.which("mise") or "mise", "tasks", "ls", "--json"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    names = [str(item.get("name", "")) for item in json.loads(listed)]
    return sorted(name for name in names if name.startswith("check:"))


@task("clean")
def clean(args: list[str]) -> int:
    for name in (".pytest_cache", ".mypy_cache", ".ruff_cache", "htmlcov", "node_modules"):
        shutil.rmtree(name, ignore_errors=True)
    Path(".coverage").unlink(missing_ok=True)
    return 0


@task("hassfest")
def hassfest(args: list[str]) -> int:
    """hassfest of the latest Home Assistant on PyPI (as CI: the manifest may use keys newer than
    the tests' version; PyPI, not GitHub tags, which come before a release can be installed), or
    HASSFEST_VERSION. The core checkout and its venv are cached in .cache/hassfest/."""
    version = os.environ.get("HASSFEST_VERSION") or newest_home_assistant()
    repo = Path.cwd()
    cache = repo / ".cache" / "hassfest"
    core, venv = cache / f"core-{version}", cache / f"venv-{version}"
    if not core.is_dir():
        partial = cache / f"core-{version}.tmp"
        shutil.rmtree(partial, ignore_errors=True)
        run(
            "git",
            "clone",
            "--quiet",
            "--depth",
            "1",
            "--branch",
            version,
            "https://github.com/home-assistant/core.git",
            partial,
        )
        partial.rename(core)
    python = venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    if not (venv / ".complete").is_file():
        # .complete marks a finished install: a failed one is made again on the next run
        shutil.rmtree(venv, ignore_errors=True)
        run("uv", "venv", "--quiet", "--python", "3.14", venv)
        packages = [f"homeassistant=={version}", "infrared_protocols", "pipdeptree", "tqdm"]
        if (core / "packages" / "hassfest").is_dir():  # a package of its own since 2026.11
            packages.append(str(core / "packages" / "hassfest"))
        run("uv", "pip", "install", "--quiet", "--python", python, *packages)
        (venv / ".complete").touch()
    bins = [python.parent, repo / ".venv" / ("Scripts" if os.name == "nt" else "bin")]
    path = os.pathsep.join([*map(str, bins), os.environ.get("PATH", "")])
    integration = repo / "custom_components" / domain()
    run(
        python,
        "-m",
        "script.hassfest",
        "--action",
        "validate",
        "--integration-path",
        integration,
        *args,
        env={"PATH": path},
        cwd=core,
    )
    return 0


def newest_home_assistant() -> str:
    with urlopen("https://pypi.org/pypi/homeassistant/json", timeout=60) as response:
        return str(json.load(response)["info"]["version"])


# --- the frontend ---------------------------------------------------------------------------


def npm_lock_stale(package: Path, lock: Path) -> bool:
    """package-lock.json is not what package.json asks for: its root entry has other
    dependencies (kit:update adds dependencies to package.json only). The files, not their
    times: a checkout or a copy changes those."""
    wanted = json.loads(package.read_text(encoding="utf-8"))
    locked = json.loads(lock.read_text(encoding="utf-8")).get("packages", {}).get("", {})
    return any(
        (wanted.get(group) or {}) != (locked.get(group) or {})
        for group in ("dependencies", "devDependencies", "optionalDependencies", "peerDependencies")
    )


def in_ci() -> bool:
    """CI is set (GitHub Actions and most CI services set CI=true)."""
    return os.environ.get("CI", "").lower() not in ("", "0", "false")


def npm_ready() -> bool:
    """node_modules as package-lock.json says (npm ci). On a dev machine npm install instead when
    there is no package-lock.json yet or it is behind package.json; it writes package-lock.json
    (commit it). In CI the lock is used as committed: npm ci, and a failure when it does not
    match package.json, so CI and releases never build with dependencies that are not committed.
    Returns whether package-lock.json changed."""
    lock, installed = Path("package-lock.json"), Path("node_modules/.package-lock.json")
    before = lock.read_bytes() if lock.is_file() else None
    stale = before is None or npm_lock_stale(Path("package.json"), lock)
    if stale and in_ci():
        if before is None:
            raise TaskError(
                "no package-lock.json: run `mise run frontend:build` on your machine and commit "
                "package-lock.json"
            )
        raise TaskError(
            "package-lock.json does not match package.json (CI installs only what is committed): "
            "run `mise run frontend:build` on your machine and commit package-lock.json"
        )
    if stale:
        run("npm", "install", *NPM_QUIET)
    elif not installed.is_file() or lock.stat().st_mtime > installed.stat().st_mtime:
        # not installed, or before the lock changed (a pull, a checkout); npm ci leaves
        # node_modules newer, so the next task in the same run does not install again
        run("npm", "ci", *NPM_QUIET)
    changed = (lock.read_bytes() if lock.is_file() else None) != before
    if changed:
        print("package-lock.json changed (npm install): commit it", file=sys.stderr)
    return changed


@task("frontend:build")
def frontend_build(args: list[str]) -> int:
    """Vite builds frontend/src/*.ts into custom_components/<domain>/frontend; without a
    TypeScript entry yet (plain JS pages not ported) frontend/public is copied as it is."""
    out = Path("custom_components") / domain() / "frontend"
    entries = [p for p in Path("frontend/src").glob("*.ts") if not p.name.endswith(".d.ts")]
    if not entries:
        shutil.rmtree(out, ignore_errors=True)
        out.mkdir(parents=True)
        if Path("frontend/public").is_dir():
            shutil.copytree("frontend/public", out, dirs_exist_ok=True)
        print(f"no frontend/src/*.ts entries: copied frontend/public to {out}")
        return 0
    npm_ready()
    run("npx", "vite", "build", *args)
    return 0


@task("frontend:test")
def frontend_test(args: list[str]) -> int:
    npm_ready()
    run("npx", "vitest", "run", *args)
    return 0


@task("frontend:type")
def frontend_type(args: list[str]) -> int:
    npm_ready()
    run("npx", "tsc", "-p", "tsconfig.json", *args)
    return 0


# --- the dev Home Assistant -----------------------------------------------------------------


def dev() -> Any:
    """devenv.py, next to this file with the dev feature (the dev Home Assistant)."""
    try:
        import devenv  # only with the dev feature
    except ImportError:
        raise TaskError("needs the dev feature (kit.toml)") from None
    return devenv


def compose_task(*fixed: str) -> Task:
    def compose(args: list[str]) -> int:
        devenv = dev()
        devenv.prepare()
        if fixed[0] == "logs" and not args:
            args = ["-f"]  # follow it, unless asked for something else (--tail 300)
        devenv.compose(*fixed, *args)
        return 0

    return compose


TASKS["dev:up"] = compose_task("up", "-d")
TASKS["dev:down"] = compose_task("down")
TASKS["dev:logs"] = compose_task("logs", "homeassistant")
TASKS["dev:pull"] = compose_task("pull")
TASKS["dev:restart"] = compose_task("restart", "homeassistant")


@task("dev:token")
def dev_token(args: list[str]) -> int:
    """A token for the dev Home Assistant (onboards it as dev/dev; --user user: user/user)."""
    script("dev_token.py", dev().url(), *args)
    return 0


@task("dev:screenshot")
def dev_screenshot(args: list[str]) -> int:
    """<path> [out.png] [--dark --width W --height H --full --click CSS] [--user user]"""
    devenv = dev()
    devenv.prepare()
    devenv.playwright(SCRIPTS / "screenshot.py", *args)
    return 0


@task("dev:panel")
def dev_panel(args: list[str]) -> int:
    """[<panel path> <element>] [--user user]: open the panel headless in light, dark and phone,
    screenshots in .dev/screenshots/ (.dev/screenshots/<user>/); fails when an element the panel
    uses is not loaded."""
    user, rest = "dev", []
    items = iter(args)
    for arg in items:
        if arg == "--user":
            user = next(items, user)
        else:
            rest.append(arg)
    path = rest[0] if rest else os.environ.get("PANEL_PATH", domain())
    element = rest[1] if len(rest) > 1 else os.environ.get("PANEL_ELEMENT")
    element = element or f"{domain().replace('_', '-')}-panel"
    devenv = dev()
    devenv.prepare()
    subprocess.run(
        [sys.executable, str(SCRIPTS / "dev_token.py"), devenv.url(), "--user", user],
        check=True,
        stdout=subprocess.DEVNULL,
        env={**os.environ, **devenv.pythonpath()},
    )
    devenv.playwright(
        SCRIPTS / "panel_check.py",
        devenv.url(),
        path,
        element,
        ".dev/screenshots",
        f"custom_components/{domain()}/frontend",
        "--user",
        user,
    )
    return 0


@task("dev:card")
def dev_card(args: list[str]) -> int:
    """[--user user]: put the integration's cards (their stub configurations) on a dashboard of
    the dev Home Assistant (/dev-cards, saved there), screenshots in light and dark in
    .dev/screenshots/cards/; fails when a card is not in the card picker or does not render."""
    user = args[args.index("--user") + 1] if "--user" in args else "dev"
    devenv = dev()
    devenv.prepare()
    subprocess.run(
        [sys.executable, str(SCRIPTS / "dev_token.py"), devenv.url(), "--user", user],
        check=True,
        stdout=subprocess.DEVNULL,
        env={**os.environ, **devenv.pythonpath()},
    )
    devenv.playwright(
        SCRIPTS / "card_check.py",
        devenv.url(),
        domain().replace("_", "-"),
        ".dev/screenshots/cards",
        "--user",
        user,
    )
    return 0


@task("dev:install")
def install(args: list[str]) -> int:
    """The integration into the dev Home Assistant (its dependency dev:up started it): build
    the frontend, restart, add it through the config flow. Only this repository's dev Home
    Assistant: hosts get the integration through their own tooling."""
    devenv = dev()
    devenv.prepare()
    if has_frontend():
        frontend_build([])
    devenv.compose("restart", "homeassistant", capture=True)
    script("dev_install.py", devenv.url(), domain(), *args)
    return 0


# --- the template ---------------------------------------------------------------------------


# What in a component's own code uses each feature (a feature still used is not removed).
def _kit_import(*modules: str) -> str:
    """An import of one of these _kit modules (`from ._kit.sqlite import`, `from ._kit import
    sqlite`), not a mention in a comment."""
    names = "|".join(modules)
    return rf"(from|import)\s+\S*_kit(\.({names})\b|\s+import\s+({names})\b)"


FEATURE_USES = {
    "panel": _kit_import("panel"),
    "websocket": _kit_import("websocket"),
    "actions": _kit_import("services"),
    "database": _kit_import("database", "sqlite", "backup"),
    "grants": _kit_import("access"),
    "assist": _kit_import("llm"),
    "entities": _kit_import("entity", "renames"),
    "http": _kit_import("http"),
    "connection": _kit_import("connection", "coordinator"),
    "cards": _kit_import("cards", "frontend") + r"|from\s+\S*kit/kit-card",
    "dev": r"(from|import)\s+(devha|devenv)\b",
    "next_ha": r"(?!)",
}


def kit_paths(lock_text: str) -> set[str]:
    """The component paths of the kit files a .kit-lock.json lists."""
    files = json.loads(lock_text).get("files", {}) if lock_text else {}
    return {path.replace("{domain}", domain()) for path in files}


def own_files() -> list[Path]:
    """The component's own code, where it may use a kit feature."""
    kit = (
        kit_paths(Path(".kit-lock.json").read_text()) if Path(".kit-lock.json").is_file() else set()
    )
    found = []
    for folder, pattern in (
        (Path("custom_components"), "**/*.py"),
        (Path("tests"), "**/*.py"),
        (Path("frontend/src"), "**/*.ts"),
        (Path("frontend/test"), "**/*.ts"),
        (Path("tools"), "**/*.py"),
        (Path("tools"), "**/*.toml"),
    ):
        for path in folder.glob(pattern) if folder.is_dir() else []:
            if path.as_posix() not in kit and "node_modules" not in path.parts:
                found.append(path)
    return found


def features_wanted() -> tuple[list[str], list[str]] | None:
    """kit.toml's features, and the ones the kit has now (.copier-answers.yml); None without
    kit.toml."""
    if not Path("kit.toml").is_file():
        return None
    wanted = tomllib.loads(Path("kit.toml").read_text(encoding="utf-8")).get("features", [])
    wanted = sorted(set(wanted))
    unknown = sorted(set(wanted) - set(FEATURE_USES))
    if unknown:
        raise TaskError(f"unknown features in kit.toml: {unknown} (see FEATURE_USES)")
    answers = Path(".copier-answers.yml").read_text(encoding="utf-8")
    now = [f for f in FEATURE_USES if f == "panel" and "\npanel: true" in answers]
    block = answers.split("\nfeatures:", 1)[1] if "\nfeatures:" in answers else ""
    for line in block.splitlines()[1:]:
        if not line.startswith("- "):
            break
        now.append(line[2:].strip())
    return sorted(wanted), sorted(now)


def still_used(features: list[str]) -> dict[str, list[str]]:
    used: dict[str, list[str]] = {}
    files = own_files()
    for feature in features:
        pattern = re.compile(FEATURE_USES[feature])
        hits = [
            path.as_posix()
            for path in files
            if pattern.search(path.read_text(encoding="utf-8", errors="replace"))
        ]
        if feature == "panel":
            hits += [p.as_posix() for p in Path("frontend/src").glob("*.ts")]
        if hits:
            used[feature] = sorted(set(hits))
    return used


@task("kit:update")
def kit_update(args: list[str]) -> int:
    """copier update from the newest template release (or --vcs-ref main / a tag), adding the
    features kit.toml lists (features are never removed); needs a clean
    working tree, conflicts are left as markers (or .rej files). Afterwards it warns about kit
    files of features the component's own code does not use. copier runs in its own throwaway
    environment: the same version everywhere, none of its dependencies near Home Assistant's
    pins."""
    dirty = subprocess.run(
        ["git", "status", "--porcelain"], check=True, capture_output=True, text=True
    ).stdout
    if dirty.strip():
        raise TaskError("commit or stash your changes first (copier merges into a clean tree)")
    data: list[str] = []
    chosen: list[str] | None = None
    if (features := features_wanted()) is not None:
        wanted, now = features
        kept = sorted(set(now) - set(wanted))
        if kept:
            print(f"kept {', '.join(kept)}: features are not removed (see the warning below)")
        chosen = sorted(set(wanted) | set(now))
        kit_features = [f for f in chosen if f != "panel"]
        data = ["-d", f"features={json.dumps(kit_features)}", "-d", f"panel={'panel' in chosen}"]
    old_lock = Path(".kit-lock.json").read_text() if Path(".kit-lock.json").is_file() else ""
    package = Path("package.json")
    old_package = package.read_bytes() if package.is_file() else None
    run("uvx", f"copier=={COPIER_VERSION}", "update", "--skip-answered", *data, *args)
    if package.is_file() and package.read_bytes() != old_package:
        # the kit's package.json may name new dependencies: the lock follows, or `npm ci` fails
        if shutil.which("npm"):
            npm_ready()
        else:
            print(
                "warning: package.json changed: run `mise run frontend:build` (it updates "
                "package-lock.json) and commit package-lock.json",
                file=sys.stderr,
            )
    if chosen is not None and features and chosen != features[0]:
        # kit.toml (the component's own, copier leaves it) lists what the component now has
        text = Path("kit.toml").read_text(encoding="utf-8")
        line = f"features = {json.dumps(chosen)}"
        Path("kit.toml").write_text(
            re.sub(r"^features = .*$", line, text, count=1, flags=re.M), encoding="utf-8"
        )
    kit = kit_paths(old_lock) | kit_paths(Path(".kit-lock.json").read_text())
    status = subprocess.run(
        ["git", "status", "--porcelain", "--no-renames"], check=True, capture_output=True, text=True
    ).stdout.splitlines()
    for line in status:
        path = line[3:].strip('"')
        if line[:2].strip() == "D" and path not in kit:
            subprocess.run(["git", "checkout", "--", path], check=True)
            print(f"kept {path} (the component's own; copier removed it)")
    settings_after_update()
    for feature, files in unused_features().items():
        print(
            f"warning: the component does not use the {feature} feature's kit files "
            f"({', '.join(files)}); delete them by hand if it never will",
            file=sys.stderr,
        )
    print()
    run("git", "status", "--short")
    return 0


def settings_after_update() -> None:
    """manifest.json and hacs.json are the component's (copier writes them once): add what the
    kit's files now need there (dependencies, hacs.json's zip release), key by key, and warn
    about what it cannot add (tests/kit/test_kit.py fails on it too)."""
    import kitlock  # next to this file

    for change in kitlock.complete_settings(Path.cwd(), domain()):
        print(change)
    for problem in kitlock.setting_problems(Path.cwd(), domain()):
        print(f"warning: {problem}", file=sys.stderr)


def unused_features() -> dict[str, list[str]]:
    """Features whose kit files are here but no code of the component's own imports them (the
    dev and next_ha features are used through their tasks and workflow)."""
    import kitlock  # next to this file

    lock = kitlock.Lock.load(Path.cwd(), domain())
    by_feature = {
        feature: sorted(p for p in paths if Path(p).is_file() and "test" not in Path(p).parts[0])
        for feature, paths in lock.by_feature().items()
        if feature in FEATURE_USES and feature not in ("dev", "next_ha")
    }
    by_feature = {feature: paths for feature, paths in by_feature.items() if paths}
    used = still_used(sorted(by_feature))
    return {f: files for f, files in sorted(by_feature.items()) if f not in used}


@task("kit:status")
def kit_status(args: list[str]) -> int:
    script("kit_status.py", *args)
    return 0


@task("kit:ha")
def kit_ha(args: list[str]) -> int:
    """<version>|stable|beta|minimum [--min <version>] [--trial]"""
    script("ha_upgrade.py", *args)
    return 0


@task("release")
def release(args: list[str]) -> int:
    """VERSION|patch|minor|major|beta|rc|final [--dry-run] [--yes] [--branch]"""
    run("uv", "run", "python", SCRIPTS / "release.py", *args)
    return 0


def main(argv: Sequence[str]) -> int:
    if not argv or argv[0] not in TASKS:
        print(f"usage: kit.py <{'|'.join(sorted(TASKS))}> [args...]", file=sys.stderr)
        return 2
    try:
        return TASKS[argv[0]](list(argv[1:]))
    except TaskError as err:
        print(f"{argv[0]}: {err}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
