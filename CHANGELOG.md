# Changelog

All notable changes to the Moj Elektro Stats integration. Since 2026.12.3 a version names the Home Assistant release it was built and tested with; `2026.12.3.1` is the next release before the move to a newer Home Assistant. Pre-releases (such as `2026.12.3b1`) go to the HACS beta channel.

## 2026.12.4

Built and tested with Home Assistant 2026.12.4.

### Changed

- **The raw readings moved to `/config/.storage/mojelektro_stats/`**, where Home Assistant
  keeps its own data; it was in `/config/mojelektro_stats/`. The first start moves the whole folder. If it cannot,
  the integration says why and does not start, and nothing is changed. Make a backup yourself before updating: an older version refuses
  to start after the move, so the way back is that backup.

## 2026.12.3

### Added

- **Raw readings, kept on your Home Assistant.** Each measurement in **Configure → Edit measurement routing** can now also go to *Raw readings*: every value as Moj Elektro sent it, with its quality flags, in the SQLite database `mojelektro_stats/readings.db` in the configuration folder. Corrected readings replace the stored ones and nothing is ever removed, also when the integration is deleted. Home Assistant's backups include the file. To store past readings too, switch it on and save, then run a backfill.

### Fixed

- **Days that Moj Elektro published late were never imported.** The daily sync moved on even when the previous day was not there yet, so that day stayed empty until a manual backfill. Every sync now reads the last 7 days again, which also picks up readings Moj Elektro corrects afterwards.
- **A backfill that failed part way could leave a negative step in the 15-minute energy statistics.** It now stops at the first period it cannot fetch, keeps everything after it as it was, and keeps the totals continuous. A repair in Settings names the day to continue from.
- **A backfill interrupted by a restart could lose up to a month of statistics.** Stored hours are now replaced instead of deleted first, and the same repair names the day to continue from.
- **A busy or broken Moj Elektro (HTTP 429 and 5xx) ended a backfill without a word** and was logged by the daily sync as an unexpected error. Both now handle it like any other failed request: the sync tries again later, the backfill stops with the repair above.
- A backfill clears whole Slovenian days before importing them again; the range was in UTC, one or two hours off.

### Changed

