# Agent instructions from ha-integration-kit

<!-- Generated from the kit's documentation (docs/ in ha-integration-kit, tools/docs.py):
     `mise run kit:update` rewrites this file. -->

This repository is a Home Assistant custom integration made from ha-integration-kit. This
file is the kit's and `mise run kit:update` rewrites it. The integration's own
instructions are in `AGENTS.md` at the root, and they win when the two disagree.

It holds the rules of the kit's features this component has (`kit.toml` lists them), and only
what the code does not say by itself. The kit's source is in the repository: each module in
`custom_components/<domain>/_kit/`, `frontend/src/kit/` and `tools/kit/scripts/` starts with what
it does and how to call it, and `tests/kit/` shows each in use. Read the module before using it.

Documentation, with every rule below explained: https://marzab.github.io/ha-integration-kit/ (all of it in one file:
https://marzab.github.io/ha-integration-kit/llms-full.txt).

## Commands

Every command is a mise task (`mise tasks` lists the ones this component has); arguments
after `--` go to the task.

```bash
mise run check            # Lint, types and tests with coverage
mise run ci:check         # CI: lint, types and tests (mise run check)
mise run ci:hassfest      # CI: Home Assistant's hassfest (mise run hassfest)
mise run ci:oldest-ha     # CI: the tests on the oldest Home Assistant supported
mise run clean            # Remove caches and coverage files
mise run dev:down         # Stop the dev Home Assistant
mise run dev:install      # Load the integration in the dev Home Assistant and add it
mise run dev:logs         # The Home Assistant log (follows it without arguments)
mise run dev:pull         # Pull the Home Assistant image the tests run on
mise run dev:restart      # Restart the dev Home Assistant to pick up edits
mise run dev:screenshot   # Screenshot a page of the dev HA in Chromium (dev:up)
mise run dev:token        # Print a token for the dev HA (onboards it as dev/dev)
mise run dev:up           # Start the dev Home Assistant (port DEV_PORT, default 8123)
mise run format           # Apply ruff fixes and formatting
mise run hassfest         # Validate with hassfest of the HA the tests run on
mise run kit:ha           # Move tests and dev HA to another Home Assistant
mise run kit:lock         # Lock with the versions Home Assistant fixes (--upgrade)
mise run kit:status       # Kit version, newest release, edited kit files
mise run kit:update       # Pull ha-integration-kit's changes (copier update)
mise run lint             # ruff check and format check, workflow audit
mise run release          # Show the version, or release VERSION
mise run setup            # Install the dev tools; test installs the rest on first use
mise run test             # Run the tests (extra arguments go to pytest)
mise run type             # mypy --strict on the integration
mise run weekly:beta      # Weekly: tests and hassfest on the newest HA beta
mise run weekly:stable    # Weekly: tests and hassfest on the newest HA release
```

## Start a component

- mise installs Python, uv and, with a frontend (a panel or cards), node, at the versions the
  kit pins.
- An existing integration adopts the kit with `copier copy --overwrite -d starter=false`: its code,
  manifest, translations, README, CHANGELOG, `hacs.json` and `ruff.toml` are kept.
- Settings are changed in `kit.toml` (features, release, CI), with `mise run kit:ha` (Home
  Assistant versions), in `manifest.json` (links, type) and in `mise.toml` (`DEV_PORT`).
- `repository` in `kit.toml` is used when the component is made; changing it later does not
  rewrite `manifest.json`.
- `mise run kit:update` needs a clean working tree and leaves conflicts as markers or `.rej` files.
  When it fails midway it puts the tree back as it was.
- The update removes files only in the kit's folders (`tools/kit/`, `tests/kit/`, `_kit/`). A file
  elsewhere that `kit.toml` no longer chooses, such as a workflow, stays with a warning.
- With a frontend, when the kit's `package.json` names new dependencies, the update runs
  `npm install` and says that `package-lock.json` changed.
- `manifest.json` and `hacs.json` are the component's. The update only adds the manifest
  `dependencies` a kit module needs (`DEPENDENCIES` in `tools/kit/scripts/kitlock.py`).
- With a frontend, the `hacs` step and a GitHub release, the update adds `zip_release` and
  `filename` to `hacs.json`: the built files are not in git, so HACS installs the release zip.
- A kit test fails while one of those `manifest.json` or `hacs.json` keys is missing.

More: https://marzab.github.io/ha-integration-kit/start/

## Features

- `kit.toml` lists the kit's features the component has.
- A kit file of a feature the component does not have, such as `_kit/access.py` without `grants`,
  comes by adding the feature to `kit.toml` and running `mise run kit:update`.
