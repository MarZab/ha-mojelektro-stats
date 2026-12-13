# Agent instructions from ha-integration-kit

<!-- Generated from the kit's documentation (docs/ in ha-integration-kit, tools/docs.py):
     `mise run kit:update` rewrites this file. -->

This repository is a Home Assistant custom integration made from ha-integration-kit. This
file is the kit's and `mise run kit:update` rewrites it. The integration's own
instructions are in `AGENTS.md` at the root, and they win when the two disagree. The kit's
features this component has are listed in `kit.toml`; rules about a feature it does not have do
not apply.

Documentation, with every rule below explained: https://marzab.github.io/ha-integration-kit/ (all of it in one file:
https://marzab.github.io/ha-integration-kit/llms-full.txt).

## Commands

Every command is a mise task (`mise tasks` lists the ones this component has); arguments
after `--` go to the task.

```bash
mise run check            # Lint, types and tests with coverage (what CI runs)
mise run clean            # Remove caches and coverage files
mise run dev:card         # Show the cards on a dev dashboard, screenshots (dev:up) [dev, cards]
mise run dev:down         # Stop the dev Home Assistant [dev]
mise run dev:install      # Load the integration in the dev Home Assistant and add it [dev]
mise run dev:logs         # The Home Assistant log (follows it without arguments) [dev]
mise run dev:panel        # Open the panel in Chromium, save screenshots (dev:up) [dev, panel]
mise run dev:pull         # Pull the Home Assistant image the tests run on [dev]
mise run dev:restart      # Restart the dev Home Assistant to pick up edits [dev]
mise run dev:screenshot   # Screenshot a page of the dev HA in Chromium (dev:up) [dev]
mise run dev:token        # Print a token for the dev HA (onboards it as dev/dev) [dev]
mise run dev:up           # Start the dev Home Assistant (port DEV_PORT, default 8123) [dev]
mise run format           # Apply ruff fixes and formatting
mise run frontend:build   # Build the frontend into custom_components/<domain>/frontend [frontend]
mise run frontend:test    # Frontend tests (Vitest, happy-dom; args go to vitest) [frontend]
mise run frontend:type    # TypeScript check of the frontend (tsc --noEmit) [frontend]
mise run hassfest         # Validate with hassfest of the latest HA, as CI does
mise run kit:ha           # Move tests and dev HA to another Home Assistant
mise run kit:status       # Kit version, newest release, edited kit files
mise run kit:update       # Pull ha-integration-kit's changes (copier update)
mise run lint             # ruff check and format check, workflow audit
mise run release          # Show the version, or release one (VERSION|patch|minor|...)
mise run setup            # Install the dev tools; test installs the rest on first use
mise run test             # Run the tests (extra arguments go to pytest)
mise run type             # mypy --strict on the integration
```

## Start a component

- mise installs Python, uv and, with a frontend (a panel or cards), node, at the versions the
  kit pins.
- `.copier-answers.yml` records the kit version and the answers.
- Only `mise run kit:update` changes `.copier-answers.yml`. It is not edited by hand.
- A change the kit needs is made in the ha-integration-kit repository.
- `mise run kit:update` brings kit changes into the component.
- Kit files are not patched in the component.
- `mise run kit:update` merges the kit's changes into a clean working tree, and leaves conflicts
  as markers or `.rej` files.
- The update adds the files of the features `kit.toml` lists.
- The update warns about kit files the component does not use.
- With a frontend, when the kit's `package.json` names new dependencies, the update runs
  `npm install` and says that `package-lock.json` changed.
- CI installs only what `package-lock.json` says (`npm ci`), and fails when `package.json` and
  `package-lock.json` disagree.
- `manifest.json` and `hacs.json` are the component's, written once by copier.
- A feature added later may need dependencies in the manifest; `mise run kit:update` adds them.
- With a frontend, `hacs.json` needs `zip_release` and `filename`: the built files are not in
  git.
- The update adds those keys and leaves the rest of `manifest.json` and `hacs.json` alone.
- A kit test fails while one of those keys is missing.

More: https://marzab.github.io/ha-integration-kit/start/

## Features

- `kit.toml` lists the kit's features the component has.
- A kit file of a feature the component does not have, such as `_kit/access.py` without
  `grants`, comes by adding the feature to `kit.toml` and running `mise run kit:update`.
- `mise run kit:update` writes the files of the features `kit.toml` lists.
- `panel` and `cards` share the frontend build: `frontend/`, `package.json`, `vite.config.ts` and
  the `frontend:*` tasks. The first of them brings it.
- The update adds what a feature needs to the component's `manifest.json` dependencies:
  `frontend` and `http` for a panel or cards, also `panel_custom` and `websocket_api` for a
  panel, `http` for the http feature (`DEPENDENCIES` in `tools/kit/scripts/kitlock.py`).
- With a frontend, the update adds `zip_release` and `filename` to `hacs.json`: the built files
  are not in git, so HACS installs the release zip.
- A kit test fails while one of those keys is missing.
- With `grants`, the integration draws its own editor with `<domain>/access/grants` and
  `<domain>/access/set`.
- An update keeps the features `kit.toml` lists and never takes one away.
- An update warns about kit files that none of the component's code imports.
- A kit test fails when `kit.toml` and the kit's files disagree.

More: https://marzab.github.io/ha-integration-kit/features/

## Who owns what

- The integration uses the kit's shared code, listed on the kit's pages, instead of code of its
  own.
- The kit's files: `tools/kit/`, `custom_components/<domain>/_kit/`, `tests/kit/` and
  `.github/workflows/`.
- With a frontend (a panel or cards), the kit's files also include `frontend/src/kit/`,
  `frontend/test/kit/`, `vite.config.ts` and `tsconfig.json`.
- `tests/kit/test_kit.py` fails when a kit file is edited in the component.
- `tests/kit/test_kit.py` fails when a `kit` or `_kit` folder holds a file that is not the
  kit's.
- The kit files' hashes are in `.kit-lock.json`.
- The component's own workflows sit next to the kit's in `.github/workflows/`, under other
  names.
- A change a kit file needs goes into ha-integration-kit, then `mise run kit:update`.
- Rendered from the kit's template and merged on update: `mise.toml`, `pyproject.toml`,
  `.gitignore`, `.gitattributes`.
- Small local additions to those files are fine: a requirement in the `test` group, or a
  `DEV_PORT`, `DEV_TZ` or `PANEL_PATH` of its own.
