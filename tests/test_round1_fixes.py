"""Round 1 QA fixes: overview failed state, goal clear/-p, login prompts, init hint, bad .sqr."""

import json
import socket
from collections.abc import Callable
from pathlib import Path

import httpx
import pytest
import respx
from typer.testing import Result

from sqr import config
from tests.conftest import API_URL

Run = Callable[..., Result]
NOW = "2026-12-08T10:00:00Z"


def overview_with(status: str) -> dict:
    session = {"status": status, "created_at": NOW, "ended_at": NOW, "summary_md": None}
    project = {
        "slug": "maths", "name": "maths", "active_subgoal": None, "last_session": session,
        "decision_count": 0, "pending_proposals": 0,
    }  # fmt: skip
    return {
        "app_name": "X", "env": "local",
        "totals": {"spaces": 1, "projects": 1, "questions": 0, "proposals": 0},
        "spaces": [{"id": 1, "name": "School", "projects": [project]}],
    }  # fmt: skip


@pytest.mark.usefixtures("logged_in")
@pytest.mark.parametrize(
    ("status", "text"),
    [
        ("failed", "check-out failed · retry: sqr checkout --retry"),
        ("processing", "checking out…"),
    ],
)
def test_overview_session_status(
    run: Run, respx_mock: respx.MockRouter, status: str, text: str
) -> None:
    respx_mock.get(f"{API_URL}/overview").mock(
        return_value=httpx.Response(200, json=overview_with(status))
    )
    r = run()
    assert r.exit_code == 0, r.stderr
    assert text in r.stdout


@pytest.mark.usefixtures("logged_in")
def test_overview_ready_has_no_status_text(run: Run, respx_mock: respx.MockRouter) -> None:
    respx_mock.get(f"{API_URL}/overview").mock(
        return_value=httpx.Response(200, json=overview_with("ready"))
    )
    r = run()
    assert "failed" not in r.stdout and "checking out" not in r.stdout


def _goal_mocks(respx_mock: respx.MockRouter, goal: str) -> respx.Route:
    respx_mock.get(f"{API_URL}/projects/maths").mock(
        return_value=httpx.Response(
            200, json={"name": "Maths", "slug": "maths", "top_goal_md": goal}
        )
    )
    return respx_mock.patch(f"{API_URL}/projects/maths").mock(
        return_value=httpx.Response(200, json={})
    )


def _editor(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, content: str) -> None:
    script = tmp_path / "ed.sh"
    script.write_text(f"#!/bin/sh\nprintf '%s' '{content}' > \"$1\"\n")
    script.chmod(0o755)
    monkeypatch.setenv("EDITOR", str(script))


@pytest.mark.usefixtures("logged_in")
def test_goal_edit_empty_asks_and_declines(
    run: Run, respx_mock: respx.MockRouter, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    patch = _goal_mocks(respx_mock, "Old goal")
    _editor(tmp_path, monkeypatch, "  ")
    r = run("--as-me", "goal", "maths", "--edit", input="\n")
    assert r.exit_code == 0, r.stderr
    assert "Clear the top goal?" in r.stdout
    assert patch.call_count == 0


@pytest.mark.usefixtures("logged_in")
def test_goal_edit_empty_confirmed(
    run: Run, respx_mock: respx.MockRouter, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    patch = _goal_mocks(respx_mock, "Old goal")
    _editor(tmp_path, monkeypatch, "")
    r = run("--as-me", "goal", "-p", "maths", "--edit", input="y\n")
    assert r.exit_code == 0, r.stderr
    assert json.loads(patch.calls.last.request.content) == {"top_goal_md": ""}


@pytest.mark.usefixtures("logged_in")
def test_goal_project_option(run: Run, respx_mock: respx.MockRouter) -> None:
    _goal_mocks(respx_mock, "Ace it")
    r = run("goal", "-p", "maths")
    assert r.exit_code == 0, r.stderr
    assert "Ace it" in r.stdout


def test_login_prompts_agent_name_default(
    run: Run, respx_mock: respx.MockRouter, monkeypatch: pytest.MonkeyPatch
) -> None:
    respx_mock.get(f"{API_URL}/meta").mock(
        return_value=httpx.Response(
            200, json={"app_name": "X", "env": "local", "version": "0", "auth": "local"}
        )
    )
    config.save_config({"profiles": {"local": {"api_url": API_URL}}})
    monkeypatch.setattr(socket, "gethostname", lambda: "mbp.local")
    route = respx_mock.post(f"{API_URL}/agents").mock(
        return_value=httpx.Response(201, json={"id": 1, "name": "mbp", "token": "t"})
    )
    r = run("login", input="\nown-tok\n")
    assert r.exit_code == 0, r.stderr
    assert "Agent name" in r.stdout and "[mbp]" in r.stdout
    assert json.loads(route.calls.last.request.content) == {"name": "mbp"}
    assert "GetPassWarning" not in r.stdout + r.stderr
    assert route.calls.last.request.headers["Authorization"] == "Bearer own-tok"


def test_login_explicit_agent_name(run: Run, respx_mock: respx.MockRouter) -> None:
    respx_mock.get(f"{API_URL}/meta").mock(
        return_value=httpx.Response(
            200, json={"app_name": "X", "env": "local", "version": "0", "auth": "local"}
        )
    )
    config.save_config({"profiles": {"local": {"api_url": API_URL}}})
    route = respx_mock.post(f"{API_URL}/agents").mock(
        return_value=httpx.Response(201, json={"id": 1, "name": "x", "token": "t"})
    )
    r = run("login", "--agent", "x", input="tok\n")
    assert r.exit_code == 0, r.stderr
    assert json.loads(route.calls.last.request.content) == {"name": "x"}


def _init_mocks(respx_mock: respx.MockRouter, project: dict) -> None:
    respx_mock.get(f"{API_URL}/spaces").mock(
        return_value=httpx.Response(200, json=[{"id": 4, "name": "School", "rules_md": ""}])
    )
    respx_mock.get(f"{API_URL}/projects", params={"space_id": "4"}).mock(
        return_value=httpx.Response(200, json=[project])
    )


@pytest.mark.usefixtures("logged_in")
def test_init_hint_only_when_goal_empty(run: Run, respx_mock: respx.MockRouter) -> None:
    _init_mocks(respx_mock, {"id": 1, "slug": "maths", "name": "Maths", "top_goal_md": ""})
    r = run("init", "--space", "School", "--project", "maths")
    assert "sqr --as-me goal --edit" in r.stdout


@pytest.mark.usefixtures("logged_in")
def test_init_no_hint_when_goal_set(run: Run, respx_mock: respx.MockRouter) -> None:
    _init_mocks(respx_mock, {"id": 1, "slug": "maths", "name": "Maths", "top_goal_md": "Pass"})
    r = run("init", "--space", "School", "--project", "maths")
    assert r.exit_code == 0, r.stderr
    assert "goal --edit" not in r.stdout


@pytest.mark.usefixtures("logged_in")
def test_board_with_broken_sqr(run: Run, home: Path) -> None:
    (home / ".sqr").write_text("this is [not toml\n")
    r = run("board")
    assert r.exit_code == 1
    assert "Invalid .sqr" in r.stderr
