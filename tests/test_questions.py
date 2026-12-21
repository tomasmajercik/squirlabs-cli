"""ask / answer."""

import json
from collections.abc import Callable

import httpx
import pytest
import respx
from typer.testing import Result

from tests.conftest import AGENT_TOKEN, API_URL, OWNER_TOKEN

pytestmark = pytest.mark.usefixtures("logged_in")

Run = Callable[..., Result]


def _tasks(respx_mock: respx.MockRouter) -> None:
    respx_mock.get(f"{API_URL}/projects/maths/tasks").mock(
        return_value=httpx.Response(200, json=[{"id": 120, "number": 12, "title": "T"}])
    )


def test_ask(respx_mock: respx.MockRouter, run: Run, linked: Callable[[str], None]) -> None:
    linked("maths")
    _tasks(respx_mock)
    route = respx_mock.post(f"{API_URL}/tasks/120/ask").mock(
        return_value=httpx.Response(200, json={"id": 12})
    )
    r = run("ask", "#12", "Which proof style?")
    assert r.exit_code == 0, r.stderr
    assert "#12" in r.stdout and "decision" in r.stdout
    assert "120" not in r.stdout
    assert json.loads(route.calls.last.request.content) == {"question": "Which proof style?"}
    assert route.calls.last.request.headers["Authorization"] == f"Bearer {AGENT_TOKEN}"


def test_ask_empty(run: Run) -> None:
    r = run("ask", "12", "  ")
    assert r.exit_code == 1
    assert "empty" in r.stderr


def test_ask_not_found(
    respx_mock: respx.MockRouter, run: Run, linked: Callable[[str], None]
) -> None:
    linked("maths")
    _tasks(respx_mock)
    r = run("ask", "99", "q?")
    assert r.exit_code == 1
    assert "No task #99 in maths." in r.stderr


def test_answer_as_me(
    respx_mock: respx.MockRouter, run: Run, linked: Callable[[str], None]
) -> None:
    linked("maths")
    _tasks(respx_mock)
    route = respx_mock.post(f"{API_URL}/tasks/120/answer").mock(
        return_value=httpx.Response(200, json={"id": 12})
    )
    r = run("--as-me", "answer", "12", "Use induction")
    assert r.exit_code == 0, r.stderr
    assert "back in todo" in r.stdout
    assert json.loads(route.calls.last.request.content) == {"answer": "Use induction"}
    assert route.calls.last.request.headers["Authorization"] == f"Bearer {OWNER_TOKEN}"


def test_answer_as_agent_is_forbidden(
    respx_mock: respx.MockRouter, run: Run, linked: Callable[[str], None]
) -> None:
    linked("maths")
    _tasks(respx_mock)
    route = respx_mock.post(f"{API_URL}/tasks/120/answer").mock(
        return_value=httpx.Response(403, json={"detail": "Only the user can answer."})
    )
    r = run("answer", "12", "x")
    assert r.exit_code == 1
    assert "Only the user can answer." in r.stderr
    assert "--as-me" in r.stderr
    assert route.calls.last.request.headers["Authorization"] == f"Bearer {AGENT_TOKEN}"


def test_answer_without_question(
    respx_mock: respx.MockRouter, run: Run, linked: Callable[[str], None]
) -> None:
    linked("maths")
    _tasks(respx_mock)
    respx_mock.post(f"{API_URL}/tasks/120/answer").mock(
        return_value=httpx.Response(409, json={"detail": "No open question."})
    )
    r = run("--as-me", "answer", "12", "x")
    assert r.exit_code == 1
    assert "No open question." in r.stderr


# --- options (#151) -------------------------------------------------------------------------