- `[[tool.mypy.overrides]]` with `ignore_errors = true` lists modules from before the kit that
  are not typed yet. A module comes off the list once it passes, and no new code goes in one.
- `ruff.toml` is the component's: it extends the kit's rules (`tools/kit/.ruff.toml`) and adds
  its own, each with a reason.
- `kit.toml` is the component's: the kit [features](features.md) it uses.
- Everything else is the integration's own: its code, manifest, translations,
  `quality_scale.yaml`, `tests/*.py`, the panel's and cards' own files in `frontend/`, README,
  CHANGELOG, `hacs.json` and the rest of `tools/`.
- `mise run kit:update` only adds to `manifest.json` and `hacs.json` the keys a kit feature
  needs: the dependencies and the zip release.
- The component's tasks are files in `tools/tasks/`; code several tasks share is a `.py` file
  there without a shebang, and its dev Home Assistant settings are in `tools/`.
- `.copier-answers.yml` records the kit version and the answers. It is not edited by hand.

More: https://marzab.github.io/ha-integration-kit/ownership/

## WebSocket commands (websocket feature)

- `_kit/websocket.py`: `@command(schema, admin=..., access=...)` makes a command from an async
  handler and its probatio schema, which holds `"type"`.
- `@command` replaces Home Assistant's three decorators per command
  (`websocket_command`, `async_response`, `require_admin`). Its handlers are typed for
  `mypy --strict`.
- An error raised in a handler is sent to the panel by Home Assistant: a `HomeAssistantError`
  with its translated message.
- `@subscription(schema, access=...)`: the handler gets `send(data)` and returns how to stop.
- When the browser went away while a subscription's handler was still setting up, the kit calls
  the returned stop function at once.
- With `access=`, a subscription's grant is checked when the panel subscribes and again after
  every change of the grants or of who they reach (`access.async_listen`). That covers a grant
  changed, a user made an admin or no longer one, and a person linked to another user.
- A subscription whose grant no longer passes ends with the refusal (`exceptions.not_allowed`)
  sent as an error, then stops.
- `async_register` registers the commands in `async_setup`.
- With a panel, `websocket_api` is in the manifest's dependencies. With cards only, `frontend`
  brings it. A component with neither lists `websocket_api` itself.
- A new component's `websocket.py` (with a panel) has one command, `<domain>/info`, registered from
  `__init__.py` by `async_register_commands`. `tests/test_panel.py` tests it in
  `test_info_command`.

More: https://marzab.github.io/ha-integration-kit/backend/websocket/

## Actions (actions feature)

- `_kit/services.py`: `@service(name, schema, response=..., admin=..., access=...)` makes an
  action from an async handler, typed for `mypy --strict`.
- `async_register(hass, DOMAIN, *actions)` registers them, in `async_setup`.
- `admin=True` refuses a user who is not an admin. A call without a user still runs, as with
  Home Assistant's own admin actions.
- `access=Need(...)` refuses a caller without the grant. A call without a user needs a grant to
  `AUTOMATIONS`.
- `loaded_runtime_data(hass, DOMAIN)` returns the loaded entry's `runtime_data`. Without a
  loaded entry it raises Home Assistant's translated error.
- In every component, with or without the feature, every action is in `services.yaml` and has a
  name in `translations/en.json`:
  `tests/kit/test_actions.py` checks both, and that `services.yaml` lists no action that is not
  registered.

More: https://marzab.github.io/ha-integration-kit/backend/actions/

## A database (database feature)

- The schema version goes up with every change older code would misread, and a test opens the
  previous format.
- `_kit/database.py`: `DatabaseAccess(hass, name=, path=)` is for a store with its own database
  file.
- `DatabaseAccess` runs every call in the executor, never in the event loop.
- `DatabaseAccess` runs one write at a time.
- `DatabaseAccess.close` waits for running calls.
- `DatabaseAccess` raises disk failures, full or read-only, as Home Assistant's translated errors
  naming `path`.
- `_kit/backup.py`: `hold_writes_during_backup` is the integration's `backup.py`. Writes are held
  while Home Assistant copies the files.
- A backup waits at most 30 s for a running write, then goes ahead with a warning rather than
  fail the user's backup.
- An entry unloaded during a backup closes its database without waiting for the backup's end.
  Closing lets the hold go, or the backup does not take it.
- The backup's end releases exactly the databases it held.
- Files the integration writes itself: a temp file in the same folder, then `os.replace`.
- `_kit/rows.py` is standard library only, plain SQL underneath, as fast as SQL written by hand.
- `_kit/rows.py` declares the tables once: `Table`, the columns `text`, `integer`, `real`,
  `time`, `day`, `flag`, `json`, `.added(version)` and `indexes`.
- `schema(...)` and `upgrades(...)` of the tables go to `open_database`.
- Rows are written with `row()` and `insert` or `upsert`, changed with `update()`, and read with
  `select()`.
- Filters are `Q("col < ?", value)`, `eq(...)` and `one_of(...)`. Values go in as parameters,
  never in the SQL text.
- The tests keep `upgrade_differences(tmp_path, SCHEMA_VERSION, *tables) == []`.
- `_kit/sqlite.py`: `open_database(path, version, schema, upgrades)` opens the integration's
  SQLite file.
- The schema version is in `PRAGMA user_version`.
- An older database is copied next to it, then upgraded in one transaction.
- A newer database is refused untouched.
- The connection uses the rollback journal and full sync, so the whole database is always in its
  one file.
- `database_info` gives diagnostics and system health the file, its size and its version.

More: https://marzab.github.io/ha-integration-kit/backend/database/

## Grants (grants feature)

- `_kit/access.py` is the `grants` feature: who may do what with the integration's own things.
- A grant is who, a level and a resource.
- Who is `person.<x>`, `EVERYONE`, `ADMINS`, `AUTOMATIONS` or `device:<id>`.
- `ADMINS` reaches every user who is an admin at the time of asking.
- `AUTOMATIONS` reaches calls without a user.
- `device:<id>` reaches a voice satellite, when Assist is asked on it without a user.
- The levels are `READ` < `CONTROL` < `EDIT`. A higher one includes the lower.
- A resource is `kind:id` or `kind:*`. Its kind is one of the `kinds` given to
  `async_setup_access`.
- Nothing granted is refused, admins included. There are no deny rules.
- `await async_setup_access(hass, DOMAIN, kinds=[...])` runs in `async_setup`. It loads the
  grants and registers the editor's commands.
