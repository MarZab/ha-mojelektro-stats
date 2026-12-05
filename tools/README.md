# Tools

`tools/kit/` is the kit's: `mise run kit:update` rewrites it, and `tests/kit/test_kit.py`
fails when a file there was edited here. Everything else in `tools/` is this component's own and
kit updates leave it alone.

## This component's tasks

This component's tasks are files in `tools/tasks/`, next to the kit's in `tools/kit/`: mise
registers both folders (`mise.toml`), each executable file is a task and its folder the prefix
(`tools/tasks/e2e/mobile` is `e2e:mobile`). mise leaves `.py` out of a name only when no
other task has that name: a `test.py` here stays `test.py` when the repository this one is
checked out in has a `test` task, so the kit's tasks have no extension. Write them in
Python with this shebang, so they work on Linux, macOS and Windows alike (mise reads the shebang
on Windows), and make them executable (`chmod +x`):

```python
#!/usr/bin/env -S uv run --no-project --quiet python
# MISE description="End-to-end checks in the dev Home Assistant"
"""What the task does, in more words than its description (at most 60 characters)."""
```

`# MISE depends=["dev:install"]` runs other tasks first. Arguments after `--` reach the script
(`sys.argv[1:]`); tasks run from the repository root. The kit's helpers are in
`tools/kit/scripts/` (`sys.path.insert(0, "tools/kit/scripts")`):

- `devenv.py`: `prepare()` (the dev Home Assistant's settings: `HA_VERSION`, the compose files,
  `DEV_COMPOSE_EXTRA` adding overlays for one run, a first configuration), `compose("up", "-d")`,
  `playwright(script, *args)` (a script with Playwright, the version `dev:panel` uses), `url()`;
- `devha.py`: `from devha import DevHA`, the dev Home Assistant's client: login as dev/dev,
  REST, WebSocket, config, options and subentry flows, uploads; `DevHA(user="user")` logs in as
  the non-admin user/user;
- `kit.py`: `run(*command)` (fails on an error, finds `npm.cmd` and the like on Windows),
  `npm_ready()`.

```python
import sys

sys.path.insert(0, "tools/kit/scripts")
import devenv
from devha import DevHA

devenv.prepare()
devenv.compose("up", "-d")
ha = DevHA()
```

A task that needs packages of its own says so in its shebang
(`#!/usr/bin/env -S uv run --no-project --quiet --with <package> python`), or runs in the test
group (`uv run --group test python`). A module several tasks share is a `.py` file there with
no shebang and no execute bit: mise does not take it for a task (`from _common import ...`).
A component from before file tasks turns each entry of its `tools/tasks.toml` into a file here
(its `run` script becomes the file, its description and depends `#MISE` lines) and removes
`tools/tasks.toml`: mise no longer reads it. Keep no `.toml` files in `tools/kit/` or
`tools/tasks/`: newer mise reads every `.toml` in a task folder as task definitions.

Checks of the component's own (a second test suite, a linter) are tasks named `check:<name>`;
`mise run check` and CI run them after the kit's.

## The dev Home Assistant

Read from here when present (see `tools/kit/scripts/devenv.py`):

- `dev-configuration.yaml`: the dev Home Assistant's first `configuration.yaml` (set
  `homeassistant: country:` in it, or Settings shows a repair);
- `dev_env.py`: its `prepare()` runs first in every dev task (e.g. to generate sample data);
- `dev-flow.json`: answers for the config flow `mise run dev:install` goes through, a list with one
  object per form step (fields with a default need no answer); with config subentries
  `{"config": [...steps], "subentries": {"<type>": [[...steps], ...]}}` (missing ones are added);
- `compose.yaml`: added to `tools/kit/compose.yaml` (extra volumes, ports; paths relative to the
  repository root).

`mise.toml` may set `DEV_TZ` (its time zone, default UTC) and `DEV_HA_VERSION` (another Home
Assistant than the tests run on). The dev Home Assistant's own files (its config, screenshots)
are in `.dev/`, not in git.
