"""HTTP client for the sqr server.

Sends the agent token by default; with --as-me or SQR_AS_ME=1 the user token
(or, in local mode, the owner token).
Every failure becomes a short message on stderr and exit code 1 (via ui.fail).
"""

import contextlib
import time
from typing import Any, NoReturn

import httpx

from sqr import agent_id, config, paths
from sqr.activity import client_header
from sqr.constants import API_LEVEL
from sqr.project import safe_linked_slug
from sqr.state import as_me, state
from sqr.ui import fail

TIMEOUT = 10.0
SERVER_CHECK_SECONDS = 600  # a rollback makes the server older again: don't trust a check for long


def _detail(resp: httpx.Response) -> str:
    try:
        body = resp.json()
    except ValueError:
        return resp.text.strip() or resp.reason_phrase
    detail = body.get("detail") if isinstance(body, dict) else body
    if isinstance(detail, list):
        parts = []
        for item in detail:
            if isinstance(item, dict):
                loc = ".".join(str(x) for x in item.get("loc", []) if x != "body")
                msg = item.get("msg", "")
                parts.append(f"{loc}: {msg}" if loc else str(msg))
            else:
                parts.append(str(item))
        return "; ".join(parts)
    return str(detail) if detail is not None else resp.reason_phrase


def _check_server(base_url: str, *, fresh: bool = False) -> None:
    """Stop when the server is older than this CLI: it would ignore fields it does not know
    (a saved context would be lost). The answer is remembered for 10 minutes; `fresh` asks again
    (always before a context is saved). The old file format ({url: level}) has no time: ask."""
    known = paths.read_json(paths.server_api_path())
    entry = known.get(base_url)
    if (
        not fresh
        and isinstance(entry, dict)
        and entry.get("level") == API_LEVEL
        and isinstance(entry.get("at"), int | float)
        and 0 <= time.time() - entry["at"] < SERVER_CHECK_SECONDS
    ):
        return
    try:
        meta = httpx.get(f"{base_url}/meta", timeout=TIMEOUT)
        level = meta.json().get("api", 1) if meta.status_code == 200 else None
    except (httpx.HTTPError, ValueError, AttributeError):
        return  # the request itself reports what is wrong
    if level is None:
        return
    if not isinstance(level, int) or level < API_LEVEL:
        fail(
            "The server is older than this sqr. Nothing was changed.",
            "Update the server first, or ask its owner to.",
        )
    with contextlib.suppress(OSError):
        paths.write_json(
            paths.server_api_path(), {**known, base_url: {"level": level, "at": time.time()}}
        )


PROJECT_GONE = (
    "This project no longer exists for you (it was deleted, or you left it or were removed). "
    "Run sqr init to link this folder to a project."
)


gone_seen = False  # set when this run was told the linked project was deleted


def _is_linked_project_path(path: str) -> bool:
    """True when `path` is about the project this folder is linked to (a deleted one, here)."""
    slug = safe_linked_slug()
    return slug is not None and (
        path == f"/projects/{slug}" or path.startswith(f"/projects/{slug}/")
    )


def fail_rate_limited(resp: httpx.Response) -> NoReturn:
    """Exit with the standard "Slow down" message for a 429 response."""
    wait = resp.headers.get("Retry-After", "").strip()
    hint = "Wait a moment and try again."
    if wait.isdigit():
        hint = f"Wait {wait} s and try again."
    fail(f"Slow down: {_detail(resp)}", hint)


def _is_local_server(base_url: str) -> bool:
    """True for a dev server: the active env is `local` or the host is this machine."""
    try:
        host = httpx.URL(base_url).host
        env = config.active_env_name(state.env)
    except Exception:  # noqa: BLE001
        return False
    return env == "local" or host in ("localhost", "127.0.0.1", "::1")


def _unreachable_hint(base_url: str) -> str:
    if _is_local_server(base_url):
        port = httpx.URL(base_url).port or 8000
        return f"Is it running? (cd server && uvicorn app.main:app --port {port})"
    return "Check your internet connection, or try again in a minute. Status: https://squirlabs.com"


PROPOSE_RULE_HINT = (
    'Propose a new rule: sqr propose rule "<title>" --body-file <file> --why "<reason>". '
    'Propose a change: sqr propose rule-change <n> --body-file <file> --why "<reason>".'
)