- The first grants are set in `async_setup_entry` when `access.stored` is False: a new install,
  an update from a version without grants, or the integration deleted and added again. Removing
  every grant is stored too, and nothing puts them back.
  `async_setup` does not run again when the integration is deleted and added again.
- `access=Need(DOMAIN, level, lambda data: "kind:...")` works on `@command`, `@subscription`,
  `@service`, `@tool` and `@handler`.
- `access_of(hass, DOMAIN)` gives `can`, `require`, `visible` (lists), `async_set` (a new
  thing's first grants), `async_remove_resource` (a removed thing's grants) and `async_listen`.
- `access=` checks only the resource the request names. A handler that also reads or changes
  other resources checks each with `access_of(hass, DOMAIN).require(who, level, resource)`, or
  filters a list with `visible`.
- `async_listen` also fires when who the grants reach changes: a user added, removed, made an
  admin or no longer one, or a person linked to another user.
- Grants are kept in `.storage/<domain>.access`.
- Every change of the grants is logged with who made it.
- A renamed person keeps their grants.
- A removed person's grants are removed with it: Home Assistant gives its entity id to the next
  person of the same name. The removal is logged.
- Refusals use `exceptions.not_allowed` in `translations/en.json`. A bad grant sent to
  `<domain>/access/set` uses `exceptions.invalid_grant`.
- The kit has no grant editor. The panel draws its own with `<domain>/access/grants` and
  `<domain>/access/set`, which answer admins and `edit` on the resource only.
- Grants cannot protect entity states, events, files and backups, or an admin's automations.
  Entities show only counts. Events stay short.
- Every check goes through `Access.can()`. If Home Assistant gets per-user permissions of its
  own, the kit can ask Home Assistant there first and keep its table only for what Home
  Assistant cannot express.

More: https://marzab.github.io/ha-integration-kit/backend/grants/

## Assist tools (assist feature)

- `_kit/llm.py`: Assist tools live in the integration's `llm.py`. Home Assistant loads it; it
  needs no manifest dependency.
- `@tool(DOMAIN, name, description, parameters)` makes a tool named `<domain>__<name>`.
- A tool is read-only unless `writes=True`.
- `access=Need(...)` answers only someone with that grant: the asking user, or without one the
  voice satellite asked on.
- A `HomeAssistantError` raised in a tool becomes the tool's error.
- `exposed(hass, DOMAIN, llm_context)` is true only for an assistant the user exposed one of the
  integration's entities to.

More: https://marzab.github.io/ha-integration-kit/backend/assist/

## HTTP views (http feature)

- HTTP views are only for what WebSocket cannot carry: files, pictures for `<img>`, uploads and
  devices. Everything else is a WebSocket command.
- `_kit/http.py` is the `http` feature. Views subclass `View`, with `url` and
  `name = "api:<domain>:<what>"`.
- Each view method is decorated with `@handler(schema, admin=..., access=Need(...))`.
- `@handler` validates the query with the schema: a bad one is a 400. Without a schema a query
  is a 400.
- `@handler` answers refusals with 403, never 401. Home Assistant answers its own
  `require_admin` and `Unauthorized` with 401 and counts a 401 as a failed login: a "Login
  attempt failed" notification, and towards an IP ban.
- `async_register_views(hass, ...)` runs once in `async_setup`. Home Assistant cannot take a view
  away.
- The `http` feature adds `http` to the manifest's dependencies.
- A `HomeAssistantError` from a handler is answered as JSON `{message, code, placeholders}`:
  `ServiceValidationError` 400, `NotFound` 404, a refusal 403, anything else 500.
- `HttpError(status, msg)` answers any other status, untranslated.
- `<img>` and downloads get `signed_url(hass, path)` from a WebSocket command.
- `signed_url` gives the same URL to the same login and `lifetime` until half that lifetime
  (one hour by default) is over. A new signature would be a new URL, and the browser would
  download every picture again on each listing.
- The content's version goes in a signed URL's query.
- With `requires_auth = False`, `@handler` checks the login itself. An expired signature is a
  403, as in Home Assistant's image view. A failed `Authorization` header is still a 401.
- A view with `requires_auth = False` has `@handler` on every method. A kit test checks it.
- Devices use `@handler(tokens=lambda request: ...)`. A request for something that is not
  there is a 404 when logged in and a 403 otherwise.
- `tokens=` with `access=` raises `ValueError`.
- `file_response(path, name=...)` sends a file with Range requests (206), ETag and
  Last-Modified from aiohttp, and a `Content-Disposition` with `filename*=UTF-8''...`.
- `cached(request, etag, max_age=..., private=True)` returns ETag and Cache-Control headers and
  raises 304 when the request's `If-None-Match` has the ETag.
- `receive_file(request, field, folder, max_bytes=...)` streams a multipart part into a hidden
  temporary file in the target folder, on the same file system. The integration moves or
  deletes `.path`.
- `receive_file` answers 413 beyond `max_bytes`, also before reading when Content-Length says
  so. It removes the temporary file when anything fails.
- Path checks stay in the integration: which files a request may name, the names uploads get,
  what a device token opens, and what to log.

More: https://marzab.github.io/ha-integration-kit/backend/http/

## Pictures (imaging feature)

- `_kit/imaging.py` is the `imaging` feature: render a picture to a size and keep the results in an
  on-disk cache. Pillow ships with Home Assistant, so it adds no dependency.
- `render(path, width, height, fit="cover", *, use_crop=False, progressive=False)` returns JPEG
  bytes — baseline by default (the widely decodable default; some small displays, such as ESPHome's,
  decode only baseline), progressive with `progressive=True`. For a palette or another format a
  caller encodes `prepare()`'s image itself.
- `prepare(...)` returns the fitted RGB `Image.Image`, for a caller that encodes it itself (a
  display palette, another format, a progressive JPEG). `use_crop=True` reads and applies a stored
  crop (an editor convention, e.g. Adobe Camera Raw); off by default, so a consumer with no such
  crop is left uncropped and an editor can draw a new one on.
- EXIF orientation is always applied; the crop (from XMP metadata) only with `use_crop`, so a render
  is faithful. Only the read side of the metadata is here; writing it (lossless rotate and crop) is
  an editor the integration builds on top.
- `fit` is `"cover"` (exactly width x height, overhang cut) or `"contain"` (fit inside, aspect
  kept, a small source scaled up); any other value is `ImageError("picture_invalid_fit")`, and a
  width or height that is not positive is `ImageError("picture_invalid_size")`.
