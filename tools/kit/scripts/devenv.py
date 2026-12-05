"""The dev Home Assistant's settings, for the template's dev tasks and a component's own (from a
script in tools/scripts/: `sys.path.insert(0, "tools/kit/scripts")`, then `import devenv`).

    devenv.prepare()            settings below into os.environ, a first configuration.yaml
    devenv.compose("up", "-d")  docker compose on the dev Home Assistant's compose files
    devenv.playwright(script, *args)   a script with Playwright (the version dev:panel uses)
    devenv.need_playwright()    at the top of a browser script: run again with Playwright
    devenv.url()                http://localhost:<DEV_PORT>

prepare() sets:
    HA_VERSION         the Home Assistant the tests run on (uv.lock), or DEV_HA_VERSION
    DEV_COMPOSE_FILES  tools/kit/compose.yaml, then tools/compose.yaml when present, then
                       DEV_COMPOSE_EXTRA (overlays for one run, os.pathsep-separated)
    PYTHONPATH         with tools/kit/scripts (`from devha import DevHA`, the dev HA client)
Read from mise.toml: DOMAIN, DEV_PORT, and optionally DEV_HA_VERSION and DEV_TZ (default UTC).

The component's additions, in tools/ (kept by template updates):
    dev_env.py              its prepare() runs first (e.g. to generate sample data)
    dev-configuration.yaml  the dev HA's first configuration.yaml
    compose.yaml            added to tools/kit/compose.yaml (extra volumes, ports)
Paths in the compose files are relative to the repository root; the dev HA's own files (config,
screenshots) are in .dev/, not in git.
"""

from __future__ import annotations

import importlib.util
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tomllib

sys.path.insert(0, str(Path(__file__).resolve().parent))
import kitlock  # next to this file

SCRIPTS = Path(__file__).resolve().parent
PLAYWRIGHT_VERSION = "1.65.3"


def first_config(domain: str) -> str:
    """The dev Home Assistant's first configuration.yaml: not default_config (some twenty more
    integrations: discovery, cloud, the recorder with history and logbook, energy, mobile app).
    Home Assistant loads its UI, Settings, people, backups and Assist anyway, and the manifest's
    dependencies load themselves."""
    return (
        "# The dev Home Assistant's configuration: no default_config, only what Home Assistant\n"
        "# loads anyway and the integration's manifest dependencies. Add what else you use.\n"
        "homeassistant:\n"
        "  country: US  # without one, Settings shows a repair\n"
        "\n"
        "logger:\n"
        "  default: warning\n"
        "  logs:\n"
        f"    custom_components.{domain}: debug\n"
    )


def url() -> str:
    return f"http://localhost:{os.environ.get('DEV_PORT', '8123')}"


def pythonpath() -> dict[str, str]:
    """PYTHONPATH with tools/kit/scripts first, for a child process."""
    old = os.environ.get("PYTHONPATH")
    return {"PYTHONPATH": os.pathsep.join([str(SCRIPTS), *([old] if old else [])])}


def ha_version() -> str:
    """DEV_HA_VERSION, or the test group's homeassistant in uv.lock (no test install needed)."""
    if version := os.environ.get("DEV_HA_VERSION"):
        return version
    if not Path("uv.lock").is_file():
        subprocess.run([shutil.which("uv") or "uv", "lock", "--quiet"], check=True)
    lock = tomllib.loads(Path("uv.lock").read_text(encoding="utf-8"))
    return next(p["version"] for p in lock["package"] if p["name"] == "homeassistant")


def compose_files() -> list[str]:
    files = ["tools/kit/compose.yaml"]
    if Path("tools/compose.yaml").is_file():
        files.append("tools/compose.yaml")
    extra = os.environ.get("DEV_COMPOSE_EXTRA", "")
    files += [name for name in extra.replace(":", os.pathsep).split(os.pathsep) if name]
    return files


def prepare() -> None:
    """The settings into os.environ (for compose and child processes) and, once, a first
    configuration.yaml (tools/dev-configuration.yaml, or first_config()); Home Assistant keeps
    its own after that."""
    own = Path("tools/dev_env.py")
    if own.is_file():
        spec = importlib.util.spec_from_file_location("dev_env", own)
        if spec is None or spec.loader is None:
            raise SystemExit(f"{own}: cannot load it")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        module.prepare()
    os.environ["HA_VERSION"] = ha_version()
    os.environ["DEV_COMPOSE_FILES"] = os.pathsep.join(compose_files())
    os.environ.update(pythonpath())
    config = Path(".dev/ha-config/configuration.yaml")
    if not config.is_file():
        config.parent.mkdir(parents=True, exist_ok=True)
        own_config = Path("tools/dev-configuration.yaml")
        if own_config.is_file():
            text = own_config.read_text(encoding="utf-8")
            if "default_config:" in text:
                print(
                    "note: tools/dev-configuration.yaml loads default_config (some twenty"
                    " integrations more than the kit's first configuration)",
                    file=sys.stderr,
                )
            if "  country:" not in text:
                print(
                    "note: tools/dev-configuration.yaml sets no homeassistant: country: "
                    "(a repair in Settings)",
                    file=sys.stderr,
                )
            config.write_text(text, encoding="utf-8")
        else:
            domain = os.environ.get("DOMAIN") or kitlock.answers(Path()).get("domain", "")
            config.write_text(first_config(domain), encoding="utf-8")


def compose(*args: str, capture: bool = False) -> str:
    """docker compose on the dev Home Assistant's files, from the repository root (call
    prepare() first); Docker's errors go to the terminal. Fails on an error."""
    files = os.environ.get("DEV_COMPOSE_FILES") or os.pathsep.join(compose_files())
    command = [shutil.which("docker") or "docker", "compose", "--project-directory", "."]
    command += [arg for name in files.split(os.pathsep) if name for arg in ("-f", name)]
    out = subprocess.run(
        [*command, *args], check=False, stdout=subprocess.PIPE if capture else None, text=True
    )
    if out.returncode:
        raise SystemExit(out.returncode)
    return out.stdout or ""


def playwright(script: str | Path, *args: str) -> None:
    """Run `script` with Python and Playwright in a throwaway environment (not a dev
    dependency). The first run downloads Chromium into Playwright's cache; CHROMIUM=<path> skips
    that (the script then launches that browser itself)."""
    python = [
        shutil.which("uv") or "uv",
        "run",
        "--quiet",
        "--no-project",
        "--with",
        f"playwright=={PLAYWRIGHT_VERSION}",
        "python",
    ]
    env = {**os.environ, **pythonpath()}
    if not os.environ.get("CHROMIUM"):
        subprocess.run(
            [*python, "-m", "playwright", "install", "chromium"],
            check=True,
            stdout=subprocess.DEVNULL,
            env=env,
        )
    result = subprocess.run([*python, str(script), *args], check=False, env=env)
    if result.returncode:
        raise SystemExit(result.returncode)


def need_playwright() -> None:
    """At the top of a component's browser script (its task runs it with plain Python): when
    Playwright is not importable, run the same script again with it, and exit with its code."""
    if importlib.util.find_spec("playwright") is not None:
        return
    prepare()
    playwright(sys.argv[0], *sys.argv[1:])
    raise SystemExit(0)
