# Git and release rules

This repo releases through **HACS**, not PyPI. Tags and GitHub Releases notify HACS users; `custom_components/mojelektro_stats/` is the deliverable.

## Branching

- `main` is the integration branch. Always green in CI.
- Feature branches: `feat/<short-topic>`, `fix/<short-topic>`, `docs/<short-topic>`, `refactor/<short-topic>`, `chore/<short-topic>`.
- Topics are collected on the release branch, `release-<version>` off `main`. It is merged with a merge commit: never fast-forward, squash or rebase. `main` gets nothing between releases.

## Commits

- Conventional Commits style. Imperative subject under 72 chars.
- Body explains the *why*, not the *what*. The diff shows the what.
- One logical change per commit. Mixed-purpose commits get split.

Allowed types: `feat`, `fix`, `docs`, `refactor`, `test`, `chore`, `build`, `ci`, `perf`.

Scope is optional but useful: `feat(coordinator): ...`, `fix(cli): ...`, `chore(deps): ...`.

## Pull requests

- One pull request per release, one commit per topic.
- PR description has:
  - What changed and why (link to the spec section if relevant).
  - Test plan: a checklist of how to verify.
  - Risks / migration notes if any.
- CI must be green before merge. No `--no-verify`. No skipped checks.

## Versioning

- Versions follow Home Assistant: `2026.12.3` is the first release built and tested with Home Assistant 2026.12.3, `2026.12.3.1` the next one before the move to a newer one. The oldest supported version stays its own setting (`hacs.json`).
- Single source: `custom_components/mojelektro_stats/lib/mojelektro_api/__about__.py` (`__version__`).
- The integration's `manifest.json` `"version"` must always match the lib's `__about__.py`.
- Bump both files together with `mise run release` (below), which keeps `__about__.py` (`__version__`) and `manifest.json` (`"version"`) in lockstep.

## Release flow

`mise run release` is ha-integration-kit's ([its rules](https://marzab.github.io/ha-integration-kit/release/)):

Releases go through a pull request (`release = "github-pr"` in `kit.toml`):

1. The release branch `release-<version>` holds everything the release brings: the topic commits and the kit update.
2. Its last commit is named exactly `Release v<version>`: the version in `manifest.json` and the lib's `__about__.py`, and one `## <version>` section in `CHANGELOG.md`, with a re-import note when stored statistics change. `mise run release 2026.12.3.1` makes such a commit on a new branch off `main`; name the version, because `patch`, `minor` and `major` count the old way.
3. Merging the pull request with "Create a merge commit" does the rest in one run (`release-on-merge.yaml`): it tags `v<version>` on the merge commit, and `release.yaml` publishes a GitHub Release with `mojelektro_stats.zip`. (HACS default inclusion requires a real Release, not just a tag.) Only a merge that brings the `Release v<version>` commit is tagged.
   - `ci.yaml` runs every `ci:*` task (checks, oldest Home Assistant, hassfest) on pushes to main and pull requests, and `hacs/action` on pushes to main.
4. Users see the update in Home Assistant's Marketplace (2026.11+) or HACS (older).

### Beta channel

Pre-releases use Home Assistant's own PEP 440 style: `2026.12.3b1` for betas, `2026.12.3rc1` for release candidates (`a1` for alphas). Not SemVer `-beta.1`; `release.yaml` rejects that.

`release.yaml` publishes `a`/`b`/`rc` tags as GitHub **pre-releases**. Stable tags are marked latest.

HACS offers pre-releases only to users who opt in to beta versions for this repository (in HACS's repository options; the exact location varies between HACS versions). Everyone else stays on the latest stable release. Ordering is `2026.12.2 < 2026.12.3b1 < 2026.12.3rc1 < 2026.12.3`, so beta users move to the final release when it ships. To fix a bad beta, release the next one (`b2`).

## HACS default catalog (Marketplace)

The Marketplace in HA 2026.11+ still uses the [hacs/default](https://github.com/hacs/default) catalog. Inclusion checks: `hacs/action` + hassfest pass with no ignores (the HACS check in `ci.yaml`), a full GitHub Release exists, an OSI `LICENSE`, `custom_components/mojelektro_stats/brand/icon.png`, repo description + topics + issues enabled, and `hacs.json` `country: "SI"` (Slovenia-only service). Don't break these.

If a release is bad: release a fix (`2026.12.3.1`). Do not delete or move tags.

## What never gets committed

- The API token (`.env` is gitignored).
- Real cassettes with unscrubbed tokens.
- Editor cruft (`.idea/`, `.vscode/` — gitignored).
- Real PII in source or in cassettes. Use the conftest scrubbing pipeline + the placeholders documented in [`tests/lib/cassettes/README.md`](../../tests/lib/cassettes/README.md).
