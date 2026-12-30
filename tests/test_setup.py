"""login, env, init."""

import json
import tomllib
from collections.abc import Callable
from pathlib import Path

import httpx
import pytest
import respx
from typer.testing import Result

from sqr import config
from sqr.commands import setup as setup_cmd
from tests.conftest import AGENT_TOKEN, API_URL, OWNER_TOKEN, file_mode

Run = Callable[..., Result]


def test_login_stores_credentials_privately(
    run: Run, respx_mock: respx.MockRouter, monkeypatch: pytest.MonkeyPatch
) -> None:
    respx_mock.get(f"{API_URL}/meta").mock(
        return_value=httpx.Response(
            200, json={"app_name": "X", "env": "local", "version": "0", "auth": "local"}
        )
    )
    route = respx_mock.post(f"{API_URL}/agents").mock(
        return_value=httpx.Response(201, json={"id": 1, "name": "work laptop", "token": "tok-1"})
    )
    monkeypatch.setenv("SQR_OWNER_TOKEN", "own-1")
    result = run("--env", "local", "login", "--agent", "work laptop", "--url", API_URL)
    assert result.exit_code == 0, result.stderr
    assert "Paired this device (work laptop)" in result.stdout
    assert "Next: sqr install" in " ".join(result.stdout.split())
    assert "tok-1" not in result.stdout + result.stderr
    assert route.calls.last.request.headers["Authorization"] == "Bearer own-1"
    assert json.loads(route.calls.last.request.content) == {"name": "work laptop"}

    assert file_mode(config.credentials_path()) == 0o600
    prof = config.get_profile("local")
    assert (prof.agent_name, prof.agent_token, prof.owner_token) == (
        "work laptop",
        "tok-1",
        "own-1",
    )
    assert prof.api_url == API_URL
    cfg_text = config.config_path().read_text(encoding="utf-8")
    assert "tok-1" not in cfg_text
    assert "own-1" not in cfg_text
    assert tomllib.loads(cfg_text)["profiles"]["local"]["api_url"] == API_URL


def test_login_prompts_hidden_owner_token(run: Run, respx_mock: respx.MockRouter) -> None:
    respx_mock.get(f"{API_URL}/meta").mock(
        return_value=httpx.Response(
            200, json={"app_name": "X", "env": "local", "version": "0", "auth": "local"}
        )
    )
    config.save_config({"profiles": {"local": {"api_url": API_URL}}})
    route = respx_mock.post(f"{API_URL}/agents").mock(
        return_value=httpx.Response(201, json={"id": 1, "name": "a", "token": "t"})
    )
    result = run("login", "--agent", "a", input="typed-owner\n")
    assert result.exit_code == 0, result.stderr
    assert "typed-owner" not in result.stdout
    assert route.calls.last.request.headers["Authorization"] == "Bearer typed-owner"


def test_login_bad_owner_token(run: Run, respx_mock: respx.MockRouter) -> None:
    respx_mock.get(f"{API_URL}/meta").mock(
        return_value=httpx.Response(
            200, json={"app_name": "X", "env": "local", "version": "0", "auth": "local"}
        )
    )
    config.save_config({"profiles": {"local": {"api_url": API_URL}}})
    respx_mock.post(f"{API_URL}/agents").mock(
        return_value=httpx.Response(401, json={"detail": "Unknown token."})
    )
    result = run("login", "--agent", "a", "--owner-token", "bad")
    assert result.exit_code == 1
    assert not config.credentials_path().exists()


@pytest.mark.usefixtures("logged_in")
def test_env_shows_active(run: Run, respx_mock: respx.MockRouter) -> None:
    respx_mock.get(f"{API_URL}/meta").mock(
        return_value=httpx.Response(200, json={"app_name": "X", "env": "local", "version": "0.1"})
    )
    respx_mock.get(f"{API_URL}/auth/me").mock(
        return_value=httpx.Response(200, json={"email": "local@localhost"})
    )
    result = run("env")
    assert result.exit_code == 0
    assert "local" in result.stdout
    assert API_URL in result.stdout
    assert "laptop" in result.stdout
    assert "agent token: stored" in result.stdout
    assert "owner token: stored" in result.stdout
    assert AGENT_TOKEN not in result.stdout
    assert OWNER_TOKEN not in result.stdout


@pytest.mark.usefixtures("logged_in")
def test_env_server_down(run: Run, respx_mock: respx.MockRouter) -> None:
    respx_mock.get(f"{API_URL}/meta").mock(side_effect=httpx.ConnectError("x"))
    result = run("env")
    assert result.exit_code == 0
    assert "not reachable" in result.stdout


def test_env_add_and_use(run: Run) -> None:
    assert run("env", "add", "prod", "https://sqr.example.com/").exit_code == 0
    assert run("env", "use", "prod").exit_code == 0
    cfg = config.load_config()
    assert cfg["active_env"] == "prod"
    assert cfg["profiles"]["prod"]["api_url"] == "https://sqr.example.com"
    assert config.get_profile().name == "prod"


def test_env_use_unknown(run: Run) -> None:
    result = run("env", "use", "nope")
    assert result.exit_code == 1
    assert "No env named 'nope'" in result.stderr


