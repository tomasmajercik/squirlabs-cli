"""task add / mv / edit / show."""

import json
from collections.abc import Callable

import httpx
import pytest
import respx
from typer.testing import Result

from tests.conftest import AGENT_TOKEN, API_URL, OWNER_TOKEN

pytestmark = pytest.mark.usefixtures("logged_in")

Run = Callable[..., Result]


def _task(**kw: object) -> dict[str, object]:
    base: dict[str, object] = {
        "id": 120,
        "number": 12,
        "project_id": 1,
        "subgoal_id": None,
        "title": "Read chapter 3",
        "notes_md": "",
        "column": "todo",
        "position": 0,
        "question_md": None,
        "blocker_md": None,
    }
    return {**base, **kw}


def _tasks(respx_mock: respx.MockRouter, slug: str = "maths") -> respx.Route:
    """The project's task list: #12 has the internal id 120."""
    return respx_mock.get(f"{API_URL}/projects/{slug}/tasks").mock(
        return_value=httpx.Response(200, json=[_task(), _task(id=130, number=13, title="Other")])
    )


def _subs(respx_mock: respx.MockRouter, slug: str = "maths", **sub: object) -> respx.Route:
    base = {"id": 70, "number": 7, "title": "Past exams", "status": "active"}
    return respx_mock.get(f"{API_URL}/projects/{slug}/subgoals").mock(
        return_value=httpx.Response(200, json=[{**base, **sub}])
    )


def test_add_uses_linked_project(
    respx_mock: respx.MockRouter, run: Run, linked: Callable[[str], None]
) -> None:
    linked("maths")
    _subs(respx_mock, id=4, number=4)
    route = respx_mock.post(f"{API_URL}/projects/maths/tasks").mock(
        return_value=httpx.Response(201, json=_task())
    )
    r = run("task", "add", "Read chapter 3", "--sub", "4", "--notes", "n")
    assert r.exit_code == 0, r.stderr
    assert r.stdout.strip() == "✓ #12 added to todo"
    assert r.stderr == ""
    body = json.loads(route.calls.last.request.content)
    assert body == {"title": "Read chapter 3", "column": "todo", "subgoal_id": 4, "notes_md": "n"}
    assert route.calls.last.request.headers["Authorization"] == f"Bearer {AGENT_TOKEN}"


def test_add_column_alias_and_project_option(respx_mock: respx.MockRouter, run: Run) -> None:
    respx_mock.get(f"{API_URL}/projects/p1/subgoals").mock(
        return_value=httpx.Response(200, json=[])
    )
    route = respx_mock.post(f"{API_URL}/projects/p1/tasks").mock(
        return_value=httpx.Response(201, json=_task(column="in_progress"))
    )
    r = run("task", "add", "x", "-c", "in-progress", "-p", "p1")
    assert r.exit_code == 0, r.stderr
    assert json.loads(route.calls.last.request.content)["column"] == "in_progress"


def test_add_defaults_to_active_subgoal(respx_mock: respx.MockRouter, run: Run) -> None:
    respx_mock.get(f"{API_URL}/projects/p1/subgoals").mock(
        return_value=httpx.Response(
            200,
            json=[
                {"id": 3, "number": 1, "title": "A", "status": "planned"},
                {"id": 7, "number": 2, "title": "B", "status": "active"},
            ],
        )
    )
    route = respx_mock.post(f"{API_URL}/projects/p1/tasks").mock(
        return_value=httpx.Response(201, json=_task(subgoal_id=7))
    )
    assert run("task", "add", "x", "-p", "p1").exit_code == 0
    assert json.loads(route.calls.last.request.content)["subgoal_id"] == 7
    assert run("task", "add", "y", "-p", "p1", "--no-sub").exit_code == 0
    assert "subgoal_id" not in json.loads(route.calls.last.request.content)


def test_add_sub_by_title_and_for(respx_mock: respx.MockRouter, run: Run) -> None:
    _subs(respx_mock, "p1", title="Past exams")
    route = respx_mock.post(f"{API_URL}/projects/p1/tasks").mock(
        return_value=httpx.Response(201, json=_task())
    )
    r = run("task", "add", "x", "-p", "p1", "--sub", "past", "--for", "human")
    assert r.exit_code == 0, r.stderr
    body = json.loads(route.calls.last.request.content)
    assert body["subgoal_id"] == 70 and body["assignee"] == "human"
    assert run("task", "add", "x", "-p", "p1", "--for", "nobody").exit_code == 1


