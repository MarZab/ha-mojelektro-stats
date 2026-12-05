"""A client for the dev Home Assistant, for this component's scripted checks (an e2e script in
tools/scripts/). Standard library only.

A script of the component's own (tools/scripts/, run by a task in tools/tasks/) puts this
folder on sys.path and calls devenv.prepare() for DEV_PORT, the compose files and the dev Home
Assistant's first configuration:

    sys.path.insert(0, "tools/kit/scripts")
    import devenv
    devenv.prepare()
    from devha import Checks, DevHA

    ha = DevHA()                      # http://localhost:$DEV_PORT, as dev (an admin)
    ha.wait_up()
    ha.login()                        # onboards it as dev/dev on first use
    user = DevHA(user="user")         # the non-admin user/user (made on first use, with a person)
    ha.reset(DOMAIN, data="/config/my_domain")   # remove the entries and their data, add again
    with ha.websocket() as ws:
        result = ws.call("my_domain/list")
    checks = Checks()
    checks.check("listed", result == [])

Users (USERS): dev/dev, the owner and an admin, and user/user, a user who is not an admin
(person.user), for checking what a non-admin sees. Subentries: `ha.subentry(entry_id, type,
answers)` goes through a subentry flow, `ha.subentries(entry_id)` lists them.

Only for the dev Home Assistant: it removes config entries and files without asking.
"""

from __future__ import annotations

import base64
from collections.abc import Iterator
from contextlib import contextmanager
import json
import os
from pathlib import Path
import socket
import sys
import time
from typing import Any
from urllib.error import HTTPError
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen
import uuid

USERS: dict[str, dict[str, Any]] = {
    "dev": {"name": "Dev", "username": "dev", "password": "dev", "admin": True},
    "user": {"name": "User", "username": "user", "password": "user", "admin": False},
}
USER = {"name": "Dev", "username": "dev", "password": "dev", "language": "en"}  # the owner
WAIT = 300  # seconds for Home Assistant to come up, or an integration to load
MAX_STEPS = 20  # of a config or options flow
# What Home Assistant's onboarding sets up by itself (its core_config step): removed again from
# a new dev Home Assistant, which then shows only the integration under development.
ONBOARDING_INTEGRATIONS = ("google_translate", "met", "radio_browser", "shopping_list")


class HAError(AssertionError):
    """Home Assistant answered with an error status."""

    def __init__(self, method: str, path: str, status: int, body: Any) -> None:
        super().__init__(f"{method} {path} -> {status}: {body}")
        self.status, self.body = status, body


def compose(*args: str, capture: bool = True) -> str:
    """docker compose on the dev Home Assistant (devenv.py), from the repository root. Docker's
    errors go to the terminal."""
    import devenv  # next to this file

    return devenv.compose(*args, capture=capture)


def step_input(schema: list[dict[str, Any]], answers: dict[str, Any]) -> dict[str, Any] | None:
    """A form step's input: the fields' defaults and the answers; None when a required field has
    neither (a person has to fill it in)."""
    data = {f["name"]: f["default"] for f in schema if "default" in f} | answers
    if any(f.get("required") and f["name"] not in data for f in schema):
        return None
    return data