@pytest.mark.usefixtures("logged_in")
def test_init_non_interactive_creates_space_and_project(
    run: Run, respx_mock: respx.MockRouter, home: Path
) -> None:
    respx_mock.get(f"{API_URL}/spaces").mock(return_value=httpx.Response(200, json=[]))
    space_route = respx_mock.post(f"{API_URL}/spaces").mock(
        return_value=httpx.Response(201, json={"id": 4, "name": "School", "rules_md": ""})
    )
    respx_mock.get(f"{API_URL}/projects", params={"space_id": "4"}).mock(
        return_value=httpx.Response(200, json=[])
    )
    respx_mock.get(f"{API_URL}/projects").mock(return_value=httpx.Response(200, json=[]))
    proj_route = respx_mock.post(f"{API_URL}/projects").mock(
        return_value=httpx.Response(201, json={"id": 1, "slug": "maths", "name": "Maths"})
    )
    result = run("init", "--space", "School", "--project", "maths", "--name", "Maths")
    assert result.exit_code == 0, result.stderr
    assert json.loads(space_route.calls.last.request.content) == {"name": "School"}
    # Agents may not send top_goal_md / rules_md.
    assert json.loads(proj_route.calls.last.request.content) == {
        "space_id": 4,
        "slug": "maths",
        "name": "Maths",
    }
    assert tomllib.loads((home / ".sqr").read_text(encoding="utf-8")) == {"project": "maths"}
    assert "sqr --as-me goal --edit" in result.stdout
    assert proj_route.calls.last.request.headers["Authorization"] == f"Bearer {AGENT_TOKEN}"


@pytest.mark.usefixtures("logged_in")
def test_init_interactive_links_existing_project(
    run: Run, respx_mock: respx.MockRouter, home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    respx_mock.get(f"{API_URL}/spaces").mock(
        return_value=httpx.Response(200, json=[{"id": 4, "name": "School", "rules_md": ""}])
    )
    respx_mock.get(f"{API_URL}/projects", params={"space_id": "4"}).mock(
        return_value=httpx.Response(200, json=[{"id": 1, "slug": "maths", "name": "Maths"}])
    )
    respx_mock.get(f"{API_URL}/projects").mock(
        return_value=httpx.Response(
            200, json=[{"id": 1, "slug": "maths", "name": "Maths", "my_role": "owner"}]
        )
    )
    monkeypatch.setattr(setup_cmd, "_stdin_is_tty", lambda: True)
    result = run("init", input="maths\ny\n")
    assert result.exit_code == 0, result.stderr
    assert "already exists; linking" in result.stdout
    assert tomllib.loads((home / ".sqr").read_text(encoding="utf-8")) == {"project": "maths"}


@pytest.mark.usefixtures("logged_in")
def test_init_asks_before_overwriting(
    run: Run,
    respx_mock: respx.MockRouter,
    home: Path,
    linked: Callable[[str], None],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(setup_cmd, "_stdin_is_tty", lambda: True)
    linked("old")
    result = run("init", "--space", "School", "--project", "maths", input="n\n")
    assert result.exit_code == 0
    assert "already linked" in result.stdout
    assert (home / ".sqr").read_text(encoding="utf-8") == 'project = "old"\n'
    assert not respx_mock.calls


@pytest.mark.usefixtures("logged_in")
def test_init_force_overwrites(
    run: Run, respx_mock: respx.MockRouter, home: Path, linked: Callable[[str], None]
) -> None:
    linked("old")
    respx_mock.get(f"{API_URL}/spaces").mock(
        return_value=httpx.Response(200, json=[{"id": 4, "name": "School", "rules_md": ""}])
    )
    respx_mock.get(f"{API_URL}/projects", params={"space_id": "4"}).mock(
        return_value=httpx.Response(200, json=[{"id": 1, "slug": "maths", "name": "Maths"}])
    )
    respx_mock.get(f"{API_URL}/projects").mock(return_value=httpx.Response(200, json=[]))
    result = run("init", "--space", "School", "--project", "maths", "--force")
    assert result.exit_code == 0, result.stderr
    assert tomllib.loads((home / ".sqr").read_text(encoding="utf-8")) == {"project": "maths"}


@pytest.mark.usefixtures("logged_in")
def test_init_prints_goals_url(
    run: Run, respx_mock: respx.MockRouter, monkeypatch: pytest.MonkeyPatch
) -> None:
    respx_mock.get(f"{API_URL}/spaces").mock(
        return_value=httpx.Response(200, json=[{"id": 4, "name": "School"}])
    )
    respx_mock.get(f"{API_URL}/projects", params={"space_id": "4"}).mock(
        return_value=httpx.Response(200, json=[{"id": 1, "slug": "maths", "name": "Maths"}])
    )
    respx_mock.get(f"{API_URL}/projects").mock(return_value=httpx.Response(200, json=[]))
    monkeypatch.delenv("SQR_CONSOLE_URL", raising=False)
    r = run("init", "--space", "School", "--project", "maths")
    assert r.exit_code == 0, r.stderr
    assert "http://localhost:5173/p/maths/goals" in r.stdout
    (Path.cwd() / ".sqr").unlink()
    monkeypatch.setenv("SQR_CONSOLE_URL", "https://console.example/")
    r = run("init", "--space", "School", "--project", "maths")
    assert "https://console.example/p/maths/goals" in r.stdout
