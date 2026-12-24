"""Add the integration to the dev Home Assistant once it is up (after a restart).

Usage: dev_install.py <base URL> <domain>

Waits for Home Assistant, onboards it as dev/dev on first use and, when it has no config entry
for the domain yet, goes through the config flow: each form step is submitted with its fields'
defaults, overridden by the step's answers in tools/dev-flow.json. A step with a required field
that has neither is left for the browser: the link to finish it is printed.

tools/dev-flow.json is either the config flow's answers (a list, one object per step, in order)
or, with subentries, an object:

    {"config": [{...step 1...}], "subentries": {"inbox": [[{...}], [{...}, {...}]]}}

one list of step answers per subentry of that type, added to the first entry in that order. On a
rerun only the ones it does not have yet are added (an entry with 1 inbox gets the second), so
it can run after every restart. Only for the dev Home Assistant.
"""

from __future__ import annotations

import json
from pathlib import Path
import sys
import time
from typing import Any

from devha import WAIT, DevHA, HAError

ANSWERS = Path("tools/dev-flow.json")
# Home Assistant writes config entries to disk a second after a change; a restart right after
# (the next `mise run dev:install`) loses what it had not written yet.
SAVED = 2.0


def wait_known(ha: DevHA, domain: str) -> None:
    """Until the integration's code is known to Home Assistant (it loads after the restart)."""
    deadline = time.monotonic() + WAIT
    while True:
        try:
            handlers = ha.get("/api/config/config_entries/flow_handlers")
        except HAError, OSError:
            handlers = []
        if domain in handlers:
            return
        if time.monotonic() > deadline:
            raise SystemExit(f"install: {domain} did not load; see mise run dev:logs")
        time.sleep(2)


def settled_entries(ha: DevHA, domain: str) -> list[dict[str, Any]]:
    """The domain's config entries once none is still being set up (Home Assistant starts them
    after it is up, so right after a restart they read not_loaded for a moment)."""
    deadline = time.monotonic() + WAIT
    while True:
        entries = ha.entries(domain)
        pending = [e for e in entries if e["state"] in ("not_loaded", "setup_in_progress")]
        if not pending or time.monotonic() > deadline:
            return entries
        time.sleep(1)


type Steps = list[dict[str, Any]]


def read_answers(path: Path = ANSWERS) -> tuple[Steps, dict[str, list[Steps]]]:
    """tools/dev-flow.json: the config flow's answers and the subentries' (by type)."""
    raw: Any = json.loads(path.read_text()) if path.is_file() else []
    if isinstance(raw, list):
        return raw, {}
    if not isinstance(raw, dict) or set(raw) - {"config", "subentries"}:
        raise SystemExit(f"{path}: a list of step answers, or {{config, subentries}}")
    return raw.get("config", []), raw.get("subentries", {})


def add(ha: DevHA, domain: str, answers: Steps) -> str:
    result = ha.add_entry(domain, answers)
    if result["type"] == "create_entry":
        return f"added {domain}: {result.get('title', domain)}"
    if result["type"] == "abort":
        return f"{domain}: the config flow stopped: {result.get('reason')}"
    link = f"{ha.base}/config/integrations/dashboard/add?domain={domain}"
    errors = f" ({result['errors']})" if result.get("errors") else ""
    return f"{domain} needs input{errors}: finish it at {link} or answer it in {ANSWERS}"


def add_subentries(ha: DevHA, entry_id: str, wanted: dict[str, list[Steps]]) -> list[str]:
    """The subentries of dev-flow.json the entry does not have yet (by count per type)."""
    if not wanted:
        return []
    have: dict[str, int] = {}
    for sub in ha.subentries(entry_id):
        have[sub["subentry_type"]] = have.get(sub["subentry_type"], 0) + 1
    done = []
    for kind, subentries in wanted.items():
        for answers in subentries[have.get(kind, 0) :]:
            result = ha.subentry(entry_id, kind, answers)
            if result["type"] != "create_entry":
                errors = f" {result['errors']}" if result.get("errors") else ""
                reason = result.get("reason") or result.get("step_id")
                done.append(f"{kind}: the subentry flow stopped at {reason}{errors}")
                break
            done.append(f"added {kind}: {result.get('title', kind)}")
    return done


def main(base: str, domain: str) -> int:
    ha = DevHA(base)
    ha.wait_up()
    ha.login()
    wait_known(ha, domain)
    config, subentries = read_answers()
    entries = settled_entries(ha, domain)
    changed = False
    if entries:
        states = ", ".join(f"{e['title']} ({e['state']})" for e in entries)
        print(f"{domain} reloaded: {states}")
        ok = all(e["state"] == "loaded" for e in entries)
    else:
        print(add(ha, domain, config))
        entries = settled_entries(ha, domain)
        ok, changed = True, bool(entries)
    added = add_subentries(ha, entries[0]["entry_id"], subentries) if entries else []
    for line in added:
        print(line)
    if changed or added:
        time.sleep(SAVED)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1], sys.argv[2]))