class DevHA:
    def __init__(self, base: str | None = None, *, user: str = "dev") -> None:
        if user not in USERS:
            raise ValueError(f"no dev user {user!r} (USERS: {', '.join(USERS)})")
        self.base = base or f"http://localhost:{os.environ.get('DEV_PORT', '8123')}"
        self.user = user
        self.client_id = f"{self.base}/"
        self.token = ""
        self.token_body: dict[str, Any] = {}

    # MARK: HTTP

    def request(
        self,
        method: str,
        path: str,
        body: Any = None,
        *,
        form: dict[str, str] | None = None,
        data: bytes | None = None,
        content_type: str = "",
        timeout: float = 30,
    ) -> tuple[int, Any]:
        """(status, body): JSON when the answer is JSON, else text; never raises for a status."""
        headers = {"Authorization": f"Bearer {self.token}"} if self.token else {}
        if form is not None:
            data, content_type = urlencode(form).encode(), "application/x-www-form-urlencoded"
        elif body is not None:
            data, content_type = json.dumps(body).encode(), "application/json"
        if content_type:
            headers["Content-Type"] = content_type
        req = Request(self.base + path, data=data, headers=headers, method=method)
        try:
            with urlopen(req, timeout=timeout) as response:
                raw, status = response.read(), response.status
        except HTTPError as err:
            raw, status = err.read(), err.code
        try:
            return status, json.loads(raw) if raw else None
        except ValueError:
            return status, raw.decode(errors="replace")

    def call(self, method: str, path: str, body: Any = None, **kwargs: Any) -> Any:
        """The answer's body; HAError for a status of 400 or more."""
        status, answer = self.request(method, path, body, **kwargs)
        if status >= 400:
            raise HAError(method, path, status, answer)
        return answer

    def get(self, path: str) -> Any:
        return self.call("GET", path)

    def post(self, path: str, body: Any = None) -> Any:
        return self.call("POST", path, body if body is not None else {})

    def wait_up(self, timeout: float = WAIT) -> None:
        deadline = time.monotonic() + timeout
        while True:
            try:
                if self.request("GET", "/manifest.json", timeout=5)[0] == 200:
                    return
            except OSError:
                pass
            if time.monotonic() > deadline:
                sys.exit(f"Home Assistant at {self.base} did not come up (mise run dev:logs)")
            time.sleep(2)

    # MARK: login

    def login(self) -> str:
        """An access token for this client's user (also kept for the next calls). A new dev Home
        Assistant is onboarded as dev/dev first, and user/user is made when it is missing."""
        if self.user != "dev":
            admin = DevHA(self.base)
            admin.login()
            admin.ensure_user(self.user)
            self.token = ""
            return self._token(self._login_flow(self.user))
        self.token = ""
        status, onboarding = self.request("GET", "/api/onboarding")
        # 404: onboarding is finished and its API is gone
        steps = {s["step"]: s["done"] for s in onboarding} if status == 200 else {}
        if status == 200 and not steps.get("user"):
            body = USER | {"client_id": self.client_id}
            code = self.call("POST", "/api/onboarding/users", body)["auth_code"]
        else:
            code = self._login_flow("dev")
        self._token(code)
        for step, payload in (
            ("core_config", {}),
            ("analytics", {}),
            ("integration", {"client_id": self.client_id, "redirect_uri": self.client_id}),
        ):
            if status == 200 and not steps.get(step):
                self.call("POST", f"/api/onboarding/{step}", payload)
        if status == 200 and not steps.get("core_config"):
            self.remove_onboarding_entries()
        if status == 200 and not steps.get("user"):
            self.ensure_user("user")  # a new dev Home Assistant has its non-admin user too
        return self.token

    def remove_onboarding_entries(self, settle: float = 3.0) -> list[str]:
        """Remove the config entries onboarding set up by itself (ONBOARDING_INTEGRATIONS); it
        starts them in the background, so this waits until none has appeared for `settle`
        seconds (at most 30). Returns the domains removed."""
        removed: list[str] = []
        deadline, quiet_since = time.monotonic() + 30, time.monotonic()
        while time.monotonic() < deadline and time.monotonic() - quiet_since < settle:
            entries = self.call("GET", "/api/config/config_entries/entry")
            for entry in entries:
                if entry["domain"] in ONBOARDING_INTEGRATIONS:
                    self.call("DELETE", f"/api/config/config_entries/entry/{entry['entry_id']}")
                    removed.append(entry["domain"])
                    quiet_since = time.monotonic()
            time.sleep(0.5)
        return removed

    def _login_flow(self, user: str) -> str:
        """Log in through Home Assistant's login form (its API): an authorization code."""
        flow = self.call(
            "POST",
            "/auth/login_flow",
            {
                "client_id": self.client_id,
                "handler": ["homeassistant", None],
                "redirect_uri": self.client_id,
            },
        )
        login = {k: USERS[user][k] for k in ("username", "password")}
        result = self.call(
            "POST", f"/auth/login_flow/{flow['flow_id']}", login | {"client_id": self.client_id}
        )
        if result.get("type") != "create_entry":
            sys.exit(f"login as {user}/{USERS[user]['password']} failed: {result}")
        return str(result["result"])

    def _token(self, code: str) -> str:
        grant = {"grant_type": "authorization_code", "code": code, "client_id": self.client_id}
        self.token_body = self.call("POST", "/auth/token", form=grant)
        self.token = str(self.token_body["access_token"])
        return self.token

    def ensure_user(self, user: str) -> str:
        """Make a dev user (USERS) unless it exists: the user, its login and a person linked to
        it (person.<username>). Needs an admin's login (dev). Returns the user's id."""
        spec = USERS[user]
        with self.websocket() as ws:
            users = ws.call("config/auth/list")
            found = next((u for u in users if u.get("username") == spec["username"]), None)
            if found is None:
                groups = ["system-admin" if spec["admin"] else "system-users"]
                made = ws.call("config/auth/create", name=spec["name"], group_ids=groups)
                user_id = str(made["user"]["id"])
                ws.call(
                    "config/auth_provider/homeassistant/create",
                    user_id=user_id,
                    username=spec["username"],
                    password=spec["password"],
                )
            else:
                user_id = str(found["id"])
            people = ws.call("person/list")
            linked = [*people.get("storage", []), *people.get("config", [])]
            if not any(p.get("user_id") == user_id for p in linked):
                ws.call("person/create", name=spec["name"], user_id=user_id)
        return user_id

    def browser_tokens(self) -> dict[str, Any]:
        """What the frontend keeps in localStorage `hassTokens`: a browser given these is logged
        in as this client's user without the login form."""
        if not self.token_body:
            self.login()
        expires = int(time.time() * 1000) + int(self.token_body["expires_in"]) * 1000
        return self.token_body | {
            "hassUrl": self.base,
            "clientId": self.client_id,
            "expires": expires,
        }

    # MARK: config entries

    def entries(self, domain: str) -> list[dict[str, Any]]:
        entries: list[dict[str, Any]] = self.get(
            f"/api/config/config_entries/entry?domain={domain}"
        )
        return entries

    def wait_loaded(self, domain: str, timeout: float = WAIT) -> list[dict[str, Any]]:
        """The domain's entries once each is loaded (after a restart or a reload)."""
        deadline = time.monotonic() + timeout
        while True:
            try:
                entries = self.entries(domain)
            except HAError, OSError:
                entries = []
            if entries and all(e["state"] == "loaded" for e in entries):
                return entries
            if time.monotonic() > deadline:
                states = [(e["title"], e["state"]) for e in entries]
                sys.exit(f"{domain} did not load: {states} (mise run dev:logs)")
            time.sleep(2)

    def flow(self, url: str, start: dict[str, Any], answers: list[dict[str, Any]]) -> Any:
        """Go through a config, options or subentry flow (url: its /api/config/config_entries/...
        path): each form step with its fields' defaults and the step's answer, a menu step with its
        answer (`{"next_step_id": ...}`). Returns the last result: create_entry, abort, or the
        step it could not go past (a menu without an answer, a required field without a value,
        a form shown again with errors)."""
        result = self.post(url, start)
        for step in range(MAX_STEPS):
            if result["type"] not in ("form", "menu") or result.get("errors"):
                break
            given = answers[step] if step < len(answers) else None
            if result["type"] == "menu":
                data = given
            else:
                data = step_input(result.get("data_schema") or [], given or {})
            if data is None:
                break
            result = self.post(f"{url}/{result['flow_id']}", data)
        return result

    def add_entry(self, domain: str, answers: list[dict[str, Any]] | None = None) -> Any:
        """Add the integration through its config flow; the result (create_entry when added)."""
        start = {"handler": domain, "show_advanced_options": False}
        return self.flow("/api/config/config_entries/flow", start, answers or [])

    def options(self, entry_id: str, answers: list[dict[str, Any]] | None = None) -> Any:
        """Go through an entry's options flow (Configure)."""
        return self.flow(
            "/api/config/config_entries/options/flow", {"handler": entry_id}, answers or []
        )

    def subentries(self, entry_id: str) -> list[dict[str, Any]]:
        """The entry's subentries: subentry_id, subentry_type, title, unique_id."""
        with self.websocket() as ws:
            found: list[dict[str, Any]] = ws.call(
                "config_entries/subentries/list", entry_id=entry_id
            )
        return found

    def subentry(
        self, entry_id: str, subentry_type: str, answers: list[dict[str, Any]] | None = None
    ) -> Any:
        """Add a subentry of `subentry_type` to the entry through its subentry flow (as the
        entry's "Add ..." button); the result (create_entry when added)."""
        return self.flow(
            "/api/config/config_entries/subentries/flow",
            {"handler": [entry_id, subentry_type]},
            answers or [],
        )

    def remove_entries(self, domain: str) -> None:
        for entry in self.entries(domain):
            self.call("DELETE", f"/api/config/config_entries/entry/{entry['entry_id']}")

    def reset(
        self, domain: str, *, data: str = "", answers: list[dict[str, Any]] | None = None
    ) -> list[dict[str, Any]]:
        """Remove the domain's entries, delete `data` (a path in the container, the
        integration's own files that outlive its entries), add it again, wait until loaded."""
        self.remove_entries(domain)
        if data:
            compose("exec", "-T", "homeassistant", "rm", "-rf", data)
        result = self.add_entry(domain, answers)
        if result["type"] != "create_entry":
            sys.exit(f"adding {domain} stopped: {result}")
        return self.wait_loaded(domain)

    def restart(self) -> None:
        """Restart the dev Home Assistant's container; logged in again once it is up."""
        compose("restart", "homeassistant")
        time.sleep(3)
        self.wait_up()
        self.login()

    # MARK: the rest

    def upload(
        self, name: str, content: bytes, content_type: str = "application/octet-stream"
    ) -> str:
        """POST /api/file_upload as the frontend's file selector does (a FileSelector field's
        value)."""
        boundary = uuid.uuid4().hex
        body = (
            (
                f'--{boundary}\r\nContent-Disposition: form-data; name="file"; '
                f'filename="{name}"\r\nContent-Type: {content_type}\r\n\r\n'
            ).encode()
            + content
            + f"\r\n--{boundary}--\r\n".encode()
        )
        answer = self.call(
            "POST",
            "/api/file_upload",
            data=body,
            content_type=f"multipart/form-data; boundary={boundary}",
        )
        return str(answer["file_id"])

    def action(self, domain: str, name: str, data: dict[str, Any], response: bool = False) -> Any:
        """Perform an action (a service call); its response when `response`."""
        path = f"/api/services/{domain}/{name}" + ("?return_response" if response else "")
        answer = self.post(path, data)
        return answer["service_response"] if response else answer

    def state(self, entity_id: str) -> dict[str, Any]:
        state: dict[str, Any] = self.get(f"/api/states/{entity_id}")
        return state

    @contextmanager
    def websocket(self) -> Iterator[WebSocket]:
        ws = WebSocket(self.base, self.token or self.login())
        try:
            yield ws
        finally:
            ws.close()