class Api:
    def __init__(self, base_url: str, token: str | None, as_me: bool) -> None:
        self.base_url = base_url
        self.token = token
        self.as_me = as_me
        self.agent: str | None = None  # X-Sqr-Agent override (default: who is calling)

    def _headers(self) -> dict[str, str]:
        headers = {
            "X-Sqr-Api": str(API_LEVEL),
            "X-Sqr-Client": client_header(),
            "X-Sqr-Agent": self.agent or agent_id.header_kind(),
        }
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        return headers

    def request(
        self,
        method: str,
        path: str,
        *,
        json: Any = None,
        params: dict[str, Any] | None = None,
        allow: tuple[int, ...] = (),
        fresh: bool = False,
    ) -> httpx.Response:
        global gone_seen
        gone_seen = False
        if self.token:
            _check_server(self.base_url, fresh=fresh)
        url = f"{self.base_url}{path}"
        try:
            resp = httpx.request(
                method, url, json=json, params=params, headers=self._headers(), timeout=TIMEOUT
            )
        except (httpx.ConnectError, httpx.ConnectTimeout):
            message, hint = agent_id.unreachable(self.base_url, _unreachable_hint(self.base_url))
            fail(message, hint)
        except httpx.HTTPError as e:
            fail(f"Request to {self.base_url} failed: {e.__class__.__name__}.")
        if resp.status_code >= 400 and resp.status_code not in allow:
            self._raise(resp, path)
        return resp

    def _raise(self, resp: httpx.Response, path: str = "") -> None:
        detail = _detail(resp)
        code = resp.status_code
        if code == 401:
            fail(
                "The server didn't accept your token.",
                "Run `sqr login` for this env.",
            )
        if code == 403:
            self._raise_forbidden(resp, detail, path)
        if code in (404, 405) and detail in ("Not Found", "Method Not Allowed"):
            fail("This needs a 0.3.0 server.", "Ask the server's owner to update it.")
        if code == 404:
            if detail.startswith("No project '") and _is_linked_project_path(path):
                global gone_seen
                gone_seen = True
                fail(PROJECT_GONE)
            fail(f"Not found: {detail}")
        if code == 409:
            fail(f"Conflict: {detail}")
        if code == 426:
            fail(detail, None if "sqr update" in detail else "Run `sqr update`.")
        if code == 413:
            fail(f"Too large: {detail}")
        if code == 422:
            fail(f"Invalid input: {detail}")
        if code == 429:
            fail_rate_limited(resp)
        fail(f"Server error {code}: {detail}")

    def _owner_name(self, path: str) -> str | None:
        """The owner of the project this path is about (best effort, for a 403 message)."""
        parts = path.split("/")
        slug = parts[2] if len(parts) > 2 and parts[1] == "projects" else safe_linked_slug()
        if not slug:
            return None
        try:
            resp = httpx.get(
                f"{self.base_url}/projects/{slug}", headers=self._headers(), timeout=TIMEOUT
            )
            name = resp.json().get("owner_name") if resp.status_code == 200 else None
        except (httpx.HTTPError, ValueError, AttributeError):
            return None
        return str(name) if name else None

    def _raise_forbidden(self, resp: httpx.Response, detail: str, path: str) -> NoReturn:
        code = resp.headers.get("X-Sqr-Code")
        if code == "viewer":
            fail("You can only view this project.")
        if code == "approval_required":
            fail(
                f"Not allowed: {detail}",
                "Propose it instead: sqr propose --help (the owner decides).",
            )
        if code == "owner_only" and "Propose it instead" in detail:
            fail(detail, PROPOSE_RULE_HINT)
        if code == "owner_only":
            name = self._owner_name(path)
            fail(f"Only the owner ({name}) can do this." if name else "Only the owner can do this.")
        hint = None if self.as_me else "If you meant to do this yourself, add --as-me."
        fail(f"Not allowed: {detail}", hint)

    def get(self, path: str, **params: Any) -> Any:
        clean = {k: v for k, v in params.items() if v is not None}
        return self.request("GET", path, params=clean or None).json()

    def get_text(self, path: str, **params: Any) -> str:
        clean = {k: v for k, v in params.items() if v is not None}
        return self.request("GET", path, params=clean or None).text

    def post(self, path: str, json: Any = None, *, fresh: bool = False) -> Any:
        resp = self.request("POST", path, json=json if json is not None else {}, fresh=fresh)
        return resp.json() if resp.content else None

    def put(self, path: str, json: Any) -> Any:
        resp = self.request("PUT", path, json=json)
        return resp.json() if resp.content else None

    def patch(self, path: str, json: Any) -> Any:
        resp = self.request("PATCH", path, json=json)
        return resp.json() if resp.content else None

    def delete(self, path: str) -> Any:
        resp = self.request("DELETE", path)
        return resp.json() if resp.content else None


def _profile() -> config.Profile:
    try:
        return config.get_profile(state.env)
    except KeyError as e:
        fail(f"No env named '{e.args[0]}'.", "See `sqr env` for the known envs.")


def client(as_me_override: bool | None = None) -> Api:
    """An API client for the active env. None follows --as-me / SQR_AS_ME."""
    prof = _profile()
    acting_as_me = as_me() if as_me_override is None else as_me_override
    if acting_as_me:
        if not prof.me_token:
            fail("No user token stored for this env.", "Run `sqr login`.")
        return Api(prof.api_url, prof.me_token, as_me=True)
    if not prof.agent_token:
        fail("This machine has no agent yet.", "Run `sqr login`.")
    return Api(prof.api_url, prof.agent_token, as_me=False)


def anonymous(base_url: str | None = None) -> Api:
    """No token, e.g. for GET /meta."""
    return Api((base_url or _profile().api_url).rstrip("/"), None, as_me=False)
