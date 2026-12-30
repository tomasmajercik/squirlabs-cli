"""sqr propose and sqr review."""

import json
from collections.abc import Callable
from pathlib import Path

import httpx
import pytest
import respx
from typer.testing import Result

from tests.conftest import AGENT_TOKEN, API_URL, OWNER_TOKEN

pytestmark = pytest.mark.usefixtures("logged_in")

Run = Callable[..., Result]
NOW = "2026-12-08T10:00:00Z"


def proposal(pid: int, kind: str, payload: dict[str, object], status: str = "pending") -> dict:
    return {
        "id": pid, "project_id": 1, "session_id": None, "kind": kind, "payload_json": payload,
        "why": "because", "status": status, "decided_at": None, "created_at": NOW,
    }  # fmt: skip


def mock_post(respx_mock: respx.MockRouter, pid: int = 4) -> respx.Route:
    return respx_mock.post(f"{API_URL}/projects/maths/proposals").mock(
        return_value=httpx.Response(201, json=proposal(pid, "add_subgoal", {}))
    )


def test_rewrite_goal_text(respx_mock: respx.MockRouter, run: Run) -> None:
    route = mock_post(respx_mock)
    r = run("propose", "rewrite-goal", "--text", "New goal", "--why", "scope", "-p", "maths")
    assert r.exit_code == 0, r.stderr
    assert "Proposal 4 stashed for the user's review." in r.stdout
    assert json.loads(route.calls.last.request.content) == {
        "kind": "rewrite_goal",
        "payload": {"top_goal_md": "New goal"},
        "why": "scope",
        "session_id": None,
    }
    assert route.calls.last.request.headers["Authorization"] == f"Bearer {AGENT_TOKEN}"


def test_rewrite_goal_stdin_and_file(
    respx_mock: respx.MockRouter, run: Run, linked: Callable[[str], None], home: Path
) -> None:
    linked("maths")
    route = mock_post(respx_mock)
    r = run("propose", "rewrite-goal", "--text", "-", "--why", "w", input="From stdin\n")
    assert r.exit_code == 0, r.stderr
    assert json.loads(route.calls.last.request.content)["payload"] == {"top_goal_md": "From stdin"}
    (home / "goal.md").write_text("From file\n", encoding="utf-8")
    r = run("propose", "rewrite-goal", "--file", "goal.md", "--why", "w", "--session", "9")
    assert r.exit_code == 0, r.stderr
    body = json.loads(route.calls.last.request.content)
    assert body["payload"] == {"top_goal_md": "From file"} and body["session_id"] == 9


def test_rewrite_goal_needs_text_or_file(run: Run, linked: Callable[[str], None]) -> None:
    linked("maths")
    r = run("propose", "rewrite-goal", "--why", "w")
    assert r.exit_code == 1 and "--text or --file" in r.stderr


def test_why_required(run: Run, linked: Callable[[str], None]) -> None:
    linked("maths")
    r = run("propose", "add-subgoal", "Thing")
    assert r.exit_code != 0


def test_add_subgoal(respx_mock: respx.MockRouter, run: Run, linked: Callable[[str], None]) -> None:
    linked("maths")
    route = mock_post(respx_mock)
    r = run("propose", "add-subgoal", "Past exams", "--done-when", "5 passed", "--why", "next")
    assert r.exit_code == 0, r.stderr
    assert json.loads(route.calls.last.request.content)["payload"] == {
        "title": "Past exams",
        "done_when_md": "5 passed",
    }


def mock_subs(respx_mock: respx.MockRouter) -> None:
    respx_mock.get(f"{API_URL}/projects/maths/subgoals").mock(
        return_value=httpx.Response(
            200,
            json=[
                {"id": 30, "number": 3, "title": "Past exams", "status": "planned"},
                {"id": 31, "number": 4, "title": "Notes", "status": "planned"},
            ],
        )
    )


@pytest.mark.parametrize(
    ("cmd", "kind"),
    [("activate-subgoal", "activate_subgoal"), ("complete-subgoal", "complete_subgoal")],
)
def test_activate_complete(
    respx_mock: respx.MockRouter, run: Run, linked: Callable[[str], None], cmd: str, kind: str
) -> None:
    linked("maths")
    mock_subs(respx_mock)
    route = mock_post(respx_mock)
    r = run("propose", cmd, "3", "--why", "w")
    assert r.exit_code == 0, r.stderr
    body = json.loads(route.calls.last.request.content)
    assert body["kind"] == kind and body["payload"] == {"subgoal_id": 30}
    r = run("propose", cmd, "past", "--why", "w")
    assert r.exit_code == 0, r.stderr
    assert json.loads(route.calls.last.request.content)["payload"] == {"subgoal_id": 30}


def test_set_deadline_and_due(
    respx_mock: respx.MockRouter, run: Run, linked: Callable[[str], None]
) -> None:
    linked("maths")
    mock_subs(respx_mock)
    route = mock_post(respx_mock)
    r = run("propose", "set-deadline", "#3", "2027-01-31", "--why", "w")
    assert r.exit_code == 0, r.stderr
    body = json.loads(route.calls.last.request.content)
    assert body["kind"] == "set_deadline"
    assert body["payload"] == {"subgoal_id": 30, "due_on": "2027-01-31"}
    assert run("propose", "set-deadline", "3", "none", "--why", "w").exit_code == 0
    assert json.loads(route.calls.last.request.content)["payload"]["due_on"] is None
    assert run("propose", "set-deadline", "3", "31.1.2027", "--why", "w").exit_code == 1
    r = run("propose", "add-subgoal", "T", "--due", "2027-02-01", "--why", "w")
    assert r.exit_code == 0, r.stderr
    assert json.loads(route.calls.last.request.content)["payload"]["due_on"] == "2027-02-01"


