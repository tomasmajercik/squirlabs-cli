"""Core: config files, token choice, error messages, project link."""

import os
import stat
import sys
import time
from collections.abc import Callable
from pathlib import Path

import httpx
import pytest
import respx
import typer

from sqr import api, config, paths, project
from sqr.constants import API_LEVEL
from sqr.state import state
from tests.conftest import AGENT_TOKEN, API_URL, OWNER_TOKEN


def test_config_dir_respects_xdg(home: Path) -> None:
    assert config.config_dir() == home / ".config" / "sqr"


def test_credentials_file_is_private(home: Path) -> None:
    config.set_profile_credentials("local", agent_token="x")
    if sys.platform != "win32":  # Windows has no 600 mode
        mode = stat.S_IMODE(os.stat(config.credentials_path()).st_mode)
        assert mode == 0o600


def test_default_profile_is_local(home: Path) -> None:
    prof = config.get_profile()
    assert prof.name == "local"
    assert prof.api_url == "http://localhost:8000"


@pytest.mark.usefixtures("logged_in")
def test_agent_token_by_default(respx_mock: respx.MockRouter) -> None:
    route = respx_mock.get(f"{API_URL}/overview").mock(return_value=httpx.Response(200, json={}))
    api.client().get("/overview")
    assert route.calls.last.request.headers["Authorization"] == f"Bearer {AGENT_TOKEN}"


@pytest.mark.usefixtures("logged_in")
def test_owner_token_with_as_me(respx_mock: respx.MockRouter) -> None:
    route = respx_mock.get(f"{API_URL}/overview").mock(return_value=httpx.Response(200, json={}))
    state.as_me = True
    api.client().get("/overview")
    assert route.calls.last.request.headers["Authorization"] == f"Bearer {OWNER_TOKEN}"


@pytest.mark.usefixtures("logged_in")
def test_owner_token_with_env_var(
    respx_mock: respx.MockRouter, monkeypatch: pytest.MonkeyPatch
) -> None:
    route = respx_mock.get(f"{API_URL}/overview").mock(return_value=httpx.Response(200, json={}))
    monkeypatch.setenv("SQR_AS_ME", "1")
    api.client().get("/overview")
    assert route.calls.last.request.headers["Authorization"] == f"Bearer {OWNER_TOKEN}"


@pytest.mark.usefixtures("logged_in")
@pytest.mark.parametrize(
    ("code", "text"),
    [
        (403, "Not allowed"),
        (404, "Not found"),
        (409, "Conflict"),
        (413, "Too large"),
        (422, "Invalid input"),
        (429, "Slow down"),
    ],
)
def test_error_messages(
    respx_mock: respx.MockRouter, capsys: pytest.CaptureFixture[str], code: int, text: str
) -> None:
    respx_mock.get(f"{API_URL}/x").mock(return_value=httpx.Response(code, json={"detail": "nope"}))
    with pytest.raises(typer.Exit):
        api.client().get("/x")
    err = capsys.readouterr().err
    assert text in err
    assert "nope" in err


@pytest.mark.usefixtures("logged_in")
def test_422_list_detail_is_readable(
    respx_mock: respx.MockRouter, capsys: pytest.CaptureFixture[str]
) -> None:
    detail = [{"loc": ["body", "title"], "msg": "too long"}, {"loc": ["body", "x"], "msg": "bad"}]
    respx_mock.get(f"{API_URL}/x").mock(return_value=httpx.Response(422, json={"detail": detail}))
    with pytest.raises(typer.Exit):
        api.client().get("/x")
    assert "Invalid input: title: too long; x: bad" in capsys.readouterr().err


@pytest.mark.usefixtures("logged_in")
def test_429_hint_uses_retry_after(
    respx_mock: respx.MockRouter, capsys: pytest.CaptureFixture[str]
) -> None:
    respx_mock.get(f"{API_URL}/x").mock(
        return_value=httpx.Response(429, json={"detail": "Too many."}, headers={"Retry-After": "7"})
    )
    with pytest.raises(typer.Exit):
        api.client().get("/x")
    err = capsys.readouterr().err
    assert "Slow down: Too many." in err and "Wait 7 s and try again." in err


@pytest.mark.usefixtures("logged_in")
def test_429_default_hint(respx_mock: respx.MockRouter, capsys: pytest.CaptureFixture[str]) -> None:
    respx_mock.get(f"{API_URL}/x").mock(return_value=httpx.Response(429, json={"detail": "x"}))
    with pytest.raises(typer.Exit):
        api.client().get("/x")
    assert "Wait a moment and try again." in capsys.readouterr().err


@pytest.mark.usefixtures("logged_in")
def test_server_down(respx_mock: respx.MockRouter, capsys: pytest.CaptureFixture[str]) -> None:
    respx_mock.get(f"{API_URL}/x").mock(side_effect=httpx.ConnectError("refused"))
    with pytest.raises(typer.Exit):
        api.client().get("/x")
    err = capsys.readouterr().err
    assert "Can't reach the server" in err and "uvicorn app.main:app --port" in err


@pytest.mark.usefixtures("logged_in")
def test_server_down_hosted_env_has_no_dev_hint(
    respx_mock: respx.MockRouter, capsys: pytest.CaptureFixture[str]
) -> None:
    url = "https://api.example.com"
    config.save_config({"active_env": "prod", "profiles": {"prod": {"api_url": url}}})
    config.set_profile_credentials("prod", agent_name="a", agent_token="t")
    paths.write_json(paths.server_api_path(), {url: {"level": API_LEVEL, "at": time.time()}})
    respx_mock.get(f"{url}/x").mock(side_effect=httpx.ConnectError("refused"))
    with pytest.raises(typer.Exit):
        api.Api(url, "t", as_me=False).get("/x")
    err = " ".join(capsys.readouterr().err.split())
    assert "Can't reach the server" in err and "uvicorn" not in err
    assert "Check your internet connection" in err


def test_not_logged_in(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(typer.Exit):
        api.client()
    assert "sqr login" in capsys.readouterr().err


def test_resolve_slug_walks_up(home: Path, linked: Callable[[str], None]) -> None:
    linked("maths")
    sub = home / "a" / "b"
    sub.mkdir(parents=True)
    assert project.linked_slug(sub) == "maths"
    assert project.resolve_slug("other") == "other"
