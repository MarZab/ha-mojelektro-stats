"""Print an access token for the dev Home Assistant, onboarding it as dev/dev on first use.

Usage: dev_token.py [base URL] [--user dev|user]  (default http://localhost:$DEV_PORT, dev)
--user user: the non-admin user/user (made on first use).
"""

from __future__ import annotations

import sys

from devha import DevHA

if __name__ == "__main__":
    args = sys.argv[1:]
    user = "dev"
    if "--user" in args:
        at = args.index("--user")
        user = args[at + 1]
        del args[at : at + 2]
    sys.stdout.write(DevHA(args[0] if args else None, user=user).login() + "\n")
