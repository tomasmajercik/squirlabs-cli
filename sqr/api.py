"""HTTP client for the sqr server.

Sends the agent token by default; with --as-me or SQR_AS_ME=1 the user token
(or, in local mode, the owner token).
Every failure becomes a short message on stderr and exit code 1 (via ui.fail).
"""

from typing import Any

import httpx

from sqr import config
from sqr.state import as_me, state
from sqr.ui import fail

TIMEOUT = 10.0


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


class Api:
    def __init__(self, base_url: str, token: str | None, as_me: bool) -> None:
        self.base_url = base_url
        self.token = token
        self.as_me = as_me

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.token}"} if self.token else {}

    def request(
        self,
        method: str,
        path: str,
        *,
        json: Any = None,
        params: dict[str, Any] | None = None,
        allow: tuple[int, ...] = (),
    ) -> httpx.Response:
        url = f"{self.base_url}{path}"
        try:
            resp = httpx.request(
                method, url, json=json, params=params, headers=self._headers(), timeout=TIMEOUT
            )
        except (httpx.ConnectError, httpx.ConnectTimeout):
            port = httpx.URL(self.base_url).port or 8000
            fail(
                f"Can't reach the server at {self.base_url}.",
                f"Is it running? (cd server && uvicorn app.main:app --port {port})",
            )
        except httpx.HTTPError as e:
            fail(f"Request to {self.base_url} failed: {e.__class__.__name__}.")
        if resp.status_code >= 400 and resp.status_code not in allow:
            self._raise(resp)
        return resp

    def _raise(self, resp: httpx.Response) -> None:
        detail = _detail(resp)
        code = resp.status_code
        if code == 401:
            fail(
                "The server didn't accept your token.",
                "Run `sqr login` for this env.",
            )
        if code == 403:
            hint = None if self.as_me else "If you meant to do this yourself, add --as-me."
            fail(f"Not allowed: {detail}", hint)
        if code == 404:
            fail(f"Not found: {detail}")
        if code == 409:
            fail(f"Conflict: {detail}")
        if code == 422:
            fail(f"Invalid input: {detail}")
        fail(f"Server error {code}: {detail}")

    def get(self, path: str, **params: Any) -> Any:
        clean = {k: v for k, v in params.items() if v is not None}
        return self.request("GET", path, params=clean or None).json()

    def get_text(self, path: str, **params: Any) -> str:
        clean = {k: v for k, v in params.items() if v is not None}
        return self.request("GET", path, params=clean or None).text

    def post(self, path: str, json: Any = None) -> Any:
        resp = self.request("POST", path, json=json if json is not None else {})
        return resp.json() if resp.content else None

    def patch(self, path: str, json: Any) -> Any:
        resp = self.request("PATCH", path, json=json)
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
