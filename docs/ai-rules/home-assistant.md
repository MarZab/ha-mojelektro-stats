# Home Assistant integration rules

Primary codebase: `custom_components/mojelektro_stats/`. This is what HACS installs. The vendored API client lives in `lib/mojelektro_api/`; integration logic (ConfigFlow, coordinator, sinks) lives alongside it.

## Manifest

`custom_components/mojelektro_stats/manifest.json` essentials:

- `domain`: `mojelektro_stats` (must match the integration directory name; do not change).
- `config_flow`: `true` — there is no YAML configuration path.
- `requirements`: `[]` — the API client is vendored under `lib/mojelektro_api/`; no PyPI dependency.
- `iot_class`: `cloud_polling`.
- `integration_type`: `service`.
- `version`: bumped in lockstep with the lib's `__about__.py` (by hand).

Don't add new `requirements` entries casually — every entry is installed into every user's HA. Prefer vendoring small pure-Python deps inside the integration if truly needed.

## ConfigFlow

The config flow is the kit's `ConnectionFlow` (`_kit/connection.py`): `async_connect` checks that the token sees the entry's meter (reauth, Reconfigure; `NotFoundError` is `WrongAccount`), and `async_connected` goes on with the meter and routing steps. The meter's identifikator is the entry's unique id.

