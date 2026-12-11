"""sqr checkin: screen, interactive flow, --md."""

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
import pytest
import respx
from typer.testing import Result

from sqr import config
from sqr.commands import checkin as checkin_cmd
from tests.conftest import AGENT_TOKEN, API_URL, OWNER_TOKEN

pytestmark = pytest.mark.usefixtures("logged_in")


@pytest.fixture(autouse=True)
def _terminal(monkeypatch: pytest.MonkeyPatch) -> None:
    """The interactive tests drive the prompts from a pipe; pretend it is a terminal."""
    monkeypatch.setattr(checkin_cmd, "has_terminal", lambda: True)


Run = Callable[..., Result]
NOW = "2026-12-08T10:00:00Z"


def task(tid: int, title: str, **kw: Any) -> dict[str, Any]:
    return {
        "id": tid, "project_id": 1, "subgoal_id": 3, "title": title, "notes_md": "",
        "column": "todo", "position": 0, "question_md": None, "blocker_md": None,
        "created_at": NOW, "updated_at": NOW, **kw,
    }  # fmt: skip


def session(status: str = "ready", **kw: Any) -> dict[str, Any]:
    return {
        "id": 5, "project_id": 1, "agent_id": 1, "agent_name": "laptop", "kind": "checkout",
        "note": "3.14 still wrong", "summary_md": "Finished 3.10 to 3.13. Stuck on 3.14.",
        "next_step_json": None, "status": status, "error": None, "ended_at": NOW,
        "created_at": NOW, **kw,
    }  # fmt: skip


def checkin_data(**kw: Any) -> dict[str, Any]:
    sub = {"id": 3, "title": "Linear algebra past exams", "status": "active"}
    data: dict[str, Any] = {
        "project": {"id": 1, "slug": "maths", "name": "Maths"},
        "space": {"id": 1, "name": "School"},
        "last_session": session(),
        "last_ready_session": session(),
        "latest_handoff": None,
        "heading": {
            "top_goal_md": "Pass the final\nwith a B",
            "top_goal_first_line": "Pass the final",
            "active_subgoal": sub,
            "tasks_done": 3,
            "tasks_total": 7,
        },
        "since": None,
        "agent_events": [
            {
                "id": 31, "task_id": 12, "agent_id": 1, "agent_name": "laptop", "kind": "move",
                "before_json": {"column": "in_progress"}, "after_json": {"column": "validation"},
                "undone_at": None, "created_at": NOW,
            }
        ],
        "questions": [task(14, "Exercise 3.14", column="decision", question_md="Which method?")],
        "proposals": [
            {
                "id": 4, "project_id": 1, "session_id": None, "kind": "rewrite_goal",
                "payload_json": {"top_goal_md": "Pass with an A"}, "why": "Raised the bar",
                "status": "pending", "decided_at": None, "created_at": NOW,
            },
            {
                "id": 3, "project_id": 1, "session_id": None, "kind": "complete_subgoal",
                "payload_json": {"subgoal_id": 3}, "why": "All done",
                "status": "pending", "decided_at": None, "created_at": NOW,
            },
        ],
        "next_step": {"title": "Re-read example 3.6", "why": "It unblocks 3.14", "task_id": 20},
        "alternatives": [task(21, "Do exercise 4.1"), task(22, "Sketch notes")],
    }  # fmt: skip
    data.update(kw)
    return data


def mock_get(respx_mock: respx.MockRouter, data: dict[str, Any]) -> respx.Route:
    return respx_mock.get(f"{API_URL}/projects/maths/checkin").mock(
        return_value=httpx.Response(200, json=data)
    )


def mock_complete(respx_mock: respx.MockRouter) -> respx.Route:
    return respx_mock.post(f"{API_URL}/projects/maths/checkin/complete").mock(
        return_value=httpx.Response(200, json={"last_checkin_at": NOW})
    )


