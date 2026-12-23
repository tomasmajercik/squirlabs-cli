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
    {"id": 70, "number": 7, "title": "Past exams", "done_when_md": "5 solved", "status": "active",
     "tasks_done": 3, "tasks_total": 7},
    {"id": 80, "number": 8, "title": "Notes", "done_when_md": "", "status": "planned",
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
    assert "goal 7" in result.stdout
    assert "Past exams" in result.stdout
    assert "3/7" in result.stdout
    assert "done when: 5 solved" in result.stdout


@pytest.mark.usefixtures("logged_in")
def test_sub_add_start(run: Run, respx_mock: respx.MockRouter) -> None:
    route = respx_mock.post(f"{API_URL}/projects/maths/subgoals").mock(
        return_value=httpx.Response(
            201, json={"id": 90, "number": 9, "title": "T", "status": "active"}
        )
    )
    result = run(
        "--as-me", "sub", "add", "T", "--done-when", "all", "--start", "--due", "2027-01-31",
        "-p", "maths",
    )  # fmt: skip
    assert result.exit_code == 0, result.stderr
    assert json.loads(route.calls.last.request.content) == {
        "title": "T",
        "done_when_md": "all",
        "status": "active",
        "due_on": "2027-01-31",
    }
    assert "Goal 9 added" in result.stdout
    assert route.calls.last.request.headers["Authorization"] == f"Bearer {OWNER_TOKEN}"


@pytest.mark.usefixtures("logged_in")
def test_sub_add_as_agent_hint(run: Run, respx_mock: respx.MockRouter) -> None:
    respx_mock.post(f"{API_URL}/projects/maths/subgoals").mock(
        return_value=httpx.Response(403, json={"detail": "Owner only."})
    )
    result = run("sub", "add", "T", "-p", "maths")
    assert result.exit_code == 1
    assert "--as-me" in result.stderr


def _subs(respx_mock: respx.MockRouter) -> None:
    respx_mock.get(f"{API_URL}/projects/maths/subgoals").mock(
        return_value=httpx.Response(200, json=SUBS)
    )


@pytest.mark.usefixtures("logged_in")
def test_sub_start_and_done(
    run: Run, respx_mock: respx.MockRouter, linked: Callable[[str], None]
) -> None:
    linked("maths")
    _subs(respx_mock)
    route = respx_mock.patch(f"{API_URL}/subgoals/70").mock(
        return_value=httpx.Response(200, json={"id": 70, "number": 7, "status": "x"})
    )
    r = run("--as-me", "sub", "start", "7")
    assert r.exit_code == 0 and "Goal 7 is now active" in r.stdout
    assert json.loads(route.calls.last.request.content) == {"status": "active"}
    assert run("--as-me", "sub", "done", "#7").exit_code == 0
    assert json.loads(route.calls.last.request.content) == {"status": "done"}
    assert run("--as-me", "sub", "done", "past").exit_code == 0  # by title


@pytest.mark.usefixtures("logged_in")
def test_sub_done_as_agent_hint(
    run: Run, respx_mock: respx.MockRouter, linked: Callable[[str], None]
) -> None:
    linked("maths")
    _subs(respx_mock)
    respx_mock.patch(f"{API_URL}/subgoals/70").mock(
        return_value=httpx.Response(403, json={"detail": "Owner only."})
    )
    result = run("sub", "done", "7")
    assert result.exit_code == 1
    assert "--as-me" in result.stderr


@pytest.mark.usefixtures("logged_in")
def test_sub_unknown_and_ambiguous(
    run: Run, respx_mock: respx.MockRouter, linked: Callable[[str], None]
) -> None:
    linked("maths")
    respx_mock.get(f"{API_URL}/projects/maths/subgoals").mock(
        return_value=httpx.Response(
            200,
            json=[
                {"id": 1, "number": 1, "title": "Exam notes", "status": "planned"},
                {"id": 2, "number": 2, "title": "Exam drills", "status": "planned"},
                {"id": 3, "number": 3, "title": "Cleanup", "status": "done"},
                {"id": 4, "number": 4, "title": "Cleanup", "status": "planned"},
            ],
        )
    )
    r = run("--as-me", "sub", "start", "9")
    assert r.exit_code == 1 and "No goal 9" in r.stderr
    r = run("--as-me", "sub", "start", "exam")
    assert r.exit_code == 1
    assert "goal 1: Exam notes" in r.stderr and "goal 2: Exam drills" in r.stderr
    r = run("--as-me", "sub", "start", "nothing")
    assert r.exit_code == 1 and "No goal matches" in r.stderr
    # an exact title that occurs twice prefers the one that isn't done
    respx_mock.patch(f"{API_URL}/subgoals/4").mock(
        return_value=httpx.Response(200, json={"id": 4, "number": 4, "status": "active"})
    )
    assert run("--as-me", "sub", "start", "cleanup").exit_code == 0


@pytest.mark.usefixtures("logged_in")
def test_sub_due(run: Run, respx_mock: respx.MockRouter, linked: Callable[[str], None]) -> None:
    linked("maths")
    _subs(respx_mock)
    route = respx_mock.patch(f"{API_URL}/subgoals/70").mock(
        return_value=httpx.Response(200, json={"id": 70, "number": 7})
    )
    assert run("--as-me", "sub", "due", "7", "2027-01-31").exit_code == 0
    assert json.loads(route.calls.last.request.content) == {"due_on": "2027-01-31"}
    assert run("--as-me", "sub", "due", "7", "none").exit_code == 0
    assert json.loads(route.calls.last.request.content) == {"due_on": None}
    r = run("--as-me", "sub", "due", "7", "tomorrow")
    assert r.exit_code == 1 and "YYYY-MM-DD" in r.stderr


@pytest.mark.usefixtures("logged_in")
def test_sub_list_due_overdue_and_closed(
    run: Run, respx_mock: respx.MockRouter, linked: Callable[[str], None]
) -> None:
    linked("maths")
    respx_mock.get(f"{API_URL}/projects/maths/subgoals").mock(
        return_value=httpx.Response(
            200,
            json=[
                {"id": 1, "number": 1, "title": "Late", "status": "active", "due_on": "2020-01-01"},
                {"id": 2, "number": 2, "title": "Far", "status": "planned", "due_on": "2999-01-01"},
                {
                    "id": 3, "number": 3, "title": "Auto", "status": "done",
                    "due_on": "2020-01-01", "auto_closed_at": "2026-12-16T10:00:00Z",
                },
            ],
        )
    )  # fmt: skip
    out = run("sub", "list").stdout
    lines = out.splitlines()
    assert "due 2020-01-01" in lines[0] and "overdue" in lines[0]
    assert "due 2999-01-01" in lines[1] and "overdue" not in lines[1]
    assert "closed by itself" in lines[2] and "overdue" not in lines[2]


@pytest.mark.usefixtures("logged_in")
def test_sub_reopen(run: Run, respx_mock: respx.MockRouter, linked: Callable[[str], None]) -> None:
    linked("maths")
    _subs(respx_mock)
    route = respx_mock.post(f"{API_URL}/subgoals/70/reopen").mock(
        return_value=httpx.Response(200, json={"id": 70, "number": 7, "status": "planned"})
    )
    r = run("--as-me", "sub", "reopen", "7")
    assert r.exit_code == 0, r.stderr
    assert "Goal 7 is open again" in r.stdout
    assert route.calls.last.request.headers["Authorization"] == f"Bearer {OWNER_TOKEN}"


@pytest.mark.usefixtures("logged_in")
def test_goal_group_and_sub_alias(
    run: Run, respx_mock: respx.MockRouter, linked: Callable[[str], None]
) -> None:
    linked("maths")
    respx_mock.get(f"{API_URL}/projects/maths/subgoals").mock(
        return_value=httpx.Response(200, json=SUBS)
    )
    for name in ("goal", "sub"):
        result = run(name, "list")
        assert result.exit_code == 0, result.stderr
        assert "goal 7" in result.stdout


def test_help_says_goal_not_sub(run: Run) -> None:
    out = run("--help").stdout
    assert "goal" in out and "sub-goal" not in out.lower()
    lines = [ln for ln in out.splitlines() if ln.strip().startswith(("│ sub ", "sub "))]
    assert lines == []  # the alias is hidden
    group = run("goal", "--help").stdout
    assert "list" in group and "sub-goal" not in group.lower()