- **Versions follow Home Assistant.** This release comes after 1.3.0; nothing needs doing.
- **Home Assistant 2026.12.3.** The tests and the dev Home Assistant move to 2026.12.3 ([ha-integration-kit](https://marzab.github.io/ha-integration-kit/) v2026.12.3.1); the integration still supports 2026.12.0 and up.

### Recommended after upgrading

If days are missing in your statistics, run **Configure → Backfill from a date** once with the first missing day. The sync only looks back 7 days.

## 1.3.0

### Fixed

- **A rejected InfluxDB token no longer asks for your Moj Elektro token.** The InfluxDB token is part of the integration's settings, not its account, so when InfluxDB rejects it (401/403) Home Assistant now raises a repair — Settings > Devices & services > Moj Elektro Stats, then **Fix** — that asks only for the InfluxDB connection (v1 or v2, prefilled from the current settings), instead of starting a reconfigure for the Moj Elektro API token. The daily sync keeps retrying with backoff meanwhile, logging the outage once, and a sync that succeeds clears the repair on its own.

### Changed

- **Home Assistant 2026.12.2.** The tests and the dev Home Assistant move to 2026.12.2 ([ha-integration-kit](https://marzab.github.io/ha-integration-kit/) v2026.12.2); the integration still supports 2026.12.0 and up.

## 1.2.0

### Fixed

- **Every restart re-imported the last week.** How far each meter has synced is now saved (`.storage/mojelektro_stats.<entry>.sync`), so a restart, a reload or an options change goes on from there. Before, each one fetched and re-imported the last `backfill_days`, and a Home Assistant outage longer than that left a gap that was never fetched. The first start after updating still backfills once.
- **An expired token needed the integration deleted and added again.** Home Assistant now asks for a new token (Settings > Devices & services > Moj Elektro Stats > Reconfigure needed). The new token must see the same meters.
- **A failed daily sync waited a whole day.** It is tried again after 15 and 30 minutes, 1 and 2 hours, then every 4 hours until it succeeds. The outage is logged once, and once again when it ends.
- **An entry from before version 2 did not load** ("Migration handler not found"). It is migrated: a single sink per reading type becomes a list.
- When the first sync failed at startup, the HTTP clients stayed open until Home Assistant tried again.

### Added

- **Reconfigure** (the integration's menu): change the API token or the server without adding the integration again; a token left empty stays as it was.
- **A meter is added once.** Adding a meter that already has an entry stops with "This meter is already added". Existing entries get their meter as their id on the first start.

### Changed

- **Configure has a Save button.** The routing, the daily sync and the InfluxDB connection are edited in the Configure menu and stored together with Save; closing the dialog keeps nothing. A backfill starts at once and goes back to the menu. Sending a reading to InfluxDB for the first time asks for the connection.
- **The settings are the entry's options** (entry version 3): the routing, the daily sync and InfluxDB move out of the entry's data on the first start. An older release cannot load the entry after that: restore a backup to go back.
- **Home Assistant 2026.12 or newer.** The integration passes its config entry to its coordinator explicitly, as Home Assistant 2026.12 requires.
- **Diagnostics.** Download diagnostics (the integration's page) shows the entry and how far each meter has synced, with the API token, the meters' identifiers and names, and the InfluxDB credentials hidden.
- **The API token is a password field** in the config flow.
- The developer tooling comes from [ha-integration-kit](https://marzab.github.io/ha-integration-kit/): the same tasks (`mise run check`, `dev:up`, `release`), and the dev Home Assistant runs on port 8127 with InfluxDB.

## 1.1.0

### Fixed

- **Daily register statistics were one day late.** The Moj Elektro API stamps each daily register reading (`A+`/`A-`/`R+`/`R-`, T0/T1/T2, "24 urno stanje") at the midnight *after* the day it closes. The integration stored each reading on that next day, so Home Assistant charts and the Energy dashboard showed every day's usage on the following day. For example, the 45.4 kWh used on Oct 24 appeared on Oct 25 in Home Assistant, unlike on the mojelektro.si portal. Each reading is now stored on the day it describes. ([#1](https://github.com/MarZab/mojelektro-stats/pull/1), thanks to amadejkastelic)
- **Day-one spike on a new meter.** The first imported day of a daily register statistic no longer shows the meter's whole lifetime total as that day's usage. A zero-change starting row is written one day before the first reading. ([#1](https://github.com/MarZab/mojelektro-stats/pull/1))
- **15-minute statistics in the wrong hour, and some missing.** Each 15-minute reading is stamped at the end of its slot (00:15 covers 00:00–00:15), but it was filed under the hour of that end time. So every hour also held the previous hour's last quarter-hour, and each month gained the previous month's last slot and lost its own. Where two download windows met, a backfill also dropped three quarter-hours. Monthly 15-minute totals came out up to about 0.85 kWh off the portal. Readings now go into the hour they describe, and windows no longer share an hour.
- **Spring daylight-saving day.** Days are worked out in Slovenian local time, so the 23-hour day when clocks go forward (late March) gets its own reading, rather than its usage being added to the day before.

These fixes change Home Assistant statistics for both the daily register and the 15-minute reading types. InfluxDB data was always stored at the API's own timestamps and isn't affected.

### Recommended after upgrading: re-import your history

Statistics imported before 1.0.1 stay on the wrong day until they're rewritten. After updating and restarting Home Assistant:

1. Go to **Settings → Devices & Services → Moj Elektro Stats → Configure**.
2. Choose **Backfill from a date** and pick the earliest date you imported (up to 2 years back).

The backfill deletes the existing statistics in each window before importing it again, so the old one-day-late rows are replaced rather than duplicated. It runs in the background and can take a few minutes for long histories. Afterwards, daily and monthly totals in Home Assistant should match the mojelektro.si portal. On days where the portal's own 15-minute data doesn't add up to its daily register, the two Home Assistant statistics will differ by the same amount.

### Changed

- **Requires Home Assistant 2026.11.0 or newer** (was 2025.4.0). HACS won't offer this update on older versions; update Home Assistant first.
- Prepared for the HACS default catalog / Home Assistant Marketplace: brand icon, LICENSE, `hacs.json` country, and `hassfest` + HACS validation in CI.
- Releases are now full GitHub Releases. Pre-release versions are published to the HACS beta channel for users who opt in.

### Developer tooling

Not shipped to Home Assistant users:

- `mise` replaces the Makefile (`mise tasks` lists everything). The CLI and scripts moved to `tools/`.
- The CLI reads `.env` and `MOJELEKTRO_USAGE_POINT`. New `daily` and `hourly` commands show per-day and per-hour usage and check them against the daily register.
- `mise run release` bumps the version files, commits, tags and pushes a release.

## 1.0.0

- First release: Moj Elektro readings imported into Home Assistant long-term statistics, optional InfluxDB v1/v2 output, backfill up to 2 years, multiple meters and accounts.