def test_add_without_project_fails(run: Run) -> None:
    r = run("task", "add", "x")
    assert r.exit_code == 1
    assert "No project linked" in r.stderr


def test_add_decision_column_refused(run: Run) -> None:
    r = run("task", "add", "x", "-c", "decision", "-p", "p1")
    assert r.exit_code == 1
    assert "sqr ask" in r.stderr


def test_add_bad_column(run: Run) -> None:
    r = run("task", "add", "x", "-c", "nope", "-p", "p1")
    assert r.exit_code == 1
    assert "not a column" in r.stderr


def test_mv_accepts_hash_and_alias(
    respx_mock: respx.MockRouter, run: Run, linked: Callable[[str], None]
) -> None:
    linked("maths")
    _tasks(respx_mock)
    route = respx_mock.patch(f"{API_URL}/tasks/120").mock(
        return_value=httpx.Response(200, json=_task(column="validation"))
    )
    r = run("task", "mv", "#12", "validation", "--position", "0")
    assert r.exit_code == 0, r.stderr
    assert r.stdout.strip() == "✓ #12 → validation"
    assert r.stderr == ""
    assert json.loads(route.calls.last.request.content) == {"column": "validation", "position": 0}

    route = respx_mock.patch(f"{API_URL}/tasks/120").mock(
        return_value=httpx.Response(200, json=_task(column="in_progress"))
    )
    r = run("task", "mv", "12", "in-progress")
    assert r.exit_code == 0, r.stderr
    assert json.loads(route.calls.last.request.content) == {"column": "in_progress"}


def test_mv_done_as_agent_is_forbidden(
    respx_mock: respx.MockRouter, run: Run, linked: Callable[[str], None]
) -> None:
    linked("maths")
    _tasks(respx_mock)
    respx_mock.patch(f"{API_URL}/tasks/120").mock(
        return_value=httpx.Response(403, json={"detail": "Only the user can move it to done."})
    )
    r = run("task", "mv", "12", "done")
    assert r.exit_code == 1
    assert "Only the user can move it to done." in r.stderr
    assert "--as-me" in r.stderr


def test_mv_done_as_me_sends_owner_token(
    respx_mock: respx.MockRouter, run: Run, linked: Callable[[str], None]
) -> None:
    linked("maths")
    _tasks(respx_mock)
    route = respx_mock.patch(f"{API_URL}/tasks/120").mock(
        return_value=httpx.Response(200, json=_task(column="done"))
    )
    r = run("--as-me", "task", "mv", "12", "done")
    assert r.exit_code == 0, r.stderr
    assert route.calls.last.request.headers["Authorization"] == f"Bearer {OWNER_TOKEN}"
    assert "#12 → done" in r.stdout


def test_mv_decision_points_to_ask(run: Run) -> None:
    r = run("task", "mv", "12", "decision")
    assert r.exit_code == 1
    assert 'sqr ask 12 "question"' in r.stderr


def test_mv_server_422_shown(
    respx_mock: respx.MockRouter, run: Run, linked: Callable[[str], None]
) -> None:
    linked("maths")
    _tasks(respx_mock)
    respx_mock.patch(f"{API_URL}/tasks/120").mock(
        return_value=httpx.Response(422, json={"detail": "Needs a question."})
    )
    r = run("task", "mv", "12", "todo")
    assert r.exit_code == 1
    assert "Needs a question." in r.stderr


def test_bad_task_id(run: Run) -> None:
    r = run("task", "mv", "abc", "todo")
    assert r.exit_code == 1
    assert "not a number" in r.stderr


def test_unknown_task_number(
    respx_mock: respx.MockRouter, run: Run, linked: Callable[[str], None]
) -> None:
    linked("maths")
    _tasks(respx_mock)
    r = run("task", "mv", "99", "todo")
    assert r.exit_code == 1
    assert "No task #99 in maths." in r.stderr


