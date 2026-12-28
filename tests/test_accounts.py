"""Accounts mode: device login, logout, --as-me token choice, env show, env pill."""

import json
import os
import stat
import sys
from collections.abc import Callable
from typing import Any

import httpx
import pytest
import respx
from typer.testing import Result

from sqr import config
from sqr.commands import setup
from sqr.state import state
from sqr.ui import env_pill
from tests.conftest import API_URL, OWNER_TOKEN

Run = Callable[..., Result]

START = {
    "device_code": "dev-secret",
    "user_code": "ABCD-2345",
    "verification_url": "http://console.test/pair?code=ABCD-2345",
    "interval": 3,
    "expires_in": 600,
}
PAIRED = {
    "agent_token": "agent-tok",
    "user_token": "user-tok",
    "email": "me@example.com",
    "agent_name": "qa laptop",
    "agent_id": 7,
}


@pytest.fixture(autouse=True)
def _no_wait(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    sleeps: list[float] = []
    monkeypatch.setattr(setup, "sleep", sleeps.append)
    monkeypatch.setenv("SQR_NO_BROWSER", "1")
    config.save_config({"active_env": "qa", "profiles": {"qa": {"api_url": API_URL}}})
    return sleeps


def meta(mock: respx.MockRouter, auth: str | None = "accounts") -> None:
    body: dict[str, Any] = {"app_name": "sqr", "env": "qa", "version": "2"}
    if auth:
        body["auth"] = auth
    mock.get(f"{API_URL}/meta").mock(return_value=httpx.Response(200, json=body))


def start(mock: respx.MockRouter) -> respx.Route:
    return mock.post(f"{API_URL}/device/start").mock(return_value=httpx.Response(200, json=START))


def pending() -> httpx.Response:
    return httpx.Response(428, json={"status": "pending"})


def test_device_flow_pending_then_paired(
    respx_mock: respx.MockRouter, run: Run, _no_wait: list[float]
) -> None:
    meta(respx_mock)
    start_route = start(respx_mock)
    token = respx_mock.post(f"{API_URL}/device/token").mock(
        side_effect=[pending(), pending(), httpx.Response(200, json=PAIRED)]
    )
    r = run("login", "--agent", "qa laptop")
    assert r.exit_code == 0, r.stderr
    assert "Open this page and approve: http://console.test/pair?code=ABCD-2345" in r.stdout
    assert "Code: ABCD-2345" in r.stdout
    assert "Paired this device (qa laptop) with me@example.com." in r.stdout
    assert "Next: sqr install" in " ".join(r.stdout.split())
    assert token.call_count == 3
    assert _no_wait == [3.0, 3.0]
    assert json.loads(start_route.calls.last.request.content) == {"agent_name": "qa laptop"}
    path = config.credentials_path()
    if sys.platform != "win32":  # Windows has no 600 mode
        assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    prof = config.get_profile("qa")
    assert (prof.agent_name, prof.agent_token) == ("qa laptop", "agent-tok")
    assert (prof.user_token, prof.email) == ("user-tok", "me@example.com")


def test_device_flow_removes_stale_owner_token(respx_mock: respx.MockRouter, run: Run) -> None:
    config.set_profile_credentials("qa", owner_token="old", agent_token="old-agent")
    meta(respx_mock)
    start(respx_mock)
    respx_mock.post(f"{API_URL}/device/token").mock(return_value=httpx.Response(200, json=PAIRED))
    assert run("login").exit_code == 0
    assert config.get_profile("qa").owner_token is None


def test_browser_not_opened_with_env(
    respx_mock: respx.MockRouter, run: Run, monkeypatch: pytest.MonkeyPatch
) -> None:
    opened: list[str] = []
    monkeypatch.setattr(setup.webbrowser, "open", opened.append)
    meta(respx_mock)
    start(respx_mock)
    respx_mock.post(f"{API_URL}/device/token").mock(return_value=httpx.Response(200, json=PAIRED))
    assert run("login").exit_code == 0
    assert opened == []


def test_browser_opened_otherwise(
    respx_mock: respx.MockRouter, run: Run, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("SQR_NO_BROWSER")
    opened: list[str] = []
    monkeypatch.setattr(setup.webbrowser, "open", lambda u: opened.append(u) or True)
    meta(respx_mock)
    start(respx_mock)
    respx_mock.post(f"{API_URL}/device/token").mock(return_value=httpx.Response(200, json=PAIRED))
    assert run("login").exit_code == 0
    assert opened == [START["verification_url"]]


def test_browser_error_is_swallowed(
    respx_mock: respx.MockRouter, run: Run, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("SQR_NO_BROWSER")

    def boom(url: str) -> bool:
        raise RuntimeError("no browser")

    monkeypatch.setattr(setup.webbrowser, "open", boom)
    meta(respx_mock)
    start(respx_mock)
    respx_mock.post(f"{API_URL}/device/token").mock(return_value=httpx.Response(200, json=PAIRED))
    assert run("login").exit_code == 0


@pytest.mark.parametrize(("status", "text"), [("expired", "expired"), ("consumed", "already used")])
def test_device_gone(respx_mock: respx.MockRouter, run: Run, status: str, text: str) -> None:
    meta(respx_mock)
    start(respx_mock)
    respx_mock.post(f"{API_URL}/device/token").mock(
        return_value=httpx.Response(410, json={"status": status, "detail": "x"})
    )
    r = run("login")
    assert r.exit_code == 1
    assert text in r.stderr and "sqr login" in r.stderr
    assert not config.credentials_path().exists()


def test_device_unknown_code(respx_mock: respx.MockRouter, run: Run) -> None:
    meta(respx_mock)
    start(respx_mock)
    respx_mock.post(f"{API_URL}/device/token").mock(
        return_value=httpx.Response(404, json={"detail": "Unknown device code."})
    )
    assert run("login").exit_code == 1


def test_device_ctrl_c(
    respx_mock: respx.MockRouter, run: Run, monkeypatch: pytest.MonkeyPatch
) -> None:
    def interrupt(_: float) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr(setup, "sleep", interrupt)
    meta(respx_mock)
    start(respx_mock)
    respx_mock.post(f"{API_URL}/device/token").mock(return_value=pending())
    r = run("login")
    assert r.exit_code == 130
    assert "Cancelled. Nothing was paired." in r.stderr
    assert not config.credentials_path().exists()


def test_device_timeout(
    respx_mock: respx.MockRouter, run: Run, monkeypatch: pytest.MonkeyPatch
) -> None:
    ticks = iter(range(0, 100000, 100))
    monkeypatch.setattr(setup, "clock", lambda: float(next(ticks)))
    meta(respx_mock)
    start(respx_mock)
    respx_mock.post(f"{API_URL}/device/token").mock(return_value=pending())
    r = run("login")
    assert r.exit_code == 1
    assert "Timed out" in r.stderr


def test_device_network_errors_then_fail(respx_mock: respx.MockRouter, run: Run) -> None:
    meta(respx_mock)
    start(respx_mock)
    route = respx_mock.post(f"{API_URL}/device/token").mock(side_effect=httpx.ConnectError("x"))
    r = run("login")
    assert r.exit_code == 1
    assert route.call_count == setup.POLL_NET_RETRIES


def test_device_network_blip_recovers(respx_mock: respx.MockRouter, run: Run) -> None:
    meta(respx_mock)
    start(respx_mock)
    respx_mock.post(f"{API_URL}/device/token").mock(
        side_effect=[httpx.ConnectError("x"), httpx.Response(200, json=PAIRED)]
    )
    assert run("login").exit_code == 0


def test_device_flag_forces_flow_on_local_server(respx_mock: respx.MockRouter, run: Run) -> None:
    meta(respx_mock, "local")
    start(respx_mock)
    respx_mock.post(f"{API_URL}/device/token").mock(return_value=httpx.Response(200, json=PAIRED))
    r = run("login", "--device")
    assert r.exit_code == 0, r.stderr
    assert "Paired this device" in r.stdout


@pytest.mark.parametrize("auth", ["local", None])
def test_local_mode_owner_flow_unchanged(
    respx_mock: respx.MockRouter, run: Run, auth: str | None
) -> None:
    meta(respx_mock, auth)
    route = respx_mock.post(f"{API_URL}/agents").mock(
        return_value=httpx.Response(201, json={"id": 1, "name": "a", "token": "agent-x"})
    )
    r = run("login", "--agent", "a", "--owner-token", "own-1")
    assert r.exit_code == 0, r.stderr
    assert route.calls.last.request.headers["Authorization"] == "Bearer own-1"
    prof = config.get_profile("qa")
    assert (prof.agent_token, prof.owner_token) == ("agent-x", "own-1")


def test_owner_token_rejected_on_accounts_server(respx_mock: respx.MockRouter, run: Run) -> None:
    meta(respx_mock)
    r = run("login", "--owner-token", "own-1")
    assert r.exit_code == 1
    assert "local server" in r.stderr and "sqr login" in r.stderr
    assert not config.credentials_path().exists()


def test_logout_removes_only_active_env(respx_mock: respx.MockRouter, run: Run) -> None:
    config.set_profile_credentials("qa", agent_name="qa laptop", agent_token="a", user_token="u")
    config.set_profile_credentials("prod", agent_name="p", agent_token="pa")
    r = run("logout")  # no HTTP mocked: any request would raise
    assert r.exit_code == 0, r.stderr
    assert "Logged out of env 'qa': removed agent 'qa laptop' credentials." in r.stdout
    if sys.platform != "win32":  # Windows has no 600 mode
        assert stat.S_IMODE(os.stat(config.credentials_path()).st_mode) == 0o600
    creds = config.load_credentials()["profiles"]
    assert "qa" not in creds and creds["prod"]["agent_token"] == "pa"
    assert config.load_config()["profiles"]["qa"]["api_url"] == API_URL
    assert len(respx_mock.calls) == 0


def test_logout_nothing(run: Run) -> None:
    r = run("logout")
    assert r.exit_code == 0
    assert "Nothing to remove: env 'qa' has no stored credentials." in r.stdout


def test_as_me_prefers_user_token(respx_mock: respx.MockRouter, run: Run) -> None:
    config.set_profile_credentials(
        "qa", agent_token="a", user_token="user-tok", owner_token=OWNER_TOKEN
    )
    route = respx_mock.get(f"{API_URL}/spaces").mock(return_value=httpx.Response(200, json=[]))
    run("--as-me", "space", "list")
    assert route.calls.last.request.headers["Authorization"] == "Bearer user-tok"


def test_as_me_falls_back_to_owner_token(respx_mock: respx.MockRouter, run: Run) -> None:
    config.set_profile_credentials("qa", agent_token="a", owner_token=OWNER_TOKEN)
    route = respx_mock.get(f"{API_URL}/spaces").mock(return_value=httpx.Response(200, json=[]))
    run("--as-me", "space", "list")
    assert route.calls.last.request.headers["Authorization"] == f"Bearer {OWNER_TOKEN}"


def test_as_me_without_any_token(run: Run) -> None:
    config.set_profile_credentials("qa", agent_token="a")
    r = run("--as-me", "space", "list")
    assert r.exit_code == 1
    assert "No user token stored for this env." in r.stderr and "sqr login" in r.stderr


def test_env_show_accounts_with_user_token(respx_mock: respx.MockRouter, run: Run) -> None:
    config.set_profile_credentials(
        "qa", agent_name="l", agent_token="a", user_token="u", email="stored@x.io"
    )
    meta(respx_mock)
    me = respx_mock.get(f"{API_URL}/auth/me").mock(
        return_value=httpx.Response(200, json={"email": "me@x.io"})
    )
    r = run("env")
    assert r.exit_code == 0, r.stderr
    assert "auth: accounts" in r.stdout
    assert "user: me@x.io" in r.stdout
    assert "owner token" not in r.stdout
    assert me.calls.last.request.headers["Authorization"] == "Bearer u"


def test_env_show_agent_only(respx_mock: respx.MockRouter, run: Run) -> None:
    config.set_profile_credentials("qa", agent_name="l", agent_token="a")
    meta(respx_mock)
    respx_mock.get(f"{API_URL}/auth/me").mock(
        return_value=httpx.Response(200, json={"email": "me@x.io"})
    )
    r = run("env")
    assert "user: me@x.io (agent only; run `sqr login` for --as-me)" in r.stdout


def test_env_show_offline_uses_stored_email(respx_mock: respx.MockRouter, run: Run) -> None:
    config.set_profile_credentials("qa", agent_token="a", user_token="u", email="stored@x.io")
    respx_mock.get(f"{API_URL}/meta").mock(side_effect=httpx.ConnectError("x"))
    r = run("env")
    assert r.exit_code == 0
    assert "stored@x.io" in r.stdout and "not reachable" in r.stdout


def test_env_show_local_mode_has_owner_line(respx_mock: respx.MockRouter, run: Run) -> None:
    config.set_profile_credentials("qa", agent_token="a", owner_token=OWNER_TOKEN)
    meta(respx_mock, "local")
    respx_mock.get(f"{API_URL}/auth/me").mock(
        return_value=httpx.Response(200, json={"email": "local@localhost"})
    )
    r = run("env")
    assert "auth: local" in r.stdout and "owner token: stored" in r.stdout


def test_env_add_prod_and_pill(run: Run) -> None:
    assert run("env", "add", "prod", "https://api.squirlabs.com").exit_code == 0
    assert config.load_config()["profiles"]["prod"]["api_url"] == "https://api.squirlabs.com"
    state.env = "prod"
    assert env_pill() is None
    state.env = "qa"
    pill = env_pill()
    assert pill is not None and pill.plain == " QA "


def test_login_with_url_on_fresh_install_keeps_prod_active(
    respx_mock: respx.MockRouter, run: Run
) -> None:
    config.config_path().unlink()  # fresh install: no config.toml, the active env is prod
    meta(respx_mock, "local")
    respx_mock.post(f"{API_URL}/agents").mock(
        return_value=httpx.Response(201, json={"id": 1, "name": "a", "token": "agent-x"})
    )
    r = run("login", "--url", API_URL, "--agent", "a", "--owner-token", "own-1")
    assert r.exit_code == 0, r.stderr
    assert config.active_env_name() == "prod"
    assert config.get_profile().agent_token == "agent-x"


def test_login_start_429_says_slow_down(respx_mock: respx.MockRouter, run: Run) -> None:
    meta(respx_mock)
    respx_mock.post(f"{API_URL}/device/start").mock(
        return_value=httpx.Response(
            429, json={"detail": "Too many requests"}, headers={"Retry-After": "9"}
        )
    )
    r = run("login", "--agent", "qa laptop")
    assert r.exit_code == 1
    assert "Slow down: Too many requests" in r.stderr and "Wait 9 s" in r.stderr
    assert "Could not start" not in r.stderr


def test_login_poll_429_says_slow_down(
    respx_mock: respx.MockRouter, run: Run, _no_wait: list[float]
) -> None:
    meta(respx_mock)
    start(respx_mock)
    respx_mock.post(f"{API_URL}/device/token").mock(
        return_value=httpx.Response(429, json={"detail": "Too many requests"})
    )
    r = run("login", "--agent", "qa laptop")
    assert r.exit_code == 1
    assert "Slow down: Too many requests" in r.stderr and "Wait a moment" in r.stderr