- `panel` and `cards` share the frontend build: `frontend/`, `package.json`, `vite.config.ts` and
  the `frontend:*` tasks. The first of them brings it.
- A feature added later gets its kit files, not the starter's example code (`.kit-lock.json` lists
  the starter files).
- An update changes none of the component's starter code (under `custom_components/`, `frontend/`
  and `tests/`) and puts back none that was deleted.
- An update never takes a feature away: one taken out of `kit.toml` is put back, with a note.
- An update notes the features that none of the component's code uses yet.
- A kit test fails when `kit.toml` and the kit's files disagree.

More: https://marzab.github.io/ha-integration-kit/features/

## Who owns what

- The integration uses the kit's shared code, listed on the kit's pages, instead of code of its
  own.
- The kit's files: `tools/kit/`, `custom_components/<domain>/_kit/`, `tests/kit/`, the kit's
  workflows in `.github/workflows/`, and their hashes in `.kit-lock.json`.
- With a frontend (a panel or cards), the kit's files also include `frontend/src/kit/`,
  `frontend/test/kit/`, `vite.config.ts` and `tsconfig.json`.
- A kit file is not changed in the component: the change goes into ha-integration-kit, then
  `mise run kit:update` brings it.
- `tests/kit/test_kit.py` warns about an edited kit file, fails on a missing one, and fails on a
  file of the component's own in a `kit` or `_kit` folder.
- The component's own workflows sit next to the kit's in `.github/workflows/`, under other names.
- `mise.toml`, `pyproject.toml`, `.gitignore` and `.gitattributes` are the kit's, merged on update;
  small additions are fine (a `test` requirement, a `DEV_PORT`, `DEV_TZ` or `PANEL_PATH`).
- `[[tool.mypy.overrides]]` with `ignore_errors = true` lists modules from before the kit that are
  not typed yet. A module comes off the list once it passes, and no new code goes in one.
- `ruff.toml` is the component's: it extends the kit's rules (`tools/kit/.ruff.toml`) and adds its
  own, each with a reason.
- `kit.toml` is the component's: the [features](features.md) it uses and the repository settings
  (`repository`, `release`, `[ci]`, `[ci.github]`).
- Everything else is the integration's own: its code, manifest, translations, `quality_scale.yaml`,
  `tests/*.py`, its own files in `frontend/`, README, CHANGELOG, `hacs.json`, the rest of `tools/`.
- `.copier-answers.yml` records the kit version and the answers. Only `mise run kit:update` changes
  it; it is not edited by hand.

More: https://marzab.github.io/ha-integration-kit/ownership/

## A database

- `_kit/database.py` (`DatabaseAccess`: executor, one call at a time), `sqlite.py`
  (`open_database`: versions, upgrades), `rows.py` (tables as Python), `backup.py` (writes wait during a backup).
- The file is `data_folder(hass, DOMAIN) / "<name>.db"` (`remove.py`: `.storage/<domain>/`), also
  listed in `kept`. Other records go there too; what can be made again goes into `.cache/<domain>/`.
- Never name a Store just `<domain>`: its file would be where the folder goes.
- Files kept elsewhere move in `async_setup_entry`, before the database opens: rename the whole
  folder, stop with a `ConfigEntryError` when it is a link, both places have files or the rename
  fails, then raise the entry's version. It needs the flow's `VERSION` raised and an
  `async_migrate_entry` that returns True for the old one and leaves it. The old folder is missing
  only when `iterdir()` raises `FileNotFoundError`, not when `exists()` is False. With more than one
  entry, check and rename under one lock.
- A new component has `database.py` (one example table, the store, `database_path`), `backup.py`,
  the open and close in `__init__.py`, `kept` on removal and the file's facts in diagnostics.
- A feature added later brings none of that: write `backup.py` yourself (no test asks for it):
  `async_pre_backup, async_post_backup = hold_writes_during_backup(DOMAIN, lambda e:
  e.runtime_data.access)`.
- Every database call goes through `DatabaseAccess.run` (reads) or `.write`, never in the event
  loop. Never use the connection around it, such as with `hass.async_add_executor_job`: two threads
  on one connection get each other's rows. Slow work beside the database does not go into `run`.
- The connection is autocommit: a write of several statements runs `BEGIN`/`COMMIT` in one call.
  `writing()` holds the write lock across several `run` calls; it opens no transaction.
- Bump the schema version for every change older code would misread (a changed or added column);
  a new table or index needs none, as the schema runs on every open.
- A test opens the previous format, and `upgrade_differences(tmp_path, SCHEMA_VERSION, *tables)`
  stays `[]`.
