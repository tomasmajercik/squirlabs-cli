"""`sqr feedback`."""

import json
from collections.abc import Callable

import httpx
import pytest
import respx
from typer.testing import Result

from sqr import __version__
from tests.conftest import API_URL

pytestmark = pytest.mark.usefixtures("logged_in")

Run = Callable[..., Result]


def _route(respx_mock: respx.MockRouter, status: int = 201, body: dict | None = None):
    return respx_mock.post(f"{API_URL}/feedback").mock(
        return_value=httpx.Response(status, json=body or {"id": 1, "created_at": "2026-12-19"})
    )


def test_send_defaults(respx_mock: respx.MockRouter, run: Run) -> None:
    route = _route(respx_mock)
    r = run("feedback", "The board flickers")
    assert r.exit_code == 0, r.stderr
    assert "Thanks. Feedback sent." in r.stdout and "owner" in r.stdout
    req = route.calls.last.request
    assert json.loads(req.content) == {
        "kind": "other",
        "text": "The board flickers",
        "may_contact": False,
        "page": "cli",
        "source": "cli",
        "client_version": __version__,
    }
    assert req.headers["authorization"].startswith("Bearer ")


def test_options(respx_mock: respx.MockRouter, run: Run) -> None:
    route = _route(respx_mock)
    r = run("feedback", "x", "--type", "bug", "--contact")
    assert r.exit_code == 0, r.stderr
    body = json.loads(route.calls.last.request.content)
    assert body["kind"] == "bug" and body["may_contact"] is True


def test_stdin(respx_mock: respx.MockRouter, run: Run) -> None:
    route = _route(respx_mock)
    assert run("feedback", "-", input="  from stdin\n").exit_code == 0
    assert json.loads(route.calls.last.request.content)["text"] == "from stdin"
    assert run("feedback", input="piped, no argument").exit_code == 0
    assert json.loads(route.calls.last.request.content)["text"] == "piped, no argument"


def test_bad_type_and_empty(respx_mock: respx.MockRouter, run: Run) -> None:
    route = _route(respx_mock)
    r = run("feedback", "x", "--type", "praise")
    assert r.exit_code == 1 and "bug, idea or other" in r.stderr
    r = run("feedback", "-", input="   \n")
    assert r.exit_code == 1 and "empty" in r.stderr
    r = run("feedback", "x" * 5001)
    assert r.exit_code == 1 and "too long" in r.stderr
    assert not route.called


def test_401(respx_mock: respx.MockRouter, run: Run) -> None:
    _route(respx_mock, 401, {"detail": "Unknown token."})
    r = run("feedback", "x")
    assert r.exit_code == 1 and "didn't accept your token" in r.stderr


def test_429(respx_mock: respx.MockRouter, run: Run) -> None:
    _route(respx_mock, 429, {"detail": "slow down"})
    r = run("feedback", "x")
    assert r.exit_code == 1
    assert "Too much feedback" in r.stderr and "Thanks" not in r.stdout


def test_network_error(respx_mock: respx.MockRouter, run: Run) -> None:
    respx_mock.post(f"{API_URL}/feedback").mock(side_effect=httpx.ConnectError("down"))
    r = run("feedback", "x")
    assert r.exit_code == 1 and "reach the server" in r.stderr