def test_old_server_without_numbers(
    respx_mock: respx.MockRouter, run: Run, linked: Callable[[str], None]
) -> None:
    linked("maths")
    respx_mock.get(f"{API_URL}/projects/maths/tasks").mock(
        return_value=httpx.Response(200, json=[{"id": 12, "title": "x", "column": "todo"}])
    )
    r = run("task", "mv", "12", "todo")
    assert r.exit_code == 1
    assert "older than this sqr" in r.stderr


def test_every_request_sends_api_level(
    respx_mock: respx.MockRouter, run: Run, linked: Callable[[str], None]
) -> None:
    linked("maths")
    route = _tasks(respx_mock)
    run("task", "mv", "12", "todo")
    assert route.calls.last.request.headers["X-Sqr-Api"] == "2"


def test_426_says_update(
    respx_mock: respx.MockRouter, run: Run, linked: Callable[[str], None]
) -> None:
    linked("maths")
    respx_mock.get(f"{API_URL}/projects/maths/tasks").mock(
        return_value=httpx.Response(426, json={"detail": "This sqr is out of date."})
    )
    r = run("task", "mv", "12", "todo")
    assert r.exit_code == 1
    assert "out of date" in r.stderr and "sqr update" in r.stderr


def test_mv_done_reports_sub_goal_closing(
    respx_mock: respx.MockRouter, run: Run, linked: Callable[[str], None]
) -> None:
    linked("maths")
    _tasks(respx_mock)
    _subs(respx_mock, status="done", auto_closed_at="2026-12-16T10:00:00Z")
    respx_mock.patch(f"{API_URL}/tasks/120").mock(
        return_value=httpx.Response(200, json=_task(column="done", subgoal_id=70))
    )
    r = run("task", "mv", "12", "done")
    assert r.exit_code == 0, r.stderr
    assert "Goal 7 closed itself: all its tasks are done." in r.stdout


def test_mv_done_without_closing_prints_nothing_extra(
    respx_mock: respx.MockRouter, run: Run, linked: Callable[[str], None]
) -> None:
    linked("maths")
    _tasks(respx_mock)
    _subs(respx_mock)
    respx_mock.patch(f"{API_URL}/tasks/120").mock(
        return_value=httpx.Response(200, json=_task(column="done", subgoal_id=70))
    )
    r = run("task", "mv", "12", "done")
    assert r.stdout.strip() == "✓ #12 → done"


def test_mv_survives_failing_sub_goal_read(
    respx_mock: respx.MockRouter, run: Run, linked: Callable[[str], None]
) -> None:
    linked("maths")
    _tasks(respx_mock)
    respx_mock.get(f"{API_URL}/projects/maths/subgoals").mock(return_value=httpx.Response(500))
    respx_mock.patch(f"{API_URL}/tasks/120").mock(
        return_value=httpx.Response(200, json=_task(column="done", subgoal_id=70))
    )
    r = run("task", "mv", "12", "done")
    assert r.exit_code == 0, r.stderr


def test_edit(respx_mock: respx.MockRouter, run: Run, linked: Callable[[str], None]) -> None:
    linked("maths")
    _tasks(respx_mock)
    _subs(respx_mock, id=30, number=3)
    route = respx_mock.patch(f"{API_URL}/tasks/120").mock(
        return_value=httpx.Response(200, json=_task(title="New"))
    )
    r = run("task", "edit", "#12", "--title", "New", "--blocker", "", "--sub", "3")
    assert r.exit_code == 0, r.stderr
    assert r.stdout.strip() == "✓ #12 updated"
    assert r.stderr == ""
    assert json.loads(route.calls.last.request.content) == {
        "title": "New",
        "blocker_md": None,
        "subgoal_id": 30,
    }


def test_edit_for(respx_mock: respx.MockRouter, run: Run, linked: Callable[[str], None]) -> None:
    linked("maths")
    _tasks(respx_mock)
    route = respx_mock.patch(f"{API_URL}/tasks/120").mock(
        return_value=httpx.Response(200, json=_task())
    )
    assert run("task", "edit", "12", "--for", "agent").exit_code == 0
    assert json.loads(route.calls.last.request.content) == {"assignee": "agent"}


