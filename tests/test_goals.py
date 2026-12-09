"""goal and sub."""

import json
from collections.abc import Callable
from pathlib import Path

import httpx
import pytest
import respx
from typer.testing import Result

from tests.conftest import AGENT_TOKEN, API_URL, OWNER_TOKEN
from tests.test_spaces import make_editor

Run = Callable[..., Result]
PROJECT = {"id": 1, "slug": "maths", "name": "Maths", "top_goal_md": "Pass the exam."}
SUBS = [
    {"id": 7, "title": "Past exams", "done_when_md": "5 solved", "status": "active",
     "tasks_done": 3, "tasks_total": 7},
    {"id": 8, "title": "Notes", "done_when_md": "", "status": "planned",
     "tasks_done": 0, "tasks_total": 0},
]  # fmt: skip


@pytest.mark.usefixtures("logged_in")
def test_goal_show_uses_link(
    run: Run, respx_mock: respx.MockRouter, linked: Callable[[str], None]
) -> None:
    linked("maths")
    respx_mock.get(f"{API_URL}/projects/maths").mock(return_value=httpx.Response(200, json=PROJECT))
    result = run("goal")
    assert result.exit_code == 0, result.stderr
    assert "Pass the exam." in result.stdout


@pytest.mark.usefixtures("logged_in")
def test_goal_no_link(run: Run) -> None:
    result = run("goal")
    assert result.exit_code == 1
    assert "sqr init" in result.stderr


@pytest.mark.usefixtures("logged_in")
def test_goal_edit_as_owner(
    run: Run, respx_mock: respx.MockRouter, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("EDITOR", make_editor(tmp_path, "Ace it"))
    respx_mock.get(f"{API_URL}/projects/maths").mock(return_value=httpx.Response(200, json=PROJECT))
    patch = respx_mock.patch(f"{API_URL}/projects/maths").mock(
        return_value=httpx.Response(200, json={**PROJECT, "top_goal_md": "Ace it"})
    )
    result = run("--as-me", "goal", "maths", "--edit")
    assert result.exit_code == 0, result.stderr
    assert json.loads(patch.calls.last.request.content) == {"top_goal_md": "Ace it"}
    assert patch.calls.last.request.headers["Authorization"] == f"Bearer {OWNER_TOKEN}"


@pytest.mark.usefixtures("logged_in")
def test_goal_edit_as_agent_hint(
    run: Run, respx_mock: respx.MockRouter, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("EDITOR", make_editor(tmp_path, "Ace it"))
    respx_mock.get(f"{API_URL}/projects/maths").mock(return_value=httpx.Response(200, json=PROJECT))
    patch = respx_mock.patch(f"{API_URL}/projects/maths").mock(
        return_value=httpx.Response(403, json={"detail": "Agents cannot change the goal."})
    )
    result = run("goal", "maths", "--edit")
    assert result.exit_code == 1
    assert "--as-me" in result.stderr
    assert patch.calls.last.request.headers["Authorization"] == f"Bearer {AGENT_TOKEN}"


@pytest.mark.usefixtures("logged_in")
def test_sub_list(run: Run, respx_mock: respx.MockRouter, linked: Callable[[str], None]) -> None:
    linked("maths")
    respx_mock.get(f"{API_URL}/projects/maths/subgoals").mock(
        return_value=httpx.Response(200, json=SUBS)
    )
    result = run("sub", "list")
    assert result.exit_code == 0, result.stderr
    assert "#7" in result.stdout
    assert "Past exams" in result.stdout
    assert "3/7" in result.stdout
    assert "done when: 5 solved" in result.stdout


@pytest.mark.usefixtures("logged_in")
def test_sub_add_start(run: Run, respx_mock: respx.MockRouter) -> None:
    route = respx_mock.post(f"{API_URL}/projects/maths/subgoals").mock(
        return_value=httpx.Response(201, json={"id": 9, "title": "T", "status": "active"})
    )
    result = run("--as-me", "sub", "add", "T", "--done-when", "all", "--start", "-p", "maths")
    assert result.exit_code == 0, result.stderr
    assert json.loads(route.calls.last.request.content) == {
        "title": "T",
        "done_when_md": "all",
        "status": "active",
    }
    assert route.calls.last.request.headers["Authorization"] == f"Bearer {OWNER_TOKEN}"


@pytest.mark.usefixtures("logged_in")
def test_sub_add_as_agent_hint(run: Run, respx_mock: respx.MockRouter) -> None:
    respx_mock.post(f"{API_URL}/projects/maths/subgoals").mock(
        return_value=httpx.Response(403, json={"detail": "Owner only."})
    )
    result = run("sub", "add", "T", "-p", "maths")
    assert result.exit_code == 1
    assert "--as-me" in result.stderr


@pytest.mark.usefixtures("logged_in")
def test_sub_start_and_done(run: Run, respx_mock: respx.MockRouter) -> None:
    route = respx_mock.patch(f"{API_URL}/subgoals/7").mock(
        return_value=httpx.Response(200, json={"id": 7, "status": "x"})
    )
    assert run("--as-me", "sub", "start", "7").exit_code == 0
    assert json.loads(route.calls.last.request.content) == {"status": "active"}
    assert run("--as-me", "sub", "done", "7").exit_code == 0
    assert json.loads(route.calls.last.request.content) == {"status": "done"}


@pytest.mark.usefixtures("logged_in")
def test_sub_done_as_agent_hint(run: Run, respx_mock: respx.MockRouter) -> None:
    respx_mock.patch(f"{API_URL}/subgoals/7").mock(
        return_value=httpx.Response(403, json={"detail": "Owner only."})
    )
    result = run("sub", "done", "7")
    assert result.exit_code == 1
    assert "--as-me" in result.stderr