- A picture over `MAX_PIXELS` (50 MP) is `ImageError("picture_too_large", limit=...)`; a JPEG is
  decoded reduced before the check, so an oversized JPEG that scales down renders instead.
- `ImageError(key, **placeholders)` carries a translation key, not a message. Keys and
  placeholders: `picture_unreadable` (name, error), `picture_too_large` (name, megapixels, limit),
  `picture_invalid_fit` (fit, allowed), `picture_invalid_size` (width, height). The integration's
  runtime maps it to a translated Home Assistant error; `translations/en.json` has each key it
  surfaces under `exceptions`.
- `VariantCache(directory, limit_bytes)` (in `_kit/variants.py`, the shared cache brought by
  imaging or the video feature) keeps one JPEG per (source path, size, mtime, width, height,
  fit[, extra], version), aged out least-recently-used within the budget. A budget of 0 turns it
  off; size it above the working set or a repeating scan thrashes.
- `render_variant(cache, source, w, h, fit="cover", *, use_crop=False, progressive=False, extra="", store=True)`
  is the one call for the common case: it computes the key (folding imaging's `VERSION`) and renders
  for you (no repeating of source/size/fit), with `use_crop` and `progressive` folded into the key.
  A concurrent burst for one key renders once.
- `cache.get(source, w, h, fit, make, extra="", *, store=True, version="1")` returns a
  `Variant(data, key, hit)` from the cache or made by `make()` now; use it when the variant is not
  `render()`'s plain output. `store=False` makes it without storing (one-off pictures); `extra`
  adds to the key; `version` is the producer's own (imaging passes its `VERSION`). A missing source
  is `ImageError("picture_unreadable")`, as with `render()`.
- The cache removes only files named like its own (a 64-hex `.jpg`) and its own temp files;
  `usage()`, `evict(keep=...)` and `clear()` manage it. Keep it under `.cache/<domain>/` so backups
  skip it and the integration's removal clears it.
- Each producer folds its own `VERSION` into the key through `version=`; bump imaging's `VERSION`
  when `render()` output changes, so old imaging variants age out and browsers fetch the new picture
  at a new key, while another producer's (video's) variants in the same cache are untouched.
- The module does not import Home Assistant and does not import `pillow_heif`. For HEIC a component
  adds `pillow-heif` to the manifest (and pins it in the test group) and calls
  `pillow_heif.register_heif_opener()` once at setup; without it a HEIC is `picture_unreadable`.

More: https://marzab.github.io/ha-integration-kit/backend/imaging/

## Video (video feature)

- `_kit/video.py` is the `video` feature. The reading half (`inspect`, `still_image_time`) is
  standard library only — no ffmpeg, no Home Assistant, no dependency. The deriving half (`poster`,
  `transcode`, `motion`) runs ffmpeg; the feature adds `ffmpeg` to the manifest's dependencies.
- `inspect(path)` returns a `VideoInfo(content_type, brand, codec, width, height, duration,
  created, rotation)`, read from `ftyp`/`mvhd`/`tkhd`/`stsd` without decoding a frame. `content_type`
  is `video/quicktime` or `video/mp4`; `codec` is the sample format (`avc1` H.264, `hvc1`/`hev1`
  HEVC); `width`/`height` are display pixels (swapped for a 90/270 rotation); `created` is a UTC
  datetime or `None`; `rotation` is the track-header matrix's quarter-turn (0/90/180/270, else 0).
- `inspect` raises `VideoError(key, **placeholders)` — a translation key, like imaging's
  `ImageError`: `video_unreadable` (name, error) for a file that is not a readable video,
  `video_too_large` (name, limit) over `MAX_BYTES` (2 GiB). Put each key under `exceptions` in
  `translations/en.json`.
- `still_image_time(path)` returns the Live Photo hero-frame time in seconds, or `None`. The hero
  frame is marked by the sample POSITION (presentation time) of the metadata sample carrying
  `com.apple.quicktime.still-image-time`, not by its value (a `0xFF` sentinel). It reads the key
  from the `mebx`/`keys` sample description and the sample's time from `stts`/`stsz`/`stsc`/`stco`,
  then maps that media time through the track's edit list (`edts`/`elst`) onto the movie timeline —
  so a real iPhone Live Photo, whose single sample is positioned by a leading empty (dwell) edit,
  reads the dwell's duration as the hero time, not 0.
- `still_image_time` never guesses and never raises: a plain clip or a metadata-track layout it
  does not recognise is `None`. Writing `still-image-time` (the hero-frame editor) is the
  integration's, built on top of this read side.
- `ffmpeg_binary(hass)` returns the ffmpeg binary from Home Assistant's ffmpeg integration
  (`get_ffmpeg_manager(hass).binary`); it is the only Home Assistant import, lazy, so the reading
  half imports without Home Assistant. Pass it to `poster`/`transcode`/`motion`. They block (they
  run ffmpeg), so a Home Assistant caller runs them in the executor.
- `poster(cache, source, ffmpeg, width, height, *, at=None, store=True, ignore_editlist=False)`
  renders a baseline-JPEG still at `width`x`height` (cover), `at` defaulting to `still_image_time()`
  else the clip midpoint; a non-positive size is `video_invalid_size`. `ignore_editlist=True` grabs
  on the media timeline, so a trimmed clip's frames outside its presented window are reachable (an
  editor's scrubber); it is a distinct cache key from the default.
- `transcode(cache, source, ffmpeg, *, long_edge, crf, maxrate=None, store=True)` makes a faststart
  H.264/MP4 at a caller-chosen long edge and CRF (clamped to generic cost guards ~144..2160 px and
  0..51), optional bitrate cap; size/quality/cap are in the key. The caller sets the `video/mp4`
  content type from the `Variant`.
- `transcode_tier(cache, source, ffmpeg, tier="preview", *, store=True)` is the thin convenience
  over `transcode` for a shared `TIERS` preset — `preview` (≤ 480, low bitrate) or `full` (≤ 1080).
  A name not in `TIERS` is `video_invalid_tier`. Presets are shared values, not single-consumer
  policy; a one-off size goes to `transcode` directly.