class WebSocket:
    """Just enough of a WebSocket client for Home Assistant's API."""

    def __init__(self, base: str, token: str, timeout: float = 120) -> None:
        url = urlsplit(base)
        host, port = url.hostname or "localhost", url.port or 80
        self.sock = socket.create_connection((host, port), timeout=timeout)
        key = base64.b64encode(os.urandom(16)).decode()
        self.sock.sendall(
            (
                f"GET /api/websocket HTTP/1.1\r\nHost: {host}:{port}\r\n"
                "Upgrade: websocket\r\nConnection: Upgrade\r\n"
                f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n"
            ).encode()
        )
        head = b""
        while b"\r\n\r\n" not in head:
            head += self.sock.recv(1)
        if b" 101 " not in head.split(b"\r\n")[0]:
            raise ConnectionError(head.decode(errors="replace"))
        self.receive()  # auth_required
        self.send({"type": "auth", "access_token": token})
        if (answer := self.receive())["type"] != "auth_ok":
            raise ConnectionError(answer)
        self.next_id = 1
        self.events: list[dict[str, Any]] = []
        """Event messages that came while waiting for a result (subscriptions)."""

    def _read(self, n: int) -> bytes:
        out = b""
        while len(out) < n:
            chunk = self.sock.recv(n - len(out))
            if not chunk:
                raise ConnectionError("websocket closed")
            out += chunk
        return out

    def send(self, message: dict[str, Any]) -> None:
        payload = json.dumps(message).encode()
        head = bytearray([0x81])
        if len(payload) < 126:
            head.append(0x80 | len(payload))
        elif len(payload) < 65536:
            head += bytes([0x80 | 126]) + len(payload).to_bytes(2, "big")
        else:
            head += bytes([0x80 | 127]) + len(payload).to_bytes(8, "big")
        mask = os.urandom(4)
        self.sock.sendall(
            bytes(head) + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        )

    def receive(self) -> dict[str, Any]:
        data = b""
        while True:
            b0, b1 = self._read(2)
            length = b1 & 0x7F
            if length == 126:
                length = int.from_bytes(self._read(2), "big")
            elif length == 127:
                length = int.from_bytes(self._read(8), "big")
            payload = self._read(length)
            opcode = b0 & 0x0F
            if opcode == 0x8:
                raise ConnectionError("websocket closed by Home Assistant")
            if opcode in (0x9, 0xA):  # ping, pong
                continue
            data += payload
            if b0 & 0x80:
                message: dict[str, Any] = json.loads(data)
                return message

    def reply(self, message: dict[str, Any]) -> dict[str, Any]:
        """Send a command, return its result message (events meanwhile go to self.events)."""
        msg_id = self.next_id
        self.next_id += 1
        self.send({**message, "id": msg_id})
        while True:
            answer = self.receive()
            if answer.get("id") == msg_id and answer["type"] == "result":
                return answer
            if answer["type"] == "event":
                self.events.append(answer)

    def call(self, command: str | dict[str, Any], **data: Any) -> Any:
        """A command's result: call("domain/list", key=1) or call({"type": ..., ...}); an
        AssertionError when it fails."""
        message = command if isinstance(command, dict) else {"type": command, **data}
        answer = self.reply(message)
        if not answer["success"]:
            raise AssertionError(f"{message['type']}: {answer['error']}")
        return answer["result"]

    def error(self, command: str | dict[str, Any], **data: Any) -> dict[str, Any]:
        """A command that must fail: its error ({code, message}); AssertionError when it
        succeeds."""
        message = command if isinstance(command, dict) else {"type": command, **data}
        answer = self.reply(message)
        if answer["success"]:
            raise AssertionError(f"{message['type']} succeeded: {answer['result']}")
        error: dict[str, Any] = answer["error"]
        return error

    def close(self) -> None:
        self.sock.close()


class Checks:
    """Named checks: each passed one is printed, the first failure ends the run."""

    def __init__(self, quiet: bool = False) -> None:
        self.passed, self.quiet = 0, quiet

    def check(self, label: str, condition: Any, detail: Any = "") -> None:
        if not condition:
            sys.exit(f"FAIL {label} {detail}".rstrip())
        self.passed += 1
        if not self.quiet:
            print(f"  ok  {label}")

    def done(self) -> None:
        print(f"\n{self.passed} checks passed")


def repo_root() -> Path:
    """The component's repository (this file is tools/kit/scripts/devha.py)."""
    return Path(__file__).resolve().parents[3]
