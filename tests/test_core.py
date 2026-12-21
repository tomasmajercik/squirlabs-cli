"""Core: config files, token choice, error messages, project link."""

import os
import stat
import sys
from collections.abc import Callable
from pathlib import Path

import httpx
import pytest
import respx
import typer

from sqr import api, config, project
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
    [(403, "Not allowed"), (404, "Not found"), (409, "Conflict"), (422, "Invalid input")],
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
def test_server_down(respx_mock: respx.MockRouter, capsys: pytest.CaptureFixture[str]) -> None:
    respx_mock.get(f"{API_URL}/x").mock(side_effect=httpx.ConnectError("refused"))
    with pytest.raises(typer.Exit):
        api.client().get("/x")
    assert "Can't reach the server" in capsys.readouterr().err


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