def test_md_output_and_complete(respx_mock: respx.MockRouter, run: Run) -> None:
    get = mock_get(respx_mock, checkin_data())
    complete = mock_complete(respx_mock)
    r = run("checkin", "maths", "--md")
    assert r.exit_code == 0, r.stderr
    out = r.stdout
    assert "## Last time" in out and '"3.14 still wrong"' in out
    assert "Pass the final" in out and "3/7" in out
    assert "event 31" in out
    assert "task #14" in out and "Which method?" in out
    assert 'sqr --as-me answer 14 "<answer>"' in out
    assert "proposal #4 (rewrite_goal)" in out and "sqr --as-me review accept 4" in out
    assert "task #20" in out and "alternative: task #21" in out
    assert out.index("proposal #3") < out.index("proposal #4")  # rewrite_goal last
    assert get.calls.last.request.headers["Authorization"] == f"Bearer {OWNER_TOKEN}"
    assert complete.call_count == 1
    assert complete.calls.last.request.headers["Authorization"] == f"Bearer {OWNER_TOKEN}"


def test_md_without_owner_token_skips_complete(respx_mock: respx.MockRouter, run: Run) -> None:
    config.set_profile_credentials("local", owner_token="")
    mock_get(respx_mock, checkin_data())
    complete = mock_complete(respx_mock)
    r = run("checkin", "maths", "--md")
    assert r.exit_code == 0, r.stderr
    assert complete.call_count == 0
    assert "no user token" in r.stderr


def test_screen_failed_last_session(
    respx_mock: respx.MockRouter, run: Run, linked: Callable[[str], None]
) -> None:
    linked("maths")
    failed = session("failed", error="boom")
    mock_get(respx_mock, checkin_data(last_session=failed, last_ready_session=None))
    mock_complete(respx_mock)
    r = run("checkin", input="\n\n\nq\n")
    assert r.exit_code == 0, r.stderr
    assert "check-out failed" in r.stdout
    assert "sqr checkout --retry" in r.stdout
    assert "3.14 still wrong" in r.stdout


def test_screen_content(respx_mock: respx.MockRouter, run: Run) -> None:
    mock_get(respx_mock, checkin_data())
    mock_complete(respx_mock)
    r = run("checkin", "maths", input="\n\n\nq\n")
    out = r.stdout
    assert "LOCAL" in out and "Maths · School" in out
    assert "LAST TIME" in out and "HEADING TO  Pass the final" in out
    assert "███" in out and "3/7" in out
    assert "AGENT DID" in out and "1. laptop: #12" in out
    assert "QUESTIONS (1)" in out and "#14" in out
    assert "Old goal" in out and "New goal" in out and "Pass with an A" in out
    assert "NEXT  Re-read example 3.6" in out and "why: It unblocks 3.14" in out


def test_interactive_answer_accept_enter(respx_mock: respx.MockRouter, run: Run) -> None:
    mock_get(respx_mock, checkin_data())
    complete = mock_complete(respx_mock)
    answer = respx_mock.post(f"{API_URL}/tasks/14/answer").mock(
        return_value=httpx.Response(200, json=task(14, "x"))
    )
    accept = respx_mock.post(f"{API_URL}/proposals/3/accept").mock(
        return_value=httpx.Response(200, json={})
    )
    reject = respx_mock.post(f"{API_URL}/proposals/4/reject").mock(
        return_value=httpx.Response(200, json={})
    )
    patch = respx_mock.patch(f"{API_URL}/tasks/20").mock(
        return_value=httpx.Response(200, json=task(20, "x", column="in_progress"))
    )
    # answer; proposal 3 accept; proposal 4 reject; Enter
    r = run("checkin", "maths", input="Lecture method\na\nr\n\n")
    assert r.exit_code == 0, r.stderr
    assert json.loads(answer.calls.last.request.content) == {"answer": "Lecture method"}
    assert accept.call_count == 1 and reject.call_count == 1
    assert json.loads(patch.calls.last.request.content) == {"column": "in_progress"}
    for route in (answer, accept, reject, patch, complete):
        assert route.calls.last.request.headers["Authorization"] == f"Bearer {OWNER_TOKEN}"
        assert AGENT_TOKEN not in route.calls.last.request.headers["Authorization"]
    assert complete.call_count == 1