- A `time` column takes timezone-aware datetimes only (a naive one raises `TypeError`), also in
  `Q` values; a `day` column loads as a `date`.
- Values go into `Q(...)`, `eq(...)` and `one_of(...)` as parameters, never into the SQL text.
- `SchemaTooNew` (a database from a newer release) is a plain `sqlite3.DatabaseError`: catch it and
  raise a translated error.
- After `close`, calls raise `DatabaseClosed`, which needs `exceptions.database_closed` in
  `translations/en.json` (a kit test asks for it).
- Upgrade copies (`<name>.schema<old>.<time>.db`) stay until someone deletes them: they are the way
  back from an upgrade.
- A backup waits at most 30 s (`HOLD_WAIT`) for a running write, then copies without the hold.
- Keep the rollback journal, not WAL: the backup relies on the whole database being in one file.
- Files the integration writes itself: a temp file in the same folder, then `os.replace`.

More: https://marzab.github.io/ha-integration-kit/backend/database/

## Connection

- `_kit/connection.py` (`connection` feature): `ConnectionFlow` is the config flow; a subclass sets
  `CONNECTION` (the user step's schema) and `async_connect(data) -> Connected`.
- `async_connect` raises `CannotConnect`, `InvalidAuth` or `WrongAccount`; raise `WrongAccount`
  only for a service without an account id to compare.
- Reauth and reconfigure abort with `wrong_account` when `Connected.unique_id` differs from the
  entry's; a `unique_id` of `None` skips that check and the one-entry-per-account check.
- Override `async_connected(data, connected)` to go on with steps of the integration's own; by
  default it adds the entry.
- `ConfigEntryAuthFailed` raised in setup or by a coordinator starts reauth.
- The entry type `<Name>ConfigEntry` lives in `coordinator.py` (without the feature: in
  `database.py` with a database, else `const.py`),
  not `__init__.py`, so every module imports it without a cycle.
- A new component has `api.py`, a coordinator, a sensor and their tests; `tests/conftest.py`
  answers the client with `aioclient_mock`.
- Its one option, `refresh_minutes` in the `advanced` section, is read by `coordinator.py` from
  `entry.options`.

More: https://marzab.github.io/ha-integration-kit/backend/connection/

## Polling

- `_kit/coordinator.py` (`connection` feature): `KitCoordinator[T]` is `DataUpdateCoordinator` for
  one config entry, with `Backoff` and an optional `Quota`.
- After a failure it retries sooner (30 s doubling up to an hour), never later than the normal
  update; `UpdateFailed(retry_after=...)` sets the wait itself.
- No backoff while the entry sets up (Home Assistant retries the setup), nor after
  `ConfigEntryAuthFailed` or `ConfigEntryError`.
- A quota counts the coordinator's refreshes only, not calls the integration makes itself (an
  action, the config flow).
- A spent quota pauses polling until the next window (a day starts at midnight UTC); the entities
  keep their values.
- Remove the quota's file in `async_remove_entry`: its key is `quota_store_key(domain, entry_id)`.

More: https://marzab.github.io/ha-integration-kit/backend/polling/

## Options

- `_kit/options.py`: `OptionsFlowMenu` is `OptionsFlowWithReload` with `STEPS = {step id: schema}`;
  `async_get_options_flow` returns it.
- In a subclass write `STEPS: ClassVar[Mapping[str, Any]] = {...}`: without the annotation ruff
  refuses it (RUF012).
- Schemas are `probatio.Schema` (`import probatio`), as Home Assistant 2026.12 types its flows: a
  `voluptuous.Schema` fails mypy in `add_suggested_values_to_schema`.
- Several steps make a menu ending in Save, which stores all changes at once; closing the dialog
  keeps nothing. `init` and `save` are not step ids (`TypeError`).
- The entry reloads when the options change: add no update listener, or Home Assistant refuses to
  save the options.
- `entry.options` is empty until the user saves once: read each option with its default.
- Override `schema(step_id)` for a form built from state, `async_validate` for errors from
  `options.error`.
- A step that is not one form: its own `async_step_<name>`, its name in `STEPS`, and
  `return await self.async_step_init()` at its end.
- Connection settings (host, token) are `async_step_reconfigure` and `async_step_reauth`, not
  options.
- Every flow step a test shows needs its texts in `translations/en.json`; the test names what is
  missing.

More: https://marzab.github.io/ha-integration-kit/backend/options/

## Saved data

- `_kit/store.py`: `VersionedStore[T]` is Home Assistant's `Store` with `VERSION`,
  `MINOR_VERSION` and `UPGRADES = {(major, minor): step}`, constructed with `(hass, key)`.