Steps:
1. `user` — API token + server. Validate the token with a cheap request (e.g. `get_merilno_mesto` on the user-supplied identifier from step 2, or a probe of any known endpoint). The lib no longer exposes `/reading-type` at runtime; use it as a cheap GET if you must validate before asking for a meter.
2. `add_usage_point` — short identifikator or 18-digit GSRN. Validate via `get_merilno_mesto`.
3. `configure_measurements` — per reading type (from the hardcoded `KNOWN_READING_TYPES` catalog): a list of target sinks, any combination of `statistics`, `influxdb` and `raw`. Empty list means the reading type is not written anywhere.
4. `influxdb_config` (run only if a measurement targets InfluxDB and credentials aren't captured yet) — URL, org, bucket, token. Submitted credentials are validated with a Flux query against the bucket; failures surface as form errors (`invalid_influx_auth`, `cannot_connect_influx`). On success the finish dialog reports how many existing `mojelektro` points were found in the bucket.

The entry (version 3, `settings.py`) keeps the account and the meter in `entry.data` (token, server, `usage_points` with identifikator and naziv) and how it syncs in `entry.options` (`routing`, `sync_enabled`, `sync_time`, `influxdb`); `settings.usage_points(entry)` gives the coordinator the points with their routing. `async_migrate_entry` moves version 2's settings out of the data.

OptionsFlow is the kit's `OptionsFlowMenu` (`_kit/options.py`): a menu of `edit_measurements` (the `configure_measurements` form; a first reading sent to InfluxDB asks for the connection), `sync_schedule`, `influxdb_version` (only when routing uses InfluxDB) and `backfill` (starts at once, changes no option), then `save`. Save stores every change at once and Home Assistant reloads the entry; there is no update listener.

Use HA's standard error keys (`invalid_auth`, `cannot_connect`, `unknown`, etc.) where they apply. Custom keys for domain-specific issues (e.g. `unknown_meter`).

## Coordinator

- One `MojElektroDataUpdateCoordinator` per config entry.
- Update interval = 24h. First refresh of each day is scheduled at the user-configured local time using `async_track_time_change`. A sync due while Home Assistant starts waits until it has started (`async_at_started`): the recorder writes nothing before that, so a setup that waits for it would block the start.
- `_async_update_data`:
  - Per-usage-point window `[last_synced_end, now − 4h)`, and at least the last 7 days (`REREAD_DAYS`): days published late and corrections. Nothing when the point is already synced up to today (a restart).
  - `asyncio.gather` over usage points; each wrapped in `asyncio.timeout(60)`.
  - Pass readings to the Dispatcher.
  - Advance per-point `last_synced_end` **only** if all sinks for that point succeed.
- There are no HA entity platforms (`PLATFORMS = []`); data flows directly to the sinks. `_async_update_data` returns nothing.

Error translation:
- `AuthError` → `ConfigEntryAuthFailed` (triggers reauth).
- Any other `MojElektroError` (no connection, 400, 429, 5xx) → `UpdateFailed`.
- `NotFoundError` on a single usage point → log WARNING, skip that point this cycle, do **not** raise.
- Sink failure → log, do not advance the affected point's `last_synced_end`, raise `UpdateFailed`.

A rejected InfluxDB token raises the `influxdb_auth` repair, not reauth: the token is an option of the entry, and reauth asks for the Moj Elektro token.

`async_backfill_from` stops at the first chunk that fails and raises the `backfill_stopped` repair with the first day still missing, over all usage points and earlier stopped backfills (also when Home Assistant stops it: it is a background task, cancelled before the final write); a completed backfill from that day or earlier clears it. A sync and a backfill of one entry never run at the same time (`_write_lock`): both read stored sums and write new ones.

## Dispatcher

Pure routing. No I/O. Takes `(readings, per_measurement_config)`, calls the right sink for each reading. Easy to unit-test with mocked sinks.

## Sinks

Each sink is a class implementing a common `async def write(...)` interface, owning its own batching:

- `StatisticsSink` — batches by `(usage_point, reading_type_id)`, calls `homeassistant.components.recorder.statistics.async_import_statistics` once per batch. `statistic_id` shape: `mojelektro_stats:<usage_point>_<reading_type_id>`.
  - **STANJE (daily cumulative register) timing:** the API stamps each daily reading at the midnight *after* the day it closes. The sink places each row at the Europe/Ljubljana midnight that starts the day it closes (local date of `timestamp - 1 s`), which matches the mojelektro.si portal and the CLI's `daily` command. A fixed 24 h shift would be wrong on the 23-hour spring DST day. The value is written straight through as `sum`, with no accumulation.
  - **15-minute timing:** interval readings are stamped at the end of their slot, and a `/meter-readings` window for days a..b returns a 00:15 through b+1 00:00 (local). The sink puts each reading in the hour of `timestamp - 1 s` (`_closing_hour_start`), so hours, days and months match the portal, and consecutive windows never share an hour.
  - **15-minute energy read again:** the sink first waits for the recorder to write what is queued (`async_wait_written`, not `async_block_till_done`, which returns while the last import is still being written), then reads the stored sums of the period. Stored hours missing from the response keep their energy (except in a backfill's window), and the rows after the period are shifted by the difference (`async_adjust_statistics`), so the sum never steps, also when a backfill stops part way.
  - **STANJE anchor row:** if the statistic has no earlier row in the recorder, the sink writes one extra row one local day before the first reading, with the same value. Without it, HA's `change` for day one would be the whole lifetime register total.
  - **Data imported before 1.0.1** sits one day late. Running a backfill from the options flow re-imports the range with `replace_window`, which replaces the old rows, deletes the ones the response leaves out and fixes them.
- `InfluxDBSink` — one async httpx client per config entry, batched line-protocol POST to `/api/v2/write?org=...&bucket=...&precision=s`. Token from OptionsFlow.
- `RawSink` — every reading at the API's own timestamp, with its `readingQualities` as JSON, in `/config/.storage/mojelektro_stats/readings.db` (the kit's `database` feature). One file for all entries, one row per meter, reading type and time. The first write opens it, so there is no file until a measurement uses it. A reading read again replaces its row; nothing is ever deleted: a backfill's `replace_window` is ignored and removing the integration keeps the file. `backup.py` holds writes during a backup.

Sinks raise on hard failures. The dispatcher catches per-point and signals back to the coordinator.

## Things to avoid

- Calling the lib from inside HA's update path. The coordinator owns I/O.
- Logging the API token at any level.
- Synchronous I/O anywhere in HA code.