def test_empty_answer_skips(respx_mock: respx.MockRouter, run: Run) -> None:
    mock_get(respx_mock, checkin_data(proposals=[]))
    mock_complete(respx_mock)
    answer = respx_mock.post(f"{API_URL}/tasks/14/answer")
    r = run("checkin", "maths", input="\nq\n")
    assert r.exit_code == 0, r.stderr
    assert answer.call_count == 0 and "Skipped" in r.stdout


def test_undo_then_other_option(respx_mock: respx.MockRouter, run: Run) -> None:
    mock_get(respx_mock, checkin_data(questions=[], proposals=[]))
    mock_complete(respx_mock)
    undo = respx_mock.post(f"{API_URL}/events/31/undo").mock(
        return_value=httpx.Response(200, json={"task": task(12, "x")})
    )
    patch = respx_mock.patch(f"{API_URL}/tasks/22").mock(
        return_value=httpx.Response(200, json=task(22, "x", column="in_progress"))
    )
    # u -> number 1; o -> pick 2
    r = run("checkin", "maths", input="u\n1\no\n2\n")
    assert r.exit_code == 0, r.stderr
    assert undo.call_count == 1
    assert json.loads(patch.calls.last.request.content) == {"column": "in_progress"}


def test_type_own_creates_task(respx_mock: respx.MockRouter, run: Run) -> None:
    mock_get(respx_mock, checkin_data(questions=[], proposals=[]))
    mock_complete(respx_mock)
    create = respx_mock.post(f"{API_URL}/projects/maths/tasks").mock(
        return_value=httpx.Response(201, json=task(30, "Mine", column="in_progress"))
    )
    r = run("checkin", "maths", input="t\nWrite proof sketch\n")
    assert r.exit_code == 0, r.stderr
    assert json.loads(create.calls.last.request.content) == {
        "title": "Write proof sketch",
        "column": "in_progress",
        "subgoal_id": 3,
    }


def test_c_launches_claude_in_project_folder(
    respx_mock: respx.MockRouter,
    run: Run,
    monkeypatch: pytest.MonkeyPatch,
    home: Path,
    linked: Callable[[str], None],
) -> None:
    linked("maths")
    mock_get(respx_mock, checkin_data(questions=[], proposals=[]))
    complete = mock_complete(respx_mock)
    respx_mock.patch(f"{API_URL}/tasks/20").mock(
        return_value=httpx.Response(200, json=task(20, "x"))
    )
    launched: list[Path] = []
    monkeypatch.setattr(checkin_cmd, "launch_claude", launched.append)
    r = run("checkin", input="c\n")
    assert r.exit_code == 0, r.stderr
    assert launched == [home.resolve()] or launched == [home]
    assert complete.call_count == 1


def test_read_only_without_owner_token(respx_mock: respx.MockRouter, run: Run) -> None:
    config.set_profile_credentials("local", owner_token="")
    get = mock_get(respx_mock, checkin_data())
    complete = mock_complete(respx_mock)
    r = run("checkin", "maths")
    assert r.exit_code == 0, r.stderr
    assert "Read-only" in r.stdout and "sqr login" in r.stdout
    assert get.calls.last.request.headers["Authorization"] == f"Bearer {AGENT_TOKEN}"
    assert complete.call_count == 0


