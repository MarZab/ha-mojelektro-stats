# Development

Contributor guide. The **shipped product** is `custom_components/mojelektro_stats/` (HACS). Everything below is developer tooling used to build, test, and debug that integration.

End-user install instructions: [`README.md`](../README.md). Agent rules: [`AGENTS.md`](../AGENTS.md).

## Setup

The tooling comes from [ha-integration-kit](https://marzab.github.io/ha-integration-kit/) (`.copier-answers.yml`; `mise run kit:update` brings its changes). [mise](https://mise.jdx.dev) pins Python and uv; the kit's tasks are in `tools/kit/`, this repository's own in `tools/tasks/`.

```bash
mise install            # Python + uv at the pinned versions
mise run setup          # dev tools; the first test run installs Home Assistant and the test tools
mise run check          # lint, types, tests with coverage (what CI runs)
```

`pyproject.toml` configures this tooling. It is not a publishable package (`[tool.uv] package = false`).

## Tasks

`mise tasks` lists everything. Arguments after `--` are passed through.

```bash
mise run check                 # full check (lint + types + tests)
mise run test                  # pytest (e.g. mise run test -- -k stanje, -- tests/lib, -- tests/ha)
mise run lint                  # ruff check + format check, workflow audit
mise run format                # apply ruff fixes + format
mise run type                  # mypy --strict
mise run hassfest              # hassfest of the latest Home Assistant, as CI
mise run cli -- types          # repo-local CLI
mise run dev:up                # dev Home Assistant + InfluxDB
mise run dev:install           # load the integration there and add it
mise run dev:down              # stop it
mise run regen-reading-types   # refresh lib/reading_types.py from cassette
mise run clean                 # remove caches
mise run release beta          # a release pull request (see ai-rules/git-and-release.md)
mise run kit:update            # ha-integration-kit's changes
```

To add a task, put an executable Python file in `tools/tasks/` starting with `#!/usr/bin/env -S uv run --no-project --quiet python` and `# MISE description="…"` (the kit's [task rules](https://marzab.github.io/ha-integration-kit/tasks/)). Subfolders become namespaces.

## Repository layout

### Shipped (HACS)

```
custom_components/mojelektro_stats/
├── manifest.json          # HACS metadata; requirements: [] (self-contained)
├── _bootstrap.py          # adds lib/ to sys.path at runtime
├── config_flow.py         # ConfigFlow + OptionsFlow
├── coordinator.py         # polling + backfill
├── dispatcher.py          # per-reading-type routing to sinks
├── sinks/                 # Statistics, InfluxDB and raw readings writers
└── lib/mojelektro_api/        # vendored typed API client (no HA imports)
```

See [`ai-rules/home-assistant.md`](ai-rules/home-assistant.md) for integration patterns.

### Developer tooling (not shipped)

| Path | Purpose |
|------|---------|
| `tools/cli/` | Typer CLI — `mise run cli --` ([`ai-rules/cli.md`](ai-rules/cli.md)) |
| `tests/lib/` | Vendored lib + CLI tests |
| `tests/ha/` | Integration tests (pytest-homeassistant) |
| `tests/kit/`, `tools/kit/`, `custom_components/mojelektro_stats/_kit/` | ha-integration-kit's files: changed only by `mise run kit:update` |
| `tools/scripts/` | `regen-reading-types.py`, `record-reading-types.py` |
| `tools/tasks/` | this repository's own mise tasks |
| `tools/compose.yaml`, `tools/dev-configuration.yaml` | the dev Home Assistant's InfluxDB and first configuration |
| `mise.toml` | Pinned Python + uv, task config (from the kit) |
| `docs/` | Specs, ai-rules, this file |

## Local CLI

Debug the Moj Elektro API without running Home Assistant:

Put your credentials in `.env` at the repo root (gitignored). The CLI loads it on start, and variables already set in your shell take precedence:

```bash
MOJELEKTRO_APIKEY=<token>
MOJELEKTRO_USAGE_POINT=<identifikator>   # default for info / contract / readings
```

```bash
mise run cli -- info                                  # uses MOJELEKTRO_USAGE_POINT
mise run cli -- readings -t A_PLUS_T0_DAILY --days 7
mise run cli -- readings 4-XXXXXXX -t A_PLUS_15MIN     # an explicit argument wins
mise run cli -- daily --days 14 --check                # per-day kWh from daily registers
mise run cli -- hourly --start 2026-10-24               # per-hour kWh, checked against the register
```

`daily` columns default to A+ (total, VT, MT) and A- (total). Override them with `-t`, or set `MOJELEKTRO_DAILY_TYPES=A_PLUS_T0_DAILY,A_MINUS_T0_DAILY` in `.env`.

## Dev Home Assistant

```bash
mise run dev:up      # HA at http://localhost:8127 (DEV_PORT), InfluxDB at :8086
mise run dev:token   # onboards it as dev/dev
mise run dev:logs    # HA's log
mise run dev:restart # pick up custom_components edits
```

The integration is mounted read-only from `custom_components/mojelektro_stats/` (lib included). InfluxDB comes from `tools/compose.yaml` (admin / mojelektro-admin, org `home`, bucket `elektro`, token `dev-influxdb-token`), and the config flow's InfluxDB step is filled in from it.

It runs the Home Assistant the tests run on; `mise run kit:ha -- <version>` moves both.

## Test cassettes

CI replays committed VCR cassettes — no live API calls. Re-recording procedure: [`tests/lib/cassettes/README.md`](../tests/lib/cassettes/README.md).

## Reading-type catalog

`lib/mojelektro_api/reading_types.py` is generated. After re-recording the reading-types cassette: `mise run regen-reading-types`.

## Releases (HACS)

Version in `lib/mojelektro_api/__about__.py` and `manifest.json`, kept in lockstep by `mise run release`. See [`ai-rules/git-and-release.md`](ai-rules/git-and-release.md).
