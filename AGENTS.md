# Agent instructions

Guidance for AI coding agents working in this repository.

## What this project is

**HACS Home Assistant integration first.** The shipped product is `custom_components/mojelektro_stats/` — a self-contained custom component with a vendored API client under `lib/mojelektro_api/`. Users install via HACS; no PyPI package, no extra `manifest.json` requirements.

Everything else in the repo is **developer tooling**:

| Path | Role |
|------|------|
| `custom_components/mojelektro_stats/` | Integration + vendored lib — **primary** |
| `tools/cli/` | Local CLI for API debugging |
| `tests/` | pytest (lib, CLI, integration) |
| `tools/scripts/` | Catalog regeneration, version bumps |
| `tools/tasks/` | this repository's own mise tasks |
| `tools/kit/`, `tests/kit/`, `_kit/` | ha-integration-kit's files: `mise run kit:update` changes them, never by hand (`tools/kit/AGENTS.md`) |
| `docs/` | Specs, ai-rules, contributor docs |
| `pyproject.toml` | Dev-tool config only (`uv sync`, ruff, mypy, pytest) — not published |

Architecture: **thin library, smart integration**. The vendored lib is pure typed API access. ConfigFlow, coordinator, statistics import, and InfluxDB writes live in the integration. The lib never imports HA.

## Documentation map

| Doc | When to read |
|-----|--------------|
| [`docs/README.md`](docs/README.md) | Documentation index |
| [`docs/ai-rules/home-assistant.md`](docs/ai-rules/home-assistant.md) | Integration changes (start here for most tasks) |
| [`docs/ai-rules/library.md`](docs/ai-rules/library.md) | Vendored `lib/mojelektro_api/` API client |
| [`docs/development.md`](docs/development.md) | Dev setup, mise tasks, repo layout |
| [`docs/ai-rules/`](docs/ai-rules/) | Task-specific coding rules |
| [`docs/superpowers/specs/2026-06-07-mojelektro-design.md`](docs/superpowers/specs/2026-06-07-mojelektro-design.md) | Design spec — read before non-trivial changes |

If a change deviates from the design spec, update the spec in the same commit.

## Rules to follow

Read the one relevant file in [`docs/ai-rules/`](docs/ai-rules/) before editing:

| Rule file | Scope |
|-----------|-------|
| [`home-assistant.md`](docs/ai-rules/home-assistant.md) | `custom_components/mojelektro_stats/` (integration) |
| [`library.md`](docs/ai-rules/library.md) | `custom_components/mojelektro_stats/lib/mojelektro_api/` |
| [`python.md`](docs/ai-rules/python.md) | Typing, style, async, dependencies |
| [`testing.md`](docs/ai-rules/testing.md) | `tests/` |
| [`errors-and-logging.md`](docs/ai-rules/errors-and-logging.md) | Exceptions, logging |
| [`git-and-release.md`](docs/ai-rules/git-and-release.md) | Version bumps, HACS releases |
| [`cli.md`](docs/ai-rules/cli.md) | `tools/cli/` (dev only) |

## Quick commands (development)

```bash
mise run check                 # ruff + mypy + pytest (what CI runs)
mise run test                  # pytest only
mise run lint                  # ruff check + format
mise run dev:up                # dev Home Assistant + InfluxDB
mise run regen-reading-types   # refresh vendored reading-type catalog
mise run cli -- types          # run repo-local CLI
```

The kit's tasks are in `tools/kit/`, this repository's own in `tools/tasks/` (`mise tasks` lists them).

## Hard rules

1. **The vendored lib never imports `homeassistant`** or any HA-specific module.
2. **Never log the API token** at any level. Tests verify it never appears in log output.
3. **No retries inside the lib.** The HA coordinator and dev CLI handle retry policy.
4. **All new code is typed.** `mypy --strict` must pass.
5. **All new code has tests.** Lib → `tests/lib/`; integration → `tests/ha/`.
6. **No live API calls in CI.** VCR cassettes or mocks only.
7. **Version truth:** `custom_components/mojelektro_stats/lib/mojelektro_api/__about__.py` + matching `manifest.json` `"version"`. `mise run release` writes both (`[tool.kit.release] stamp` in `pyproject.toml`).
8. **Versions follow Home Assistant:** `2026.12.3` is the first release built and tested with Home Assistant 2026.12.3, `2026.12.3.1` the next one before the move to a newer one. The oldest supported version is `hacs.json`'s.
9. **One branch per release,** `release-<version>`, merged into `main` with a merge commit: never fast-forward, squash or rebase. `main` gets nothing between releases. See [`git-and-release.md`](docs/ai-rules/git-and-release.md).
10. **Closed tickets are removed** from the backlog (it is in the parent repository); what still matters goes into the code or these docs first.
11. **Reading-type catalog** is hardcoded in `lib/mojelektro_api/reading_types.py`. Regenerate with `mise run regen-reading-types`.

## What not to do without checking with the human

- Add runtime dependencies to the integration (`manifest.json` `requirements` or vendored `lib/` deps).
- Change the lib's public surface (`lib/mojelektro_api/__init__.py` exports).
- Re-introduce sync entry points to the lib.
- Add HA concepts to the lib (sinks, entities, statistics).
- Treat this repo as a PyPI/library product — it ships through HACS only.