- `motion(cache, source, ffmpeg, *, width, height, fps=None, count=None, start=0.0, duration=None,
  store=True, ignore_editlist=False)` returns a `Motion` of baseline-JPEG frames sampled from the
  clip at the caller's size. Give exactly one of `fps` (a real-time loop) or `count` (an
  evenly-spaced filmstrip); both or neither is `video_invalid_motion`. All args clamped to cost
  guards. `ignore_editlist=True` samples on the media timeline (a trimmed clip's full range), a
  distinct cache key. `Motion.frame(i)` is one frame; it is a SEQUENCE, never a container. Panel
  geometry (tile size, fps) lives at the edge.
- An ffmpeg failure is `video_transcode_failed` (name, error). Put `video_transcode_failed`,
  `video_invalid_tier`, `video_invalid_size` and `video_invalid_motion` under `exceptions` in
  `translations/en.json`.
- Posters, transcodes and motion frames share imaging's on-disk `VariantCache` (`_kit/variants.py`,
  brought by imaging or video), single-flight (a burst for one key runs ffmpeg once); each producer
  folds its own `VERSION` (video's is `VIDEO_VERSION`), so one producer's change never evicts
  another's variants.

More: https://marzab.github.io/ha-integration-kit/backend/video/

## Connection

- `_kit/connection.py` (`connection` feature): `ConnectionFlow` is the config flow, with
  `CONNECTION` (the user step's probatio schema) and `async_connect(data) -> Connected(unique_id,
  title)`, which raises `InvalidAuth`, `CannotConnect` or `WrongAccount` (the token works but
  cannot see what the entry uses: the form shows `wrong_account`).
- After the user step's check the flow calls `async_connected(data, connected)`, which adds the
  entry; override it to go on with the integration's own steps.
- The user step adds one entry per account (the unique id); reauth asks only for the secret
  fields; reconfigure shows every field and keeps a secret left empty; both abort with
  `wrong_account` for another account, then save and reload.
- `ConfigEntryAuthFailed` raised in setup or by a coordinator starts reauth.
- A new component with the feature has `api.py`, a coordinator, a sensor and their tests;
  `tests/conftest.py` answers the client with `aioclient_mock`.

More: https://marzab.github.io/ha-integration-kit/backend/connection/

## Polling

- `_kit/coordinator.py` (`connection` feature): `KitCoordinator[T]` is `DataUpdateCoordinator`
  for one config entry: `KitCoordinator(hass, entry, name=, update_interval=, backoff=, quota=)`.
- After a failure it tries again sooner (`Backoff`: 30 s doubling up to an hour, with jitter),
  never later than the normal update, also without an interval; not after
  `ConfigEntryAuthFailed`.
- `UpdateFailed(retry_after=...)`, logging an outage once and its end once, and reauth on
  `ConfigEntryAuthFailed` are Home Assistant's own.
- `Quota(calls, per)` pauses polling when used up, keeps the entities' values, logs once per
  window and keeps the count in `.storage/<domain>.<entry id>.quota`
  (`quota_store_key(domain, entry_id)` for `async_remove_entry`).

More: https://marzab.github.io/ha-integration-kit/backend/polling/

## Options

- `_kit/options.py`: `OptionsFlowMenu` is `OptionsFlowWithReload` with `STEPS: ClassVar[Mapping[str,
  Any]] = {step id: schema}`; `async_get_options_flow` returns it.
- One step: Configure shows its form and saves. Several: a menu of the steps and `save`; Save stores
  every step's changes at once, closing the dialog keeps nothing.
- Schemas are `probatio` with selectors and `section`, as Home Assistant's own flows.
- `async_validate(step_id, user_input)` returns errors from `options.error`; `schema(step_id)`
  builds a form from state.
- The entry reloads when the options change: no update listener, or Home Assistant refuses to
  save the options.
- A step that is not one form: its own `async_step_<name>` method, its name in `STEPS`, and
  `return await self.async_step_init()` at its end.
- `entry.options` is empty until the user saves once: read each option with its default.
- Connection settings (host, token) are `async_step_reconfigure` and `async_step_reauth`, not
  options.
- Every flow step a test shows needs its texts in `translations/en.json` (fields, sections, menu
  options, errors, aborts, translated selector options); the test fails and names what is
  missing.

More: https://marzab.github.io/ha-integration-kit/backend/options/

## Saved data

- `_kit/store.py`: `VersionedStore[T]` is Home Assistant's `Store` with `VERSION`,
  `MINOR_VERSION` and `UPGRADES: ClassVar[Upgrades] = {(major, minor): step}`; construct it with
  `(hass, key)`.
- A minor version only adds; a major version changes the shape. Never bump the major for an
  addition: older releases refuse the file.
- An upgrade copies the file to `.storage/<key>.v<major>.<minor>.<time>` first and stops when
  the copy cannot be read back.
- A newer major version raises `StoreTooNew` (translated `store_too_new` in
  `translations/en.json` exceptions) and the store writes nothing.
- A newer minor version loads unchanged: save with `keep_unknown(loaded, data)` so keys this
  release does not know stay; do not rebuild the data from dataclasses on every load.
- A step must leave data already in its shape unchanged (an older release saves newer data back
  with its older minor version).
- Each store keeps `tests/fixtures/stores/<Class>/v<major>.<minor>.json` for every version (the
  kit's own in `tests/kit/fixtures/stores/`); `tests/kit/test_store.py` fails without them.

More: https://marzab.github.io/ha-integration-kit/backend/store/

## Diagnostics

- `_kit/diagnostics.py`: `diagnostics.py` returns `entry_diagnostics(hass, entry,
  to_redact=TO_REDACT, data=...)` and `device_diagnostics(hass, entry, device, to_redact=TO_REDACT)`. They use Home
  Assistant's `async_redact_data`, `device_entry_as_dict` and `entity_entry_as_dict`.
- `data` is what the integration knows about its own state (counts, versions, the last update),
  never the user's data. With the database feature, `_kit.sqlite.database_info` gives the file's
  size and version.
- Keys in `REDACT` and `TO_REDACT` are redacted at any depth; the values of keys in `SECRETS` and
  `TO_REDACT` are replaced wherever they appear.
- `secret_fields(schema)` lists a flow form's secret fields: password text selectors and `SECRETS`
  keys, sections included.
- `tests/kit/test_diagnostics.py` fails when a secret field of the config or options flow's first
  form (each step of a menu) shows in the entry's or a device's download: add the key to
  `TO_REDACT`.

More: https://marzab.github.io/ha-integration-kit/backend/diagnostics/

## Backend utilities: Entities (entities feature)

- `_kit/entity.py`: `RefreshingEntity` is an entity refreshed from the integration's own store
  after changes.
- `RefreshingEntity` refreshes at once, then at most once per cooldown (a second) during a burst
  of changes.
- `RefreshingEntity` waits for a running refresh before the entity goes away.
- Data polled from a device or service uses Home Assistant's `DataUpdateCoordinator`.
- `_kit/renames.py`: `async_track_renames(hass, entry, domains, action)` calls
  `action(old, new)` when the user renames an entity of those domains.
- Anything that stores entity ids rewrites them in the rename action, or it points at an id that
  no longer exists: its database, its options, and its own entities' unique ids with
  `async_rename_unique_ids`.

More: https://marzab.github.io/ha-integration-kit/backend/utilities/#entities

## Backend utilities: Errors users see

- Errors users see are translated: `ServiceValidationError` or `HomeAssistantError` with
  `translation_domain=DOMAIN`, a `translation_key` from `exceptions` in `translations/en.json`
  and `translation_placeholders`.
- Repair issues use `issues.<key>`, with a title and a description.

More: https://marzab.github.io/ha-integration-kit/backend/utilities/#errors-users-see

## Backend utilities: When the integration is deleted

- `_kit/remove.py`: `async_remove_entry` calls `async_remove_data(hass, entry,
  entry_stores=..., entry_folders=..., stores=..., kept=...)`.
- Home Assistant asks before it deletes the integration, then calls `async_remove_entry`.
- An entry's own Store keys and folders under `.cache/<domain>/` go with that entry.
- `.cache/<domain>/`, `stores` and the grants go with the last entry. Ignored discoveries do not
  count.
- A database of people's records is `kept`, never removed. The log says where it stays.
- A Store saved with `async_delay_save` is passed as the `Store` object (its pending save is
  dropped), not its key.
- Nothing outside `.storage/<domain>.*` and `.cache/<domain>/` is removed. Anything else, and a
  key with `/`, `\` or `..`, raises `ValueError`.
- The frontend version a page still uses stays until Home Assistant restarts.
- What the integration can rebuild or only it uses is removed: caches, its own state in
  `.storage`, per-entry files.

More: https://marzab.github.io/ha-integration-kit/backend/utilities/#when-the-integration-is-deleted

## The panel (panel feature)

- `_kit/panel.py` holds `Panel`, `async_serve_frontend`, `async_register_panel` and
  `async_remove_panel`.
- `unversioned=True` on a `Panel` also serves its files at a fixed URL.
- A new component's `__init__.py` defines `PANEL = Panel(domain=DOMAIN, element=..., title=...,
  icon=...)`. In `async_setup_entry` it calls `version = await async_serve_frontend(hass, PANEL)`,
  then `await async_register_panel(hass, PANEL, version)`.
- `async_serve_frontend` serves the files under a content hash, so the URL changes with the
  content and a browser never runs an old build.
- Registering the panel again with another `require_admin` (`dataclasses.replace(PANEL,
  require_admin=...)`) changes who sees it at once.
- Panels are built on `KitPanel` from `frontend/src/kit/`. It draws the toolbar, with the menu
  button on phones, calls `firstHass()` once and shows errors from `callWS()`.
- The menu button gets `hass` and `narrow`, as in Home Assistant's own panels.
- Toolbar parts go in `KitPanel`'s hooks: `renderActions()`, `renderToolbarStart()`, `heading()`,
  `renderTabs()`. An overridden `render()` is only for a layout of its own.
- HACS replaces the integration's folder while Home Assistant keeps running. A page opened before
  an update still runs the old build, which loads its lazy parts (`chunks/`) later.
- `async_serve_frontend` serves each version from a copy of its own, made in the executor, in
  Home Assistant's configuration folder under `.cache/<domain>/frontend/<version>/`. Home
  Assistant's backups leave that folder out.
- The copies of the last three versions (`KEEP_VERSIONS`) are kept and served, also after a
  restart. Older copies are removed. Nothing else in that folder is touched.
- When no copy can be made, such as on a read-only folder or a full disk,
  `async_serve_frontend` logs a warning and serves the integration's folder.
- The frontend's files are linked with `module_url()`, not from the integration's folder.
- Elements are Home Assistant's own where the kit has one: `<ha-button>`, `<ha-icon-button>`,
  `<ha-switch>`, `<ha-checkbox>`, `<ha-slider>`, `<ha-input>`, `<ha-select>`, `<ha-dropdown>`
  with `<ha-dropdown-item>`, `<ha-tab-group>` with `<ha-tab-group-tab>`, `<ha-dialog>` with
  `<ha-dialog-footer>`, `<ha-split-panel>`, `<ha-tooltip>`. Each is imported from
  `./kit/ha/<name>.js`.
- Every other element is Web Awesome's (`<wa-select>`), imported from
  `@home-assistant/webawesome/dist/components/<name>/<name>.js`. Native `<input>` is not used;
  a native `<button>` takes `buttonStyles`.
- Web Awesome is at the version Home Assistant's frontend uses (`@home-assistant/webawesome`).
- The kit's `ha-*` elements are Home Assistant's own source, copied whole from the frontend version
  the kit pins (`frontend_version` in `copier.yml`). They have the same properties, attributes,
  events, slots, methods, behaviour and look as in Home Assistant.
- `ha-button` is Web Awesome's button with Home Assistant's look and a brand colour by default.
  `ha-dialog` is a Web Awesome dialog with Home Assistant's header, close button and footer.
- The kit carries an `ha-*` element only when it can be copied whole: its file and the Home
  Assistant files it needs, each as it is. The copy changes only decorators (into the calls
  TypeScript makes for them), import paths and element names.
- Where a copy needs only part of a Home Assistant file, a kit file in
  `frontend/src/kit/ha/internal/` stands in for it.
- `internal/context.ts` stands in for `src/data/context`: the two contexts the elements read
  (translations for "Close", the app's settings), under Home Assistant's keys. On Home
  Assistant's page its own providers answer them. Elsewhere they give the English text.
- `internal/types.ts` stands in for `src/types`: the parts of Home Assistant's types the copies
  use.
- `internal/sortable.ts` stands in for `src/resources/sortable`: Home Assistant's file, with the
  type declaration of SortableJS it has elsewhere.
- What the copied elements are built from is copied too and registered under its Home Assistant
  name: `ha-svg-icon`, `ha-dialog-header`, `ha-picker-field`, `ha-combo-box-item`,
  `ha-row-item`, `ha-ripple`, `ha-input-helper-text`.
- `ha-select`'s field shows Home Assistant's `ha-icon` only for an `icon` it never sets, so
  `ha-icon` is not copied.
- The copies use the npm packages Home Assistant's do (`@lit/context`, `@lit-labs/observers`,
  `memoize-one`, `sortablejs`), in the panel's `package.json`.
- Home Assistant moves its toast stack (`hass-notification`) into the topmost open modal dialog,
  because a modal dialog makes the rest of the page inert.
- Home Assistant knows which dialogs are open from a list inside its own code
  (`src/common/dom/open-modals.ts`). Nothing outside its bundle can reach that list: there is no
  event and nothing on `window`.
- The kit's `ha-dialog` keeps its own list, for the integration's dialogs only. That is why toasts
  stay behind it.
- Home Assistant's page has its own copy of these elements under the same names, and a name can
  be registered only once per page.
- The build renames every `wa-*` and kit `ha-*` element to the integration's own name, in Web
  Awesome's files and in the panel's code alike: in agenda's built panel `<ha-button>` is
  `<agenda-ha-button>` and `<wa-icon>` is `<agenda-wa-icon>`.
- The build fails when a plain name is left in a tag, a lookup such as `querySelector`, or a
  registration.
- Element names are written literally. `"wa-" + name`, or a name right after a `${...}`, is not
  renamed.
- Events (`@wa-show`) keep their names. Home Assistant's other `ha-*` elements (`ha-menu-button`)
  are not renamed. Tests use the plain names.
- Icons are `import { mdiX } from "@mdi/js"` with `<wa-icon .path=${mdiX}>`, not icon names as
  strings.
- The kit's `wa-icon` draws `.path` and Web Awesome's own icons as MDI, with nothing to fetch.
- Styles are in `css` blocks (`` static styles = [KitPanel.styles, css`...`] ``), where the build
  renames element names.
- The build does not rename element names in CSS selectors inside plain strings
  (`unsafeCSS(TEXT)`, a `<style>`'s text). It warns about each one. Such rules select by class.
- Colours come from Home Assistant's theme variables (`var(--primary-text-color)`, `cardStyles`).
- The kit carries the theme variables of the Home Assistant frontend it is built for, in
  `frontend/src/kit/ha-theme.ts`, generated by `tools/ha_theme.py`.
- `KitPanel` sets on the panel only the variables the page does not have, so a theme or the
  current Home Assistant keeps control of everything it sets. It does that with
  `ThemeController`.
- Other Lit elements of the integration take the theme variables with
  `new ThemeController(this, () => this.hass?.themes)`.
- `ThemeController` looks up what the page lacks once per page, theme and light or dark, not once
  per element. It sets the variables again when the user switches between light and dark.
- The frontend tasks run `npm ci` from `package-lock.json`, or `npm install` when the lock is
  missing or behind `package.json` (a dependency it lacks, or an older file). `npm install`
  updates `package-lock.json`, which is committed.
- Built files are not committed. `mise run dev:install` builds them for the dev Home Assistant;
  a release ships them in `<domain>.zip`.
- `mise run dev:panel` fails when an element the panel uses is not loaded.

More: https://marzab.github.io/ha-integration-kit/frontend/panel/

## Dashboard cards (cards feature)

- Each card is a `KitCard` (`frontend/src/kit/kit-card.ts`) in
  `frontend/src/cards/<name>-card.ts`. `frontend/src/<domain>-cards.ts` only registers the
  cards, with `registerCard()`.
- `KitCard`'s parts: static `grid`, `cardSize`, `assertConfig`, `getStubConfig`; the methods
  `renderContent()`, `header()`, `firstHass()` and `callWS()`.
- A card's tag is `<domain>-<name>-card`. It does not change after a release: dashboards store
  `custom:<tag>`.
- The editor comes from `getConfigForm()` with `configForm(schema, TEXTS)`. A custom editor is
  loaded with `import()` in `getConfigElement()`.
- A new component's `__init__.py` loads the cards on every page: `async_setup_cards` in
  `async_setup_entry`, `async_remove_cards` in `async_unload_entry` (`_kit/cards.py`). There are
  no Lovelace resources: nobody adds one, and an update reaches the browsers at once.
- `async_setup_cards` takes the panel's `Panel`, or `Frontend(domain=DOMAIN)` for cards without a
  panel.
- A dashboard cast to a Chromecast shows the cards as missing: the Cast receiver does not load
  them.
- Grid columns are multiples of 3. Colours come from Home Assistant's theme variables.
- `mise run dev:card` shows the cards after a change.

More: https://marzab.github.io/ha-integration-kit/frontend/cards/

## Frontend utilities (panel feature)

- Dates go through `dates.ts`. `loc(hass)` follows the user's profile: time zone, 12 or 24 hours,
  `firstDay` for `weekStart`, the order for `formatDateNumeric`.
- Texts go through `translator()` from `i18n.ts`, with English as the fallback for each key and
  each language's plural forms (`clicks_one`, `clicks_two`, `clicks_few`, ...).
- Shared looks are in `styles.ts`: `cardStyles` and `buttonStyles`.
- Field events go through `fields.ts`: `valueOf(ev)`, `checkedOf(ev)`, and `options(list)` for a
  `wa-select`.
- `ev.target.value` is `null` for an empty `wa-input`; `valueOf(ev)` gives `""`.
- `fillTheme()` (`ha-theme.ts`) sets the lacking theme variables once on any element, without
  `ThemeController`'s per-page cache.
- Buttons, fields, menus and dialogs are Web Awesome elements and Home Assistant's `ha-*`
  versions of them (see the panel page and `Elements`).
- Frontend tests are in `frontend/test/` (Vitest, happy-dom), using `fakeHass()`, `mount()` and
  `settle()` from `frontend/test/kit/`.

More: https://marzab.github.io/ha-integration-kit/frontend/utilities/

## Tasks

- Every command is a mise task (`mise tasks` lists them); arguments after `--` go to the task.
- `mise run check` is what CI runs: lint (with zizmor on the workflows), types, tests, the
  frontend's (panel or cards) types, build and tests, and the component's own `check:<name>`
  tasks.
- `check:<name>` tasks run after the kit's checks, with the tools from the component's
  `mise.toml`, such as a second test suite, a linter or `tofu validate`.
- `mise.toml` registers two task folders: `tools/kit/` (the kit's tasks, its files) and
  `tools/tasks/` (the component's own). The folder is the prefix: `tools/kit/dev/up` is
  `dev:up`, `tools/tasks/e2e/mobile.py` is `e2e:mobile`.
- The component's own tasks are executable Python files in `tools/tasks/` starting with
  `#!/usr/bin/env -S uv run --no-project --quiet python` and `# MISE description="..."` (at
  most 60 characters).