def test_ask_with_options(
    respx_mock: respx.MockRouter, run: Run, linked: Callable[[str], None]
) -> None:
    linked("maths")
    _tasks(respx_mock)
    route = respx_mock.post(f"{API_URL}/tasks/120/ask").mock(
        return_value=httpx.Response(200, json={"id": 12})
    )
    r = run(
        "ask", "12", "Which DB?", "--option", "Postgres", "--option", "SQLite", "--recommend", "2"
    )
    assert r.exit_code == 0, r.stderr
    assert json.loads(route.calls.last.request.content) == {
        "question": "Which DB?",
        "options": ["Postgres", "SQLite"],
        "recommended": 2,
    }


def test_ask_options_without_recommend(
    respx_mock: respx.MockRouter, run: Run, linked: Callable[[str], None]
) -> None:
    linked("maths")
    _tasks(respx_mock)
    route = respx_mock.post(f"{API_URL}/tasks/120/ask").mock(
        return_value=httpx.Response(200, json={"id": 12})
    )
    r = run("ask", "12", "q?", "-o", " A ", "-o", "B", "-o", "C")
    assert r.exit_code == 0, r.stderr
    assert json.loads(route.calls.last.request.content) == {
        "question": "q?",
        "options": ["A", "B", "C"],
    }


@pytest.mark.parametrize(
    ("args", "message"),
    [
        (["--option", "A"], "2 or 3 options"),
        (["-o", "A", "-o", "B", "-o", "C", "-o", "D"], "2 or 3 options"),
        (["-o", "A", "-o", "a"], "differ"),
        (["-o", "A", "-o", " "], "1 to 200"),
        (["-o", "A", "-o", "x" * 201], "1 to 200"),
        (["-o", "A", "-o", "B", "--recommend", "3"], "between 1 and 2"),
        (["-o", "A", "-o", "B", "--recommend", "0"], "between 1 and 2"),
        (["--recommend", "1"], "needs --option"),
    ],
)
def test_ask_bad_options(run: Run, args: list[str], message: str) -> None:
    r = run("ask", "12", "q?", *args)
    assert r.exit_code == 1
    assert message in r.stderr


def test_answer_option(
    respx_mock: respx.MockRouter, run: Run, linked: Callable[[str], None]
) -> None:
    linked("maths")
    _tasks(respx_mock)
    route = respx_mock.post(f"{API_URL}/tasks/120/answer").mock(
        return_value=httpx.Response(200, json={"id": 12})
    )
    r = run("--as-me", "answer", "12", "--option", "2")
    assert r.exit_code == 0, r.stderr
    assert json.loads(route.calls.last.request.content) == {"option": 2}
    r = run("--as-me", "answer", "12", "but quickly", "--option", "1")
    assert r.exit_code == 0, r.stderr
    assert json.loads(route.calls.last.request.content) == {"answer": "but quickly", "option": 1}


def test_answer_needs_something(run: Run) -> None:
    r = run("--as-me", "answer", "12")
    assert r.exit_code == 1
    assert "--option" in r.stderr
    assert run("--as-me", "answer", "12", "--option", "0").exit_code == 1


def test_task_show_and_board_options(
    respx_mock: respx.MockRouter, run: Run, linked: Callable[[str], None]
) -> None:
    linked("maths")
    task = {
        "id": 120,
        "number": 12,
        "title": "Pick DB",
        "column": "decision",
        "question_md": "Which DB?",
        "question_options": ["Postgres", "SQLite"],
        "question_recommended": 2,
        "events": [],
    }
    respx_mock.get(f"{API_URL}/projects/maths/tasks").mock(
        return_value=httpx.Response(200, json=[task])
    )
    respx_mock.get(f"{API_URL}/projects/maths/subgoals").mock(
        return_value=httpx.Response(200, json=[])
    )
    respx_mock.get(f"{API_URL}/tasks/120").mock(return_value=httpx.Response(200, json=task))
    r = run("task", "show", "12")
    assert r.exit_code == 0, r.stderr
    assert "1) Postgres" in r.stdout and "2) SQLite (recommended)" in r.stdout
    assert "sqr --as-me answer 12 --option 2" in r.stdout
    r = run("board")
    assert "1) Postgres  2) SQLite (recommended)" in r.stdout