- A minor version only adds; never bump the major for an addition: older releases refuse the file
  with `StoreTooNew` (needs `store_too_new` under `exceptions`).
- `UPGRADES` is checked when the class is declared (`TypeError`): steps start at 1.2 or 2.1, none
  is newer than the current version, and one makes the current version.
- Save with `keep_unknown(loaded, data)` so keys of a newer minor version stay; do not rebuild the
  data from dataclasses on every load.
- A step leaves data already in its shape unchanged: an older release saves newer data back with
  its older minor version.
- Each store has `tests/fixtures/stores/<Class>/v<major>.<minor>.json` for every version, each the
  same data in that version's shape: all must load as the newest one's (`tests/kit/test_store.py`).

More: https://marzab.github.io/ha-integration-kit/backend/store/

## Diagnostics

- `_kit/diagnostics.py`: the integration's `diagnostics.py` returns `entry_diagnostics(...)` and
  `device_diagnostics(...)`, both with `to_redact=TO_REDACT`.
- `data` is the integration's own state (counts, versions, the last update), never the user's
  data; with a database, `_kit.sqlite.database_info` gives its file, size and version.
- A secret field of the config or options flow's forms that shows in a download fails
  `tests/kit/test_diagnostics.py`: add its key to `TO_REDACT`.

More: https://marzab.github.io/ha-integration-kit/backend/diagnostics/

## Backend utilities: Errors users see

- Errors users see are translated: `ServiceValidationError` or `HomeAssistantError` with
  `translation_domain=DOMAIN` and a `translation_key` from `exceptions` in `translations/en.json`.
- Repair issues use `issues.<key>`, with a title and a description.

More: https://marzab.github.io/ha-integration-kit/backend/utilities/#errors-users-see

## Backend utilities: When the integration is deleted

- `_kit/remove.py`: `async_remove_entry` calls `async_remove_data(hass, entry, entry_stores=...,
  entry_folders=..., stores=..., kept=...)`.
- An entry's own Store keys and `.cache/<domain>/` folders go with it; `.cache/<domain>/`, `stores`
  and the grants go with the last entry (ignored discoveries do not count).
- A database of people's records is in `data_folder(hass, DOMAIN)` (`.storage/<domain>/`) and `kept`:
  never removed.
- Pass a Store saved with `async_delay_save` as the object, not its key, or its pending save writes
  the file again.
- Nothing outside `.storage/<domain>.*` and `.cache/<domain>/` is removed; anything else, and a
  key with `/`, `\` or `..`, raises `ValueError`.
- Remove what the integration can rebuild or only it uses: caches, its own state in `.storage`,
  per-entry files.

More: https://marzab.github.io/ha-integration-kit/backend/utilities/#when-the-integration-is-deleted

## Tasks

- `mise run check` runs lint (with zizmor on the workflows), types, tests, the frontend's types,
  build and tests, then the component's own `check:<name>` tasks.
- A `check:<name>` task (`tools/tasks/check/<name>`) runs inside `mise run check`, locally and in
  CI's `ci:check` job, with the tools from the component's `mise.toml`.
- A task in `tools/tasks/ci/` is a CI job of its own (`ci:<name>`); `mise run check` does not run
  it.
- `mise.toml` registers two task folders, `tools/kit/` (the kit's) and `tools/tasks/` (the
  component's). The folder is the prefix: `tools/tasks/e2e/mobile.py` is `e2e:mobile`.
- The component's own tasks are executable Python files starting with
  `#!/usr/bin/env -S uv run --no-project --quiet python`, so they run on Windows too.
- Each task has `# MISE description="..."`, at most 60 characters.
- `.toml` files stay out of `tools/kit/` and `tools/tasks/`: mise reads every one there as task
  definitions.
- mise drops `.py` from a task's name only when no other task has that name.
- A module several tasks share has no shebang and no execute bit.
- Tasks run commands with `run(*command)` from `tools/kit/scripts/kit.py`: it fails on an error
  and finds `npm.cmd` and the like on Windows.
- `mise.toml` sets `UV_PROJECT_ENVIRONMENT` to the component's `.venv`, unless it is already set
  when mise starts.

More: https://marzab.github.io/ha-integration-kit/tasks/

## The dev Home Assistant

- The dev Home Assistant (`.dev/`, Docker from `tools/kit/compose.yaml`) is the only one the tasks
  touch.
- `mise run dev:install` adds the integration through its config flow, with the answers in
  `tools/dev-flow.json`.
- Users: dev/dev (owner, admin) and user/user (not an admin, `person.user`). `--user user` works on
  `dev:token`, `dev:panel`, `dev:card` and `dev:screenshot`; `DevHA(user="user")` in a script.