- mise reads the `uv run` shebang on Windows too, so every task runs on Linux, macOS and Windows.
- There are no `.toml` files in `tools/kit/` or `tools/tasks/`.
- mise drops `.py` from a task's name only when no other task has that name.
- A module several tasks share has no shebang and no execute bit.
- `tools/kit/scripts/kit.py`: `kit.run(*command)` fails on an error and finds `npm.cmd` and the
  like on Windows. With the dev feature, `devenv` and `devha` are there too.
- `mise.toml` sets `UV_PROJECT_ENVIRONMENT` to the component's `.venv`, unless it is already set
  when mise starts.

More: https://marzab.github.io/ha-integration-kit/tasks/

## The dev Home Assistant

- The dev Home Assistant (`dev` feature) is the only one the tasks touch: `mise run dev:up`,
  `mise run dev:install` (adds the integration through its config flow, answers from
  `tools/dev-flow.json`), `dev:token`, `dev:panel`, `dev:card` (cards on a dashboard),
  `dev:screenshot`, `dev:logs`.
- Its files are in `.dev/`. It runs in Docker from `tools/kit/compose.yaml`. Hosts get the
  integration through their own tooling.
- Users: dev/dev (owner, admin) and user/user (not an admin, `person.user`).
- `--user user` works on `dev:token`, `dev:panel`, `dev:card` and `dev:screenshot`;
  `DevHA(user="user")` in a script.