def test_edit_nothing(run: Run) -> None:
    r = run("task", "edit", "12")
    assert r.exit_code == 1
    assert "Nothing to change" in r.stderr


def test_show_lists_events(
    respx_mock: respx.MockRouter, run: Run, linked: Callable[[str], None]
) -> None:
    linked("maths")
    _tasks(respx_mock)
    events = [
        {
            "id": 31,
            "task_id": 12,
            "agent_id": 2,
            "agent_name": "laptop",
            "kind": "move",
            "before_json": {"column": "todo", "position": 0},
            "after_json": {"column": "validation", "position": 0},
            "undone_at": None,
            "created_at": "2026-03-12T14:05:00+00:00",
        },
        {
            "id": 30,
            "task_id": 12,
            "agent_id": None,
            "agent_name": None,
            "kind": "create",
            "before_json": None,
            "after_json": {"title": "Read chapter 3", "column": "todo"},
            "undone_at": "2026-03-12T15:00:00+00:00",
            "created_at": "2026-03-12T13:00:00+00:00",
        },
    ]
    respx_mock.get(f"{API_URL}/tasks/120").mock(
        return_value=httpx.Response(
            200,
            json=_task(
                column="validation",
                blocker_md="waiting on notes",
                notes_md="a\nb",
                events=events,
                assignee="human",
                subgoal_number=7,
                legacy_number=88,
            ),
        )
    )
    r = run("task", "show", "12")
    assert r.exit_code == 0, r.stderr
    out = r.stdout
    assert "#12  Read chapter 3" in out
    assert "waiting on notes" in out
    assert "31" in out and "laptop" in out and "todo → validation" in out
    assert "you" in out and "added" in out
    assert "(undone)" in out
    assert "was #88" in out
    assert "for        you" in out
    assert "goal       7" in out
    assert "column     validation" in out


def test_verify_uses_owner_token_and_undo(
    respx_mock: respx.MockRouter, run: Run, linked: Callable[[str], None]
) -> None:
    linked("maths")
    tasks_route = _tasks(respx_mock)
    route = respx_mock.patch(f"{API_URL}/tasks/120").mock(
        return_value=httpx.Response(200, json=_task(column="done", verified_at="2026-12-11"))
    )
    r = run("task", "verify", "12")
    assert r.exit_code == 0, r.stderr
    assert "verified" in r.stdout
    assert tasks_route.calls.last.request.headers["authorization"] == f"Bearer {OWNER_TOKEN}"
    req = route.calls.last.request
    assert json.loads(req.content) == {"verified": True}
    assert req.headers["authorization"] == f"Bearer {OWNER_TOKEN}"
    r = run("task", "verify", "#12", "--undo")
    assert r.exit_code == 0, r.stderr
    assert json.loads(route.calls.last.request.content) == {"verified": False}


def test_show_marks_verified_done(
    respx_mock: respx.MockRouter, run: Run, linked: Callable[[str], None]
) -> None:
    linked("maths")
    _tasks(respx_mock)
    respx_mock.get(f"{API_URL}/tasks/120").mock(
        return_value=httpx.Response(
            200, json={**_task(column="done", verified_at="2026-12-11"), "events": []}
        )
    )
    assert "✓ verified" in run("task", "show", "12").stdout


def test_goal_option_is_the_visible_name(
    respx_mock: respx.MockRouter, run: Run, linked: Callable[[str], None]
) -> None:
    linked("maths")
    _subs(respx_mock, id=4, number=4)
    route = respx_mock.post(f"{API_URL}/projects/maths/tasks").mock(
        return_value=httpx.Response(201, json=_task())
    )
    r = run("task", "add", "A", "--goal", "4")
    assert r.exit_code == 0, r.stderr
    assert json.loads(route.calls.last.request.content)["subgoal_id"] == 4
    r = run("task", "add", "A", "--no-goal")
    assert r.exit_code == 0, r.stderr
    assert "subgoal_id" not in json.loads(route.calls.last.request.content)
    help_ = run("task", "add", "--help").stdout
    assert "--goal" in help_ and "--sub" not in help_ and "sub-goal" not in help_.lower()
