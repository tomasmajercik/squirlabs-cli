"""sqr checkin: screen, interactive flow, --md."""

import json
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any

import httpx
import pytest
import respx
import typer
from typer.testing import Result

from sqr import config
from sqr.commands import checkin as checkin_cmd
from tests.conftest import AGENT_TOKEN, API_URL, OWNER_TOKEN

pytestmark = pytest.mark.usefixtures("logged_in")

SID = "0b8f2c1e-aaaa-4bbb-8ccc-123456789abc"


@pytest.fixture(autouse=True)
def _terminal(monkeypatch: pytest.MonkeyPatch) -> None:
    """The interactive tests drive the prompts from a pipe; pretend it is a terminal."""
    monkeypatch.setattr(checkin_cmd, "has_terminal", lambda: True)


Run = Callable[..., Result]
NOW = "2026-12-08T10:00:00Z"


NUM = {12: 5, 14: 7, 20: 9, 21: 10, 22: 11, 30: 12}  # task id -> number: they must not be mixed up


def task(tid: int, title: str, **kw: Any) -> dict[str, Any]:
    return {
        "id": tid, "number": NUM.get(tid, tid), "project_id": 1, "subgoal_id": 3, "title": title,
        "notes_md": "",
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
    sub = {
        "id": 3,
        "number": 2,
        "title": "Linear algebra past exams",
        "status": "active",
        "due_on": None,
    }
    data: dict[str, Any] = {
        "project": {"id": 1, "slug": "maths", "name": "Maths"},
        "space": {"id": 1, "name": "School"},
        "last_session": session(),
        "last_ready_session": session(),
        "heading": {
            "top_goal_md": "Pass the final\nwith a B",
            "top_goal_first_line": "Pass the final",
            "active_subgoal": sub,
            "tasks_done": 3,
            "tasks_total": 7,
        },
        "since": None,
        "generated_at": "2026-12-16T09:00:00Z",
        "agent_events_total": 1,
        "closed_subgoals": [],
        "agent_events": [
            {
                "id": 31, "task_id": 12, "task_number": 5, "task_title": "T", "agent_id": 1,
                "agent_name": "laptop", "kind": "move",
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
                "subgoal_number": 2, "subgoal_title": "Linear algebra past exams",
                "status": "pending", "decided_at": None, "created_at": NOW,
            },
        ],
        "next_step": {
            "title": "Re-read example 3.6", "why": "It unblocks 3.14", "task_id": 20,
            "task_number": 9,
        },
        "alternatives": [task(21, "Do exercise 4.1"), task(22, "Sketch notes")],
    }  # fmt: skip
    data.update(kw)
    return data


def mock_get(
    respx_mock: respx.MockRouter,
    data: dict[str, Any],
    items: list[dict[str, Any]] | None = None,
    more: list[dict[str, Any]] | None = None,
    processing: int = 0,
) -> respx.Route:
    """The check-in, plus the saved-contexts list (empty unless given)."""
    mock_contexts(respx_mock, items, more, processing)
    return respx_mock.get(f"{API_URL}/projects/maths/checkin").mock(
        return_value=httpx.Response(200, json=data)
    )


def mock_complete(respx_mock: respx.MockRouter) -> respx.Route:
    """The "seen" call (#83)."""
    return respx_mock.post(f"{API_URL}/projects/maths/checkin/seen").mock(
        return_value=httpx.Response(200, json={"since": None})
    )


def ctx(short_id: str = "a1b2c3d", text: str | None = None, **kw: Any) -> dict[str, Any]:
    out: dict[str, Any] = {
        "id": 77, "short_id": short_id, "agent_name": "laptop", "created_at": NOW,
        "text": text if text is not None else CONTEXT_TEXT, "newer": 0, "board_changes": [],
        "next_now": None, "next_is_stale": False, "renumbered": [], "start_cwd": None,
    }  # fmt: skip
    out.update(kw)
    return out


CONTEXT_TEXT = (
    "## Context\nWe work on past exams.  Two spaces, [brackets] and **stars** stay.\n\n"
    "## User\nStarts from zero.\n\n## Done\n3.10.\n\n## In progress\nnone\n\n"
    "## Next\n#9: Re-read example 3.6.\n\n## Files\nnotes.md p. 4\n\n## Open questions\nnone\n"
)


def mock_contexts(
    respx_mock: respx.MockRouter,
    items: list[dict[str, Any]] | None = None,
    more: list[dict[str, Any]] | None = None,
    processing: int = 0,
) -> respx.Route:
    return respx_mock.get(f"{API_URL}/projects/maths/contexts").mock(
        return_value=httpx.Response(
            200, json={"items": items or [], "more": more or [], "processing": processing}
        )
    )


def mock_ref(respx_mock: respx.MockRouter, ref: str, status: int, body: Any) -> respx.Route:
    return respx_mock.get(f"{API_URL}/projects/maths/contexts/{ref}").mock(
        return_value=httpx.Response(status, json=body)
    )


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
    assert "AGENT DID" in out and "1. laptop: #5" in out
    assert "QUESTIONS (1)" in out and "#7" in out and "#14" not in out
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


def test_no_terminal_prints_view_and_marks_it_seen(
    respx_mock: respx.MockRouter, run: Run, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(checkin_cmd, "has_terminal", lambda: False)
    mock_get(respx_mock, checkin_data())
    complete = mock_complete(respx_mock)
    r = run("checkin", "maths")
    assert r.exit_code == 0, r.stderr
    assert "Aborted" not in r.stdout + r.stderr
    assert "HEADING TO" in r.stdout and "--md" in r.stdout
    assert complete.call_count == 1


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
    assert "answer the question on #7 first" in r.stdout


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


# --- --md: numbers, the seen call (#83) ----------------------------------------------------------


def md(run: Run, *args: str, **kw: Any) -> Any:
    return run("checkin", "--md", *args, **kw)


def test_md_output_numbers_and_seen(respx_mock: respx.MockRouter, run: Run) -> None:
    get = mock_get(respx_mock, checkin_data())
    seen = mock_complete(respx_mock)
    r = md(run, "maths")
    assert r.exit_code == 0, r.stderr
    out = r.stdout
    assert "## Last time" in out and '"3.14 still wrong"' in out
    assert "Pass the final" in out and "3/7" in out
    assert "goal 2: Linear algebra past exams" in out
    assert "event 31: laptop: #5 moved" in out
    assert "question for #7" in out and "Which method?" in out
    assert 'sqr --as-me answer 7 "<answer>"' in out
    assert "proposal 4 (rewrite_goal)" in out and "sqr --as-me review accept 4" in out
    assert "complete goal 2 (Linear algebra past exams)" in out
    assert out.index("proposal 3") < out.index("proposal 4")  # rewrite_goal last
    assert "## Next" in out and "Re-read example 3.6 (#9)" in out
    assert "alternative: #10" in out and "#21" not in out and "#20" not in out
    assert get.calls.last.request.headers["Authorization"] == f"Bearer {OWNER_TOKEN}"
    assert seen.call_count == 1
    assert json.loads(seen.calls.last.request.content) == {"until": "2026-12-16T09:00:00Z"}
    assert seen.calls.last.request.headers["Authorization"] == f"Bearer {OWNER_TOKEN}"


def test_md_without_owner_token_skips_seen_silently(respx_mock: respx.MockRouter, run: Run) -> None:
    config.set_profile_credentials("local", owner_token="")
    mock_get(respx_mock, checkin_data())
    seen = mock_complete(respx_mock)
    r = md(run, "maths")
    assert r.exit_code == 0, r.stderr
    assert seen.call_count == 0 and r.stderr == ""


def test_seen_only_when_every_event_was_printed(respx_mock: respx.MockRouter, run: Run) -> None:
    mock_get(respx_mock, checkin_data(agent_events_total=250))
    seen = mock_complete(respx_mock)
    assert md(run, "maths").exit_code == 0
    assert seen.call_count == 0


def test_seen_failure_does_not_break_the_output(respx_mock: respx.MockRouter, run: Run) -> None:
    mock_get(respx_mock, checkin_data())
    respx_mock.post(f"{API_URL}/projects/maths/checkin/seen").mock(
        return_value=httpx.Response(500, text="boom")
    )
    r = md(run, "maths")
    assert r.exit_code == 0 and "## Heading to" in r.stdout and "boom" not in r.stdout + r.stderr


def test_closed_subgoal_and_overdue_are_shown(respx_mock: respx.MockRouter, run: Run) -> None:
    data = checkin_data()
    data["heading"]["active_subgoal"]["due_on"] = "2020-01-01"
    data["closed_subgoals"] = [
        {"id": 8, "number": 4, "title": "Old exams", "status": "done", "due_on": None}
    ]
    mock_get(respx_mock, data)
    mock_complete(respx_mock)
    out = md(run, "maths").stdout
    assert "(due 2020-01-01, overdue)" in out
    assert "goal 4: Old exams closed itself" in out
    assert "`sqr --as-me goal reopen 4`" in out
    screen = run("checkin", "maths", input="\n\n\nq\n").stdout
    assert "overdue" in screen and "sqr --as-me goal reopen 4" in screen
    assert "HAND-OFF" not in screen


# --- --md: saved contexts ------------------------------------------------------------------------


def test_md_prints_context_byte_for_byte_with_exactly_one_next(
    respx_mock: respx.MockRouter, run: Run
) -> None:
    c = ctx(
        board_changes=[
            {"number": 9, "title": "Re-read", "kind": "moved", "from_column": "todo",
             "to_column": "done"},
            {"number": 12, "title": "New thing", "kind": "added", "from_column": None,
             "to_column": "todo"},
        ]
    )  # fmt: skip
    mock_get(respx_mock, checkin_data(), items=[c])
    mock_complete(respx_mock)
    out = md(run, "maths").stdout
    assert CONTEXT_TEXT in out  # exact bytes, double spaces and brackets included
    assert out.count("## Next") == 1 and "#9: Re-read example 3.6." in out
    assert "Re-read example 3.6 (#9)" not in out  # the check-in's own Next is left out
    assert "## Last time" not in out and "Summary:" not in out
    assert "# Saved context a1b2c3d · " in out and "laptop" in out
    assert "Board since then:" in out
    assert "- #9 Re-read: todo → done" in out and "- #12 New thing: added in todo" in out
    assert out.index("## Questions") < out.index("# Saved context")
    assert "Next now:" not in out


def test_md_context_without_board_changes_says_so_and_renumbered_line(
    respx_mock: respx.MockRouter, run: Run
) -> None:
    c = ctx(renumbered=[{"old": 88, "number": 36, "title": "T"}])
    mock_get(respx_mock, checkin_data(), items=[c])
    mock_complete(respx_mock)
    out = md(run, "maths").stdout
    assert "Board since then: nothing changed." in out
    assert "Numbers in this text are from before the renumbering: #88 is now #36." in out


def test_md_stale_next_gets_one_line(respx_mock: respx.MockRouter, run: Run) -> None:
    c = ctx(
        next_is_stale=True,
        next_now={"task_id": 21, "task_number": 10, "title": "Do exercise 4.1", "why": "w"},
    )
    mock_get(respx_mock, checkin_data(), items=[c])
    mock_complete(respx_mock)
    out = md(run, "maths").stdout
    assert "The Next above no longer counts. Next now: Do exercise 4.1 (#10). Why: w" in out
    assert out.index("# Saved context") < out.index("The Next above no longer counts")
    assert out.count("Next now:") == 1


def test_md_stale_next_replaced_by_a_step_without_a_task(
    respx_mock: respx.MockRouter, run: Run
) -> None:
    c = ctx(
        next_is_stale=True,
        next_now={"task_id": None, "task_number": None, "title": "Call the office", "why": ""},
    )
    mock_get(respx_mock, checkin_data(), items=[c])
    mock_complete(respx_mock)
    out = md(run, "maths").stdout
    assert "Next now: Call the office.\n" in out and "#None" not in out


def test_md_context_saved_without_a_next_gets_one_from_the_board(
    respx_mock: respx.MockRouter, run: Run
) -> None:
    c = ctx(
        next_step_json=None,
        next_now={"task_id": 21, "task_number": 1, "title": "Like #12", "why": "First in todo."},
    )
    mock_get(respx_mock, checkin_data(), items=[c])
    mock_complete(respx_mock)
    out = md(run, "maths").stdout
    assert "No next step was saved. Next now: Like #12 (#1). Why: First in todo." in out


def test_md_several_contexts_oldest_first_and_more(respx_mock: respx.MockRouter, run: Run) -> None:
    old = ctx("1111111", text="## Context\nold\n\n## Next\n#9: old next\n", id=1)
    new = ctx(
        "2222222", text="## Context\nnew\n\n## Next\n#9: new next\n", id=2,
        next_is_stale=True, next_now={"task_id": 21, "task_number": 10, "title": "T", "why": ""},
    )  # fmt: skip
    mock_get(
        respx_mock,
        checkin_data(),
        items=[old, new],
        more=[{"short_id": "0000abc", "created_at": NOW, "agent_name": "laptop",
               "summary_md": "Much older work. More."}],
        processing=1,
    )  # fmt: skip
    mock_complete(respx_mock)
    out = md(run, "maths").stdout
    assert out.index("1111111") < out.index("2222222")
    assert "2 saved contexts follow, oldest first. The last one is the newest" in out
    assert out.count("Next now:") == 1 and out.index("2222222") < out.index("Next now:")
    assert "`0000abc`" in out and "Much older work." in out and "/checkin <hash>" in out
    assert "still processing" in out


def test_md_nothing_new_does_not_mention_contexts(respx_mock: respx.MockRouter, run: Run) -> None:
    mock_get(respx_mock, checkin_data())
    mock_complete(respx_mock)
    out = md(run, "maths").stdout
    assert "Saved context" not in out and "saved context" not in out
    assert "## Next" in out  # the check-in's own Next is the one


def test_md_have_comes_from_the_session_and_is_updated(
    respx_mock: respx.MockRouter, run: Run, monkeypatch: pytest.MonkeyPatch
) -> None:
    from sqr import claude_session

    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", SID)
    claude_session.add_have(SID, ["9999999"])
    route = mock_get(respx_mock, checkin_data(), items=[ctx("a1b2c3d")])
    contexts = respx_mock.routes[0]
    mock_complete(respx_mock)
    assert md(run, "maths").exit_code == 0
    assert dict(contexts.calls.last.request.url.params) == {"have": "9999999"}
    assert claude_session.have(SID) == ["9999999", "a1b2c3d"]
    assert route.call_count == 1


def test_md_explicit_session_beats_env(
    respx_mock: respx.MockRouter, run: Run, monkeypatch: pytest.MonkeyPatch
) -> None:
    from sqr import claude_session

    other = "ffffffff-aaaa-4bbb-8ccc-123456789abc"
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", SID)
    claude_session.add_have(SID, ["1111111"])
    claude_session.add_have(other, ["2222222"])
    mock_get(respx_mock, checkin_data(), items=[ctx("a1b2c3d")])
    contexts = respx_mock.routes[0]
    mock_complete(respx_mock)
    assert md(run, "maths", "--session", other).exit_code == 0
    assert dict(contexts.calls.last.request.url.params) == {"have": "2222222"}
    assert claude_session.have(other) == ["2222222", "a1b2c3d"]
    assert claude_session.have(SID) == ["1111111"]
    # an empty --session (a placeholder that was not substituted) falls back to the env
    assert md(run, "maths", "--session=").exit_code == 0
    assert dict(contexts.calls.last.request.url.params) == {"have": "1111111"}


def test_md_empty_have_sends_no_have(respx_mock: respx.MockRouter, run: Run) -> None:
    mock_get(respx_mock, checkin_data(), items=[ctx()])
    contexts = respx_mock.routes[0]
    mock_complete(respx_mock)
    assert md(run, "maths").exit_code == 0
    assert dict(contexts.calls.last.request.url.params) == {}


def test_md_hash_loads_exactly_that_one_even_if_already_had(
    respx_mock: respx.MockRouter, run: Run, monkeypatch: pytest.MonkeyPatch, linked: Any
) -> None:
    from sqr import claude_session

    linked("maths")
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", SID)
    claude_session.add_have(SID, ["a1b2c3d"])
    mock_get(respx_mock, checkin_data())
    contexts = respx_mock.routes[0]
    ref = mock_ref(respx_mock, "a1b2c3d", 200, ctx("a1b2c3d", newer=2))
    mock_complete(respx_mock)
    r = md(run, "a1b2c3d")
    assert r.exit_code == 0, r.stderr
    assert CONTEXT_TEXT in r.stdout and ref.call_count == 1 and contexts.call_count == 0
    assert "2 newer saved contexts exist" in r.stdout
    assert r.stdout.count("## Next") == 1


@pytest.mark.parametrize(
    ("status", "body", "fragment"),
    [
        (404, {"detail": "no"}, "No saved context deadbee in maths"),
        (409, {"detail": "Ambiguous: dead1111, dead2222"}, "Ambiguous: dead1111"),
        (422, {"detail": "not a context id"}, "not a context id"),
        (426, {"detail": "This sqr is out of date. Run `sqr update`."}, "out of date"),
    ],
)
def test_md_errors_are_readable_on_stdout_with_exit_zero(
    respx_mock: respx.MockRouter,
    run: Run,
    linked: Any,
    status: int,
    body: Any,
    fragment: str,
) -> None:
    mock_ref(respx_mock, "deadbee", status, body)
    r = md(run, "-p", "maths", "deadbee")
    assert r.exit_code == 0, r.stderr
    assert "sqr check-in problem:" in r.stdout and fragment in r.stdout


def test_md_server_unreachable_and_not_linked(respx_mock: respx.MockRouter, run: Run) -> None:
    respx_mock.get(f"{API_URL}/projects/maths/contexts").mock(side_effect=httpx.ConnectError("x"))
    r = md(run, "maths")
    assert r.exit_code == 0 and "Can't reach the server" in r.stdout
    r = md(run)
    assert r.exit_code == 0 and "No project linked" in r.stdout


def test_unknown_hash_that_is_no_project_either(
    respx_mock: respx.MockRouter, run: Run, linked: Any
) -> None:
    linked("maths")
    mock_ref(respx_mock, "deadbee", 404, {"detail": "no"})
    respx_mock.get(f"{API_URL}/projects/deadbee/checkin").mock(
        return_value=httpx.Response(404, json={"detail": "Project not found"})
    )
    r = md(run, "deadbee")
    assert r.exit_code == 0
    assert "No saved context deadbee in maths, and no project named deadbee" in r.stdout


def test_hex_argument_without_a_link_is_a_slug(respx_mock: respx.MockRouter, run: Run) -> None:
    get = respx_mock.get(f"{API_URL}/projects/dead/checkin").mock(
        return_value=httpx.Response(200, json=checkin_data())
    )
    respx_mock.get(f"{API_URL}/projects/dead/contexts").mock(
        return_value=httpx.Response(200, json={"items": [], "more": [], "processing": 0})
    )
    respx_mock.post(f"{API_URL}/projects/dead/checkin/seen").mock(
        return_value=httpx.Response(200, json={})
    )
    assert md(run, "dead").exit_code == 0 and get.call_count == 1


def test_hex_argument_in_a_linked_folder_falls_back_to_slug(
    respx_mock: respx.MockRouter, run: Run, linked: Any
) -> None:
    linked("maths")
    ref = mock_ref(respx_mock, "dead", 404, {"detail": "none"})
    get = respx_mock.get(f"{API_URL}/projects/dead/checkin").mock(
        return_value=httpx.Response(200, json=checkin_data())
    )
    respx_mock.get(f"{API_URL}/projects/dead/contexts").mock(
        return_value=httpx.Response(200, json={"items": [], "more": [], "processing": 0})
    )
    respx_mock.post(f"{API_URL}/projects/dead/checkin/seen").mock(
        return_value=httpx.Response(200, json={})
    )
    r = md(run, "dead")
    assert r.exit_code == 0 and ref.call_count == 1 and get.call_count == 2  # probe + real
    assert "## Heading to" in r.stdout


def test_dash_p_with_hash(respx_mock: respx.MockRouter, run: Run) -> None:
    mock_get(respx_mock, checkin_data())
    ref = mock_ref(respx_mock, "a1b2c3d", 200, ctx())
    mock_complete(respx_mock)
    assert md(run, "-p", "maths", "a1b2c3d").exit_code == 0 and ref.call_count == 1


# --- human output of a hash, --open --------------------------------------------------------------


def test_checkin_hash_prints_for_a_human_without_prompts_or_seen(
    respx_mock: respx.MockRouter, run: Run, linked: Any
) -> None:
    linked("maths")
    mock_ref(respx_mock, "a1b2c3d", 200, ctx(board_changes=[], newer=1))
    seen = mock_complete(respx_mock)
    r = run("checkin", "a1b2c3d")
    assert r.exit_code == 0, r.stderr
    assert CONTEXT_TEXT in r.stdout and "Board since then: nothing changed." in r.stdout
    assert "1 newer saved context exist" in r.stdout
    assert seen.call_count == 0 and "QUESTIONS" not in r.stdout


@pytest.fixture
def launched(monkeypatch: pytest.MonkeyPatch) -> list[tuple[Path, str | None]]:
    calls: list[tuple[Path, str | None]] = []
    monkeypatch.setattr(checkin_cmd, "launch_claude", lambda f, p=None: calls.append((f, p)))
    return calls


def install_checkin_command() -> None:
    from sqr import paths

    target = paths.claude_dir() / "commands" / "checkin.md"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("x", encoding="utf-8")


def test_open_default_is_the_newest_in_the_project_folder(
    respx_mock: respx.MockRouter, run: Run, linked: Any, home: Path, launched: Any
) -> None:
    linked("maths")
    install_checkin_command()
    mock_ref(respx_mock, "latest", 200, ctx("a1b2c3d"))
    r = run("checkin", "--open")
    assert r.exit_code == 0, r.stderr
    assert launched == [(home.resolve(), "/checkin a1b2c3d")] or launched == [
        (home, "/checkin a1b2c3d")
    ]


def test_open_hash_uses_start_cwd_when_it_is_linked_to_the_project(
    respx_mock: respx.MockRouter, run: Run, tmp_path: Path, launched: Any
) -> None:
    install_checkin_command()
    proj = tmp_path / "proj"
    proj.mkdir()
    (proj / ".sqr").write_text('project = "maths"\n', encoding="utf-8")
    mock_ref(respx_mock, "a1b2c3d", 200, ctx("a1b2c3d", start_cwd=str(proj)))
    r = run("checkin", "-p", "maths", "a1b2c3d", "--open")
    assert r.exit_code == 0, r.stderr
    assert launched == [(proj, "/checkin a1b2c3d")]


def test_open_start_cwd_linked_to_another_project_is_refused(
    respx_mock: respx.MockRouter, run: Run, tmp_path: Path, launched: Any
) -> None:
    install_checkin_command()
    other = tmp_path / "other"
    other.mkdir()
    (other / ".sqr").write_text('project = "history"\n', encoding="utf-8")
    mock_ref(respx_mock, "a1b2c3d", 200, ctx("a1b2c3d", start_cwd=str(other)))
    r = run("checkin", "-p", "maths", "a1b2c3d", "--open")
    assert r.exit_code == 1 and "Can't tell which folder" in r.stderr and not launched
    mock_ref(respx_mock, "a1b2c3e", 200, ctx("a1b2c3e", start_cwd=str(tmp_path / "gone")))
    assert run("checkin", "-p", "maths", "a1b2c3e", "--open").exit_code == 1


def test_open_needs_installed_commands_and_a_known_hash(
    respx_mock: respx.MockRouter, run: Run, linked: Any, launched: Any
) -> None:
    linked("maths")
    mock_ref(respx_mock, "a1b2c3d", 200, ctx())
    r = run("checkin", "a1b2c3d", "--open")
    assert r.exit_code == 1 and "sqr install" in r.stderr and not launched
    mock_ref(respx_mock, "deadbee", 404, {"detail": "x"})
    r = run("checkin", "-p", "maths", "deadbee", "--open")
    assert r.exit_code == 1 and "No saved context deadbee" in r.stderr and not launched


def test_list_newest_first_with_status_and_cut(
    respx_mock: respx.MockRouter, run: Run, linked: Any
) -> None:
    linked("maths")
    items = [
        {"id": i, "short_id": f"{i:07x}", "status": "processing" if i == 30 else "ready",
         "created_at": NOW, "agent_name": "laptop", "summary_md": f"Story {i}. More text.",
         "context_md": None}
        for i in range(30, 0, -1)
    ]  # fmt: skip
    respx_mock.get(f"{API_URL}/projects/maths/sessions").respond(200, json=items)
    r = run("checkin", "--list")
    assert r.exit_code == 0, r.stderr
    lines = r.stdout.strip().splitlines()
    assert len(lines) == 21
    assert lines[0].startswith("000001e") and "[processing]" in lines[0] and "Story 30." in lines[0]
    assert "More text" not in r.stdout
    assert lines[-1] == "... 10 older not shown: see Sessions in the Console."


# --- options and setup proposals (R3 rest) ----------------------------------------------------

_OPTION_Q = {
    "id": 14,
    "number": 7,
    "title": "Pick DB",
    "question_md": "Which DB?",
    "question_options": ["Postgres", "SQLite"],
    "question_recommended": 1,
}
_SETUP = {
    "id": 9, "project_id": 1, "session_id": None, "kind": "setup", "why": "first look",
    "payload_json": {
        "top_goal_md": "Pass the final",
        "subgoal": {"title": "Past papers"},
        "tasks": [{"title": "Solve 2019"}, {"title": "Solve 2020"}],
    },
    "status": "pending", "decided_at": None, "created_at": NOW,
}  # fmt: skip


def test_md_shows_options_and_setup(respx_mock: respx.MockRouter, run: Run) -> None:
    mock_get(respx_mock, checkin_data(questions=[_OPTION_Q], proposals=[_SETUP]))
    mock_complete(respx_mock)
    out = run("checkin", "maths", "--md").stdout
    assert "1) Postgres (recommended)" in out and "sqr --as-me answer 7 --option 1" in out
    assert "2) SQLite" in out and "sqr --as-me answer 7 --option 2" in out
    assert "Top goal: Pass the final" in out and "Goal: Past papers" in out
    assert "- Solve 2019" in out and "sqr --as-me review accept 9" in out


def test_interactive_pick_option(respx_mock: respx.MockRouter, run: Run) -> None:
    mock_get(respx_mock, checkin_data(questions=[_OPTION_Q], proposals=[]))
    mock_complete(respx_mock)
    route = respx_mock.post(f"{API_URL}/tasks/14/answer").mock(
        return_value=httpx.Response(200, json={"id": 14})
    )
    r = run("checkin", "maths", input="2\nq\n")
    assert "1) Postgres (recommended)" in r.stdout
    assert json.loads(route.calls.last.request.content) == {"option": 2}


def test_launch_claude_on_windows_runs_and_exits_with_its_code(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    import subprocess

    ran: list[list[str]] = []

    def fake_run(cmd: list[str], **_kw: Any) -> Any:
        ran.append(cmd)
        return type("R", (), {"returncode": 7})()

    monkeypatch.setattr(checkin_cmd.os, "name", "nt")
    monkeypatch.setattr(checkin_cmd.shutil, "which", lambda _n: "C:/bin/claude.cmd")
    monkeypatch.setattr(subprocess, "run", fake_run)
    monkeypatch.setattr(checkin_cmd.os, "chdir", lambda _p: None)
    monkeypatch.setattr(checkin_cmd.os, "execvp", lambda *_a: pytest.fail("no exec on Windows"))
    with pytest.raises(typer.Exit) as e:
        # the autouse fixture only patches has_terminal; launch_claude itself is real here
        checkin_cmd.launch_claude(tmp_path, "/checkin abc")
    assert e.value.exit_code == 7
    assert ran == [["C:/bin/claude.cmd", "/checkin abc"]]


def _reminders(respx_mock: respx.MockRouter, status: int = 200, body: Any = None) -> respx.Route:
    items = (
        body
        if body is not None
        else [
            {
                "id": 1, "number": 3, "text": "Renew the domain", "due_at": "2026-12-20T08:30:00Z",
                "done_at": None, "due": True,
            },
            {
                "id": 2, "number": 4, "text": "Not yet", "due_at": "2099-01-01T08:30:00Z",
                "done_at": None, "due": False,
            },
        ]
    )  # fmt: skip
    return respx_mock.get(f"{API_URL}/projects/maths/reminders").mock(
        return_value=httpx.Response(status, json=items)
    )


def _local(iso: str) -> str:
    return datetime.fromisoformat(iso).astimezone().strftime("%Y-%m-%d %H:%M")


def test_md_lists_due_reminders_near_the_top(respx_mock: respx.MockRouter, run: Run) -> None:
    mock_get(respx_mock, checkin_data())
    mock_complete(respx_mock)
    rem = _reminders(respx_mock)
    out = md(run, "maths").stdout
    assert rem.calls.last.request.url.params["include_done"] == "false"
    assert f"r3 {_local('2026-12-20T08:30:00+00:00')}: Renew the domain" in out
    assert "r4" not in out and "Not yet" not in out
    assert "sqr remind done <n>" in out
    assert out.index("## Reminders due") < out.index("## Last time")


def test_screen_lists_due_reminders(
    respx_mock: respx.MockRouter, run: Run, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(checkin_cmd, "has_terminal", lambda: False)
    mock_get(respx_mock, checkin_data())
    mock_complete(respx_mock)
    _reminders(respx_mock)
    out = run("checkin", "maths").stdout
    assert "REMINDERS DUE" in out and "Renew the domain" in out and "sqr remind done" in out
    assert out.index("REMINDERS DUE") < out.index("LAST TIME")


def test_no_due_reminders_adds_nothing(respx_mock: respx.MockRouter, run: Run) -> None:
    mock_get(respx_mock, checkin_data())
    mock_complete(respx_mock)
    _reminders(respx_mock, body=[])
    assert "Reminders due" not in md(run, "maths").stdout


@pytest.mark.parametrize("status", [500, 404])
def test_reminder_failure_does_not_fail_the_checkin(
    respx_mock: respx.MockRouter, run: Run, status: int
) -> None:
    mock_get(respx_mock, checkin_data())
    mock_complete(respx_mock)
    _reminders(respx_mock, status=status, body={"detail": "boom"})
    r = md(run, "maths")
    assert r.exit_code == 0
    assert "## Last time" in r.stdout and "Reminders due" not in r.stdout
    assert "boom" not in r.stdout + r.stderr