- The kit's first `configuration.yaml` has no `default_config`, which would add some twenty
  integrations (discovery, cloud, the recorder with history and logbook, energy, mobile app) to
  the sidebar, the log and every screenshot.
- Home Assistant loads its UI, Settings, people, backups and Assist anyway, and the manifest's
  dependencies load themselves.
- Onboarding's own integrations (Google Translate, Met, Radio Browser, Shopping List) are removed
  right after it.
- `tools/compose.yaml` is added to the kit's compose file. `DEV_COMPOSE_EXTRA` adds overlays for
  one run.
- Scripted checks use `tools/kit/scripts/devha.py` (`DevHA()`, `Checks`) after
  `devenv.prepare()`, not a client of their own; browser checks run through
  `devenv.playwright(script, *args)`.

More: https://marzab.github.io/ha-integration-kit/dev/

## Testing

- Python 3.14. Every signature is typed and `mypy --strict` passes.
- `ruff format` and `ruff check` are clean, with a line length of 100.
- `manifest.json` requirements are also pinned, at the same version, in the `test` group of
  `pyproject.toml`. A kit test checks it.
- A pin Home Assistant has too (its integrations' requirements, the frontend, its constraints) is
  the same version as Home Assistant's. A kit test checks it.
- `tests/conftest.py` loads `tests.kit.plugin`. Custom integrations are enabled in every test
  that uses `hass`.
- `domain`, `config_entry` and `setup_entry` are ready. `entry_data`, `entry_options` and
  `entry_subentries` are overridden to change the entry; `entry_subentries` is a list of
  `subentry(type, title, data)` from `tests.kit.plugin`.
- Tests cover behaviour at public boundaries (the config flow, entities, actions, WebSocket
  commands, views), not internals.
- Near-identical tests are one parametrized table.
- Only external I/O is mocked. No test exists just for coverage.
- Tests use no network and no sleeping.
- A bug fix starts with a failing test.
- A test that runs over 30 seconds fails (pytest-timeout).
- pytest runs asyncio in debug mode: a blocking call or a slow callback in the event loop is
  reported. The fix is `hass.async_add_executor_job`, not silencing it.
- Kit tests check brand images, translations (same keys and placeholders in every language),
  translated exceptions and repair issues, actions in `services.yaml`, pins against Home
  Assistant's, `hacs.json`'s minimum, and `kit.toml` against the kit's files.
- Kit tests check what the kit's files need in the component's own `manifest.json`
  (dependencies) and, with a frontend, in `hacs.json` (`zip_release`, `filename`).
  `mise run kit:update` adds those.

More: https://marzab.github.io/ha-integration-kit/testing/

## Releases and CI

- Data written by a newer version is never read by an older one.
- Home Assistant refuses a config entry with a newer major `VERSION`, and `Store` data with a
  newer major version. Minor versions are for changes older code can read.
- `VERSION` or the schema version goes up with every change older code would misread, and a test
  opens the previous format.
- `mise run release` is the only way the version changes. It changes `manifest.json`, commits,
  tags and pushes the tag in the same push, after confirmation.
- Pre-releases use Home Assistant's style (`1.2.0b1`, `1.2.0rc1`). From a stable version, `beta`
  and `rc` start one of the next minor version.
- A release is made from the default branch (origin's, else `main`), up to date with origin.
  `-- --branch` releases a fix from another branch, and that tag is not made the latest.
- A detached HEAD is never released.
- The release workflow runs CI on the tag, builds `<domain>.zip` with read access only, and
  publishes the GitHub release in a separate job that runs nothing else.
- Extras and version stamps are in `[tool.kit.release]` in `pyproject.toml`.
- There is no Windows job: Home Assistant's test dependencies do not all build on Windows. The
  kit's own CI runs a generated component's tasks there (setup, `mise tasks`, lint, release,
  `kit:status`).
- `.gitattributes` keeps text files LF in every checkout.
- Actions are pinned by commit, except hassfest and the HACS action, which follow their
  branches. zizmor audits the workflows in `mise run lint`.
- `mise run kit:ha -- <version> [--min <version>]` moves tests and the dev Home Assistant to
  another release; `-- beta --trial` only runs the tests on the newest beta.
- A change Home Assistant can see is also checked with `mise run hassfest`, and with
  `mise run dev:install` (plus `mise run dev:panel` with a panel) against the dev Home Assistant.

More: https://marzab.github.io/ha-integration-kit/release/

## Before you finish

`mise run check` passes. With a change Home Assistant can see, also run `mise run hassfest`, and
`mise run dev:install` (plus `mise run dev:panel` with a panel) against the dev Home Assistant.