def test_no_terminal_prints_view_exits_zero_and_does_not_complete(
    respx_mock: respx.MockRouter, run: Run, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(checkin_cmd, "has_terminal", lambda: False)
    mock_get(respx_mock, checkin_data())
    complete = mock_complete(respx_mock)
    r = run("checkin", "maths")
    assert r.exit_code == 0, r.stderr
    assert "Aborted" not in r.stdout + r.stderr
    assert "HEADING TO" in r.stdout and "--md" in r.stdout
    assert complete.call_count == 0


def test_next_step_in_decision_is_not_offered_as_go(respx_mock: respx.MockRouter, run: Run) -> None:
    data = checkin_data(next_step={"title": "Exercise 3.14", "why": "w", "task_id": 14})
    data["proposals"] = []
    mock_get(respx_mock, data)
    complete = mock_complete(respx_mock)
    patch = respx_mock.patch(f"{API_URL}/tasks/14")
    # skip the answer; Enter must not start #14; then quit
    r = run("checkin", "maths", input="\n\nq\n")
    assert r.exit_code == 0, r.stderr
    assert "answer the question first" in r.stdout
    assert "[Enter] go" not in r.stdout
    assert patch.call_count == 0
    assert complete.call_count == 1


def test_next_step_unblocked_after_answering(respx_mock: respx.MockRouter, run: Run) -> None:
    data = checkin_data(next_step={"title": "Exercise 3.14", "why": "w", "task_id": 14})
    data["proposals"] = []
    mock_get(respx_mock, data)
    mock_complete(respx_mock)
    respx_mock.post(f"{API_URL}/tasks/14/answer").mock(
        return_value=httpx.Response(200, json=task(14, "x"))
    )
    patch = respx_mock.patch(f"{API_URL}/tasks/14").mock(
        return_value=httpx.Response(200, json=task(14, "x", column="in_progress"))
    )
    r = run("checkin", "maths", input="Lecture\n\n")
    assert r.exit_code == 0, r.stderr
    assert "[Enter] go" in r.stdout
    assert patch.call_count == 1


def test_md_notes_blocked_next_step(respx_mock: respx.MockRouter, run: Run) -> None:
    mock_get(respx_mock, checkin_data(next_step={"title": "Exercise 3.14", "task_id": 14}))
    mock_complete(respx_mock)
    r = run("checkin", "maths", "--md")
    assert "answer the question on #14 first" in r.stdout


def test_md_no_note_when_next_step_is_not_a_question(
    respx_mock: respx.MockRouter, run: Run
) -> None:
    mock_get(respx_mock, checkin_data())
    mock_complete(respx_mock)
    assert "answer the question on" not in run("checkin", "maths", "--md").stdout


def test_last_time_skips_markdown_heading(respx_mock: respx.MockRouter, run: Run) -> None:
    ready = session(summary_md="## Done\n\nFinished 3.10 to 3.13.\n\n## Next\nMore.")
    mock_get(respx_mock, checkin_data(last_session=ready, last_ready_session=ready))
    mock_complete(respx_mock)
    md = run("checkin", "maths", "--md").stdout
    assert "Summary: Finished 3.10 to 3.13." in md and "## Done" not in md
    screen = run("checkin", "maths", input="\n\n\nq\n").stdout
    assert "Finished 3.10 to 3.13." in screen and "## Done" not in screen


def test_md_shows_handoff_offer_and_recent_sessions(
    respx_mock: respx.MockRouter, run: Any, linked: Any
) -> None:
    linked("maths")
    offer = session(id=9, kind="handoff", note="", summary_md="l1\nl2\nl3\nl4\nl5\nl6 hidden")
    since = [session(id=9, kind="handoff", note="pause"), session(id=8, note="earlier")]
    mock_get(respx_mock, checkin_data(handoff_offer=offer, sessions_since_checkin=since))
    mock_complete(respx_mock)
    out = run("checkin", "maths", "--md").stdout
    assert "## Hand-off available" in out and "l5" in out and "l6 hidden" not in out
    assert "laptop" in out
    assert out.index("## Hand-off available") < out.index("## Heading to")
    assert "- handoff · " in out and '"pause"' in out and "- checkout · " in out


def test_md_old_server_without_new_fields(
    respx_mock: respx.MockRouter, run: Any, linked: Any
) -> None:
    linked("maths")
    mock_get(respx_mock, checkin_data())
    mock_complete(respx_mock)
    out = run("checkin", "maths", "--md").stdout
    assert "Hand-off available" not in out and "Sessions since" not in out
