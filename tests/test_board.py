"""board."""

from collections.abc import Callable
from typing import Any

import httpx
import pytest
import respx
from typer.testing import Result

from tests.conftest import API_URL

pytestmark = pytest.mark.usefixtures("logged_in")

Run = Callable[..., Result]


def _t(id: int, title: str, column: str, **kw: object) -> dict[str, object]:
    return {
        "id": id,
        "title": title,
        "column": column,
        "position": 0,
        "question_md": None,
        "blocker_md": None,
        **kw,
    }


def test_board(respx_mock: respx.MockRouter, run: Run, linked: Callable[[str], None]) -> None:
    linked("maths")
    respx_mock.get(f"{API_URL}/projects/maths/tasks").mock(
        return_value=httpx.Response(
            200,
            json=[
                _t(1, "Read notes", "todo"),
                _t(2, "Exercise sheet", "todo"),
                _t(3, "Proof", "decision", question_md="Which style?"),
                _t(5, "Old exam", "done"),
            ],
        )
    )
    respx_mock.get(f"{API_URL}/projects/maths/subgoals").mock(
        return_value=httpx.Response(
            200,
            json=[
                {
                    "id": 1,
                    "title": "Past exams",
                    "status": "active",
                    "tasks_done": 1,
                    "tasks_total": 4,
                }
            ],
        )
    )
    r = run("board")
    assert r.exit_code == 0, r.stderr
    out = r.stdout
    assert "maths · board" in out and "LOCAL" in out
    assert "Past exams" in out and "1/4" in out
    assert "TODO (2)" in out and "#1 Read notes" in out
    assert "? Which style?" in out
    assert out.index("TODO") < out.index("DECISION") < out.index("DONE")
    assert "empty: ideas, in_progress, issue, validation" in out


def test_board_issue_blocker_and_slug_arg(respx_mock: respx.MockRouter, run: Run) -> None:
    respx_mock.get(f"{API_URL}/projects/p1/tasks").mock(
        return_value=httpx.Response(200, json=[_t(7, "Fix", "issue", blocker_md="no access")])
    )
    respx_mock.get(f"{API_URL}/projects/p1/subgoals").mock(
        return_value=httpx.Response(200, json=[])
    )
    r = run("board", "p1")
    assert r.exit_code == 0, r.stderr
    assert "ISSUE (1)" in r.stdout and "! no access" in r.stdout
    assert "Heading to" not in r.stdout


def test_board_no_project(run: Run) -> None:
    r = run("board")
    assert r.exit_code == 1
    assert "No project linked" in r.stderr


def test_board_marks_verified_done(
    respx_mock: respx.MockRouter, run: Any, linked: Any, logged_in: None
) -> None:
    linked("maths")
    base = {"project_id": 1, "subgoal_id": None, "notes_md": "", "position": 0}
    respx_mock.get(f"{API_URL}/projects/maths/tasks").respond(
        200,
        json=[
            {**base, "id": 1, "title": "A", "column": "done", "verified_at": "2026-12-11"},
            {**base, "id": 2, "title": "B", "column": "done", "verified_at": None},
        ],
    )
    respx_mock.get(f"{API_URL}/projects/maths/subgoals").respond(200, json=[])
    out = run("board").stdout
    assert out.count("✓ verified") == 1