def test_review_lists_pending(
    respx_mock: respx.MockRouter, run: Run, linked: Callable[[str], None]
) -> None:
    linked("maths")
    respx_mock.get(f"{API_URL}/projects/maths/proposals").mock(
        return_value=httpx.Response(
            200,
            json=[
                proposal(4, "rewrite_goal", {"top_goal_md": "Pass with an A"}),
                proposal(3, "add_subgoal", {"title": "Past exams"}),
                proposal(2, "add_subgoal", {"title": "Old one"}, status="accepted"),
            ],
        )
    )
    respx_mock.get(f"{API_URL}/projects/maths").mock(
        return_value=httpx.Response(200, json={"top_goal_md": "Pass the final"})
    )
    r = run("review")
    assert r.exit_code == 0, r.stderr
    out = r.stdout
    assert "Past exams" in out and "Old one" not in out
    assert "Old goal" in out and "Pass the final" in out and "Pass with an A" in out
    assert "because" in out


def test_review_empty(
    respx_mock: respx.MockRouter, run: Run, linked: Callable[[str], None]
) -> None:
    linked("maths")
    respx_mock.get(f"{API_URL}/projects/maths/proposals").mock(
        return_value=httpx.Response(200, json=[])
    )
    r = run("review")
    assert r.exit_code == 0 and "No pending proposals" in r.stdout


def test_review_accept_as_me(respx_mock: respx.MockRouter, run: Run) -> None:
    route = respx_mock.post(f"{API_URL}/proposals/4/accept").mock(
        return_value=httpx.Response(200, json={})
    )
    r = run("--as-me", "review", "accept", "4")
    assert r.exit_code == 0, r.stderr
    assert route.calls.last.request.headers["Authorization"] == f"Bearer {OWNER_TOKEN}"


def test_review_reject_as_agent_gets_hint(respx_mock: respx.MockRouter, run: Run) -> None:
    respx_mock.post(f"{API_URL}/proposals/4/reject").mock(
        return_value=httpx.Response(403, json={"detail": "Only the owner."})
    )
    r = run("review", "reject", "4")
    assert r.exit_code == 1 and "--as-me" in r.stderr


# --- setup proposal (#104) ------------------------------------------------------------------


def test_propose_setup(respx_mock: respx.MockRouter, run: Run) -> None:
    route = respx_mock.post(f"{API_URL}/projects/maths/proposals").mock(
        return_value=httpx.Response(201, json=proposal(8, "setup", {}))
    )
    r = run(
        "propose", "setup", "--top-goal", "Pass the exam", "--first-goal", "Past papers",
        "--task", "Solve 2019", "--task", "Solve 2020", "-p", "maths",
    )  # fmt: skip
    assert r.exit_code == 0, r.stderr
    assert "Proposal 8" in r.stdout
    assert "sqr --as-me review accept 8" in r.stdout and "Console" in r.stdout
    body = json.loads(route.calls.last.request.content)
    assert body["kind"] == "setup" and body["why"]
    assert body["payload"] == {
        "top_goal_md": "Pass the exam",
        "subgoal": {"title": "Past papers"},
        "tasks": [{"title": "Solve 2019"}, {"title": "Solve 2020"}],
    }
    assert route.calls.last.request.headers["Authorization"] == f"Bearer {AGENT_TOKEN}"


def test_propose_setup_old_flags_still_work(respx_mock: respx.MockRouter, run: Run) -> None:
    route = mock_post(respx_mock)
    r = run("propose", "setup", "--goal", "G", "--subgoal", "S", "-p", "maths")
    assert r.exit_code == 0, r.stderr
    assert json.loads(route.calls.last.request.content)["payload"] == {
        "top_goal_md": "G",
        "subgoal": {"title": "S"},
    }
    helped = run("propose", "setup", "--help").stdout
    assert "--top-goal" in helped and "--first-goal" in helped
    assert "--subgoal" not in helped and "--goal " not in helped
    assert helped.count("in one go") <= 1


def test_propose_setup_only_tasks(respx_mock: respx.MockRouter, run: Run) -> None:
    route = mock_post(respx_mock)
    assert run("propose", "setup", "--task", "One", "-p", "maths").exit_code == 0
    assert json.loads(route.calls.last.request.content)["payload"] == {"tasks": [{"title": "One"}]}


def test_propose_setup_bad(run: Run) -> None:
    assert "Nothing to propose" in run("propose", "setup", "-p", "maths").stderr
    assert run("propose", "setup", "--top-goal", " ", "-p", "maths").exit_code == 1
    many = [x for i in range(16) for x in ("--task", f"t{i}")]
    r = run("propose", "setup", *many, "-p", "maths")
    assert r.exit_code == 1 and "at most 15" in r.stderr
    assert run("propose", "setup", "--task", "x" * 201, "-p", "maths").exit_code == 1


def test_review_shows_setup(respx_mock: respx.MockRouter, run: Run) -> None:
    respx_mock.get(f"{API_URL}/projects/maths/proposals").mock(
        return_value=httpx.Response(
            200,
            json=[
                proposal(
                    5,
                    "setup",
                    {
                        "top_goal_md": "Pass",
                        "subgoal": {"title": "Papers"},
                        "tasks": [{"title": "Solve 2019"}],
                    },
                )
            ],
        )
    )
    r = run("review", "-p", "maths")
    assert r.exit_code == 0, r.stderr
    for text in (
        "set up this project",
        "Top goal: Pass",
        "Goal: Papers",
        "Tasks (1):",
        "- Solve 2019",
    ):
        assert text in r.stdout
