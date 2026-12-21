"""undo."""

from collections.abc import Callable

import httpx
import pytest
import respx
from typer.testing import Result

from tests.conftest import API_URL

pytestmark = pytest.mark.usefixtures("logged_in")

Run = Callable[..., Result]


def test_undo(respx_mock: respx.MockRouter, run: Run) -> None:
    route = respx_mock.post(f"{API_URL}/events/31/undo").mock(
        return_value=httpx.Response(
            200, json={"undo_event": {"id": 40}, "task": {"id": 120, "number": 12}}
        )
    )
    r = run("undo", "31")
    assert r.exit_code == 0, r.stderr
    assert route.called
    assert "Undone." in r.stdout and "#12" in r.stdout and "120" not in r.stdout


def test_undo_removed_task(respx_mock: respx.MockRouter, run: Run) -> None:
    respx_mock.post(f"{API_URL}/events/30/undo").mock(
        return_value=httpx.Response(200, json={"undo_event": {"id": 41}, "task": None})
    )
    r = run("undo", "30")
    assert r.exit_code == 0, r.stderr
    assert "removed" in r.stdout


@pytest.mark.parametrize(
    ("code", "text"), [(409, "Conflict"), (403, "Not allowed"), (404, "Not found")]
)
def test_undo_errors(respx_mock: respx.MockRouter, run: Run, code: int, text: str) -> None:
    respx_mock.post(f"{API_URL}/events/31/undo").mock(
        return_value=httpx.Response(code, json={"detail": "nope"})
    )
    r = run("undo", "31")
    assert r.exit_code == 1
    assert text in r.stderr and "nope" in r.stderr


def test_undo_bad_id(run: Run) -> None:
    r = run("undo", "abc")
    assert r.exit_code != 0
