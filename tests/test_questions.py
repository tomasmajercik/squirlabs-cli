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


def test_ask(respx_mock: respx.MockRouter, run: Run) -> None:
    route = respx_mock.post(f"{API_URL}/tasks/12/ask").mock(
        return_value=httpx.Response(200, json={"id": 12})
    )
    r = run("ask", "#12", "Which proof style?")
    assert r.exit_code == 0, r.stderr
    assert "#12" in r.stdout and "decision" in r.stdout
    assert json.loads(route.calls.last.request.content) == {"question": "Which proof style?"}
    assert route.calls.last.request.headers["Authorization"] == f"Bearer {AGENT_TOKEN}"


def test_ask_empty(run: Run) -> None:
    r = run("ask", "12", "  ")
    assert r.exit_code == 1
    assert "empty" in r.stderr


def test_ask_not_found(respx_mock: respx.MockRouter, run: Run) -> None:
    respx_mock.post(f"{API_URL}/tasks/99/ask").mock(
        return_value=httpx.Response(404, json={"detail": "Task not found."})
    )
    r = run("ask", "99", "q?")
    assert r.exit_code == 1
    assert "Task not found." in r.stderr


def test_answer_as_me(respx_mock: respx.MockRouter, run: Run) -> None:
    route = respx_mock.post(f"{API_URL}/tasks/12/answer").mock(
        return_value=httpx.Response(200, json={"id": 12})
    )
    r = run("--as-me", "answer", "12", "Use induction")
    assert r.exit_code == 0, r.stderr
    assert "back in todo" in r.stdout
    assert json.loads(route.calls.last.request.content) == {"answer": "Use induction"}
    assert route.calls.last.request.headers["Authorization"] == f"Bearer {OWNER_TOKEN}"


def test_answer_as_agent_is_forbidden(respx_mock: respx.MockRouter, run: Run) -> None:
    route = respx_mock.post(f"{API_URL}/tasks/12/answer").mock(
        return_value=httpx.Response(403, json={"detail": "Only the user can answer."})
    )
    r = run("answer", "12", "x")
    assert r.exit_code == 1
    assert "Only the user can answer." in r.stderr
    assert "--as-me" in r.stderr
    assert route.calls.last.request.headers["Authorization"] == f"Bearer {AGENT_TOKEN}"


def test_answer_without_question(respx_mock: respx.MockRouter, run: Run) -> None:
    respx_mock.post(f"{API_URL}/tasks/12/answer").mock(
        return_value=httpx.Response(409, json={"detail": "No open question."})
    )
    r = run("--as-me", "answer", "12", "x")
    assert r.exit_code == 1
    assert "No open question." in r.stderr
