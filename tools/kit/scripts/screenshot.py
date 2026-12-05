"""Screenshot a page of the dev Home Assistant in Chromium, logged in as dev/dev.

Usage: screenshot.py <path> [out.png] [--dark] [--width W] [--height H] [--full] [--wait S]
                     [--click CSS ...] [--user dev|user]
(through `mise run dev:screenshot`, with Playwright in a throwaway environment)

Default out: .dev/screenshots/<path>.png. Errors the page logs are printed (the exit code is 1
then), so it doubles as a quick check of a page.
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import sys

from devha import USERS, DevHA
from playwright.sync_api import sync_playwright


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("path", help="e.g. /config/integrations or /my-panel?tab=x")
    parser.add_argument("out", nargs="?", type=Path)
    parser.add_argument("--dark", action="store_true")
    parser.add_argument("--width", type=int, default=1280)
    parser.add_argument("--height", type=int, default=800)
    parser.add_argument("--full", action="store_true", help="the whole page, not the viewport")
    parser.add_argument("--wait", type=float, default=2.0, help="seconds after loading")
    parser.add_argument("--click", action="append", default=[], help="click before the shot")
    parser.add_argument(
        "--user", choices=sorted(USERS), default="dev", help="user: the non-admin user/user"
    )
    args = parser.parse_args(argv)
    path = "/" + args.path.lstrip("/")
    out = args.out or Path(".dev/screenshots") / (re.sub(r"\W+", "-", path).strip("-") + ".png")
    out.parent.mkdir(parents=True, exist_ok=True)
    ha = DevHA(user=args.user)
    ha.wait_up()
    tokens = json.dumps(json.dumps(ha.browser_tokens()))
    errors: list[str] = []
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=os.environ.get("CHROMIUM") or None)
        page = browser.new_page(
            viewport={"width": args.width, "height": args.height},
            color_scheme="dark" if args.dark else "light",
        )
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.on("console", lambda m: m.type == "error" and errors.append(m.text))
        # The frontend reads its tokens from localStorage before it would ask to log in.
        page.add_init_script(f"localStorage.setItem('hassTokens', {tokens})")
        page.goto(ha.base + path)
        page.wait_for_timeout(args.wait * 1000)
        for selector in args.click:
            page.locator(selector).first.click()
            page.wait_for_timeout(800)
        page.screenshot(path=str(out), full_page=args.full)
        browser.close()
    # Home Assistant's own messages about the dev setup are not the page's errors
    errors = [e for e in errors if "alerts.home-assistant.io" not in e]
    for error in errors:
        print(f"error: {error}")
    print(out)
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