- Its first `configuration.yaml` has no `default_config`: the recorder, history and the like load
  only through the manifest's dependencies or `tools/dev-configuration.yaml`, which replaces it.
- `tools/compose.yaml` is added to the kit's compose file. `DEV_COMPOSE_EXTRA` adds overlays for
  one run.
- Scripted checks use `tools/kit/scripts/devha.py` (`DevHA()`, `Checks`) after
  `devenv.prepare()`, not a client of their own.
- Browser checks run through `devenv.playwright(script, *args)`.

More: https://marzab.github.io/ha-integration-kit/dev/

## Testing

- Python 3.14. Every signature is typed and `mypy --strict` passes.
- `ruff format` and `ruff check` are clean, with a line length of 100.
- `manifest.json` requirements are also pinned, at the same version, in the `test` group of
  `pyproject.toml`. A kit test checks it.
- A pin Home Assistant has too (its integrations' requirements, the frontend, its constraints) is
  the same version as Home Assistant's. A kit test checks it.
- `tests/conftest.py` loads `tests.kit.plugin`: custom integrations are enabled in every test, and
  `domain`, `config_entry` and `setup_entry` are ready.
- Tests change the entry by overriding `entry_data`, `entry_options` or `entry_subentries` (a list
  of `subentry(type, title, data)`).
- Every config, options and subentry flow step a test shows needs its texts in
  `translations/en.json` (`check_flow_translations`, autouse), or the test fails.
- `hass_config_dir` is a temporary folder per test: what the integration writes with
  `hass.config.path()` stays out of the repository.
- A test that runs over 30 seconds fails (pytest-timeout).
- pytest runs asyncio in debug mode: a blocking call or a slow callback in the event loop is
  reported. The fix is `hass.async_add_executor_job`, not silencing it.
- Kit tests check brand images, translations (same keys and placeholders in every language),
  translated exceptions and repair issues, actions in `services.yaml` and `hacs.json`'s minimum.
- `uv.lock` has the package versions Home Assistant fixes: `mise run kit:lock` writes them into
  `pyproject.toml` (`constraint-dependencies`, not edited by hand) and locks. After adding a
  requirement run it instead of `uv lock`; `-- --upgrade` takes newer versions of the others.
- `mise run kit:ha -- <version> [--min <version>]` moves the tests and the dev Home Assistant.

More: https://marzab.github.io/ha-integration-kit/testing/

## Releases and CI

- Repository settings are in `kit.toml`: `repository` (links only), `release`, `[ci]` with
  `checks` and `weekly`, and `[ci.github]` with `steps` and `pull_request`. Change one, then run `mise run kit:update`.
- `steps`: `hacs`, `codeql`, `dependabot` (security updates only), `dependency_review`,
  `scorecard`, `windows` (the last two off by default). `hacs`, `codeql` and
  `dependency_review` run on pushes to `main`, and on pull requests only when `pull_request`
  names them.
- `mise run release <version>` is the only way the version changes. It starts on the default
  branch, up to date with origin, and needs the `## X.Y.Z` section in `CHANGELOG.md`.
- `release`:
  - `tag` and `github` push the commit and the tag;
  - `github-pr` pushes `release-X.Y.Z`, and `release-on-merge.yaml` tags on the merge
    and calls `release.yaml`;
  - `none` has no release task.
  - `github` and `github-pr` need `[ci.github]`.
- `release.yaml` runs CI on a tag pushed by hand (not after a merged release pull request, whose
  checks are the gate), builds `<domain>.zip` only with a frontend, and publishes
  in a job of its own.
- `--branch` releases a fix from another branch; it is not made the latest.
- Extras and stamps go in `[tool.kit.release]` in `pyproject.toml`.
- CI runs each `ci:*` task (weekly: `weekly:*`) as a job: the kit's, chosen by `[ci]`, and the
  component's in `tools/tasks/ci/` and `tools/tasks/weekly/`. A new check is a task, not a workflow.
- Actions are pinned by commit, except the HACS action. zizmor audits the workflows.
- The `windows` step runs the tasks on Windows, never the tests: Home Assistant's test
  dependencies do not all build there.
- Data written by a newer version is never misread by an older one: a change it would misread
  raises the major `VERSION` or `SCHEMA_VERSION`, and a test opens the previous format.

More: https://marzab.github.io/ha-integration-kit/release/

## Before you finish

`mise run check` passes. With a change Home Assistant can see, also run `mise run hassfest`, and
`mise run dev:install` against the dev Home
Assistant.
