"""sqr context."""

import time
from collections.abc import Callable

import httpx
import pytest
import respx
from typer.testing import Result

from sqr import paths
from tests.conftest import AGENT_TOKEN, API_URL, OWNER_TOKEN

pytestmark = pytest.mark.usefixtures("logged_in")

Run = Callable[..., Result]
BRIEF = "# maths\n\n[not markup] **raw**\n"


def test_context_linked(
    respx_mock: respx.MockRouter, run: Run, linked: Callable[[str], None]
) -> None:
    linked("maths")
    route = respx_mock.get(f"{API_URL}/projects/maths/context").mock(
        return_value=httpx.Response(200, text=BRIEF, headers={"content-type": "text/markdown"})
    )
    r = run("context")
    assert r.exit_code == 0, r.stderr
    assert r.stdout == BRIEF
    assert route.calls.last.request.headers["Authorization"] == f"Bearer {AGENT_TOKEN}"
    assert (paths.cache_dir() / "maths.md").read_text(encoding="utf-8") == BRIEF
    # the local date decides "overdue"; the API level is sent so the server accepts us
    assert route.calls.last.request.url.params["today"] == time.strftime("%Y-%m-%d")
    assert route.calls.last.request.headers["X-Sqr-Api"] == "2"


def test_context_slug_and_as_me(respx_mock: respx.MockRouter, run: Run) -> None:
    route = respx_mock.get(f"{API_URL}/projects/thesis/context").mock(
        return_value=httpx.Response(200, text=BRIEF)
    )
    assert run("--as-me", "context", "-p", "thesis").exit_code == 0
    assert route.calls.last.request.headers["Authorization"] == f"Bearer {OWNER_TOKEN}"
    assert run("context", "thesis").exit_code == 0


def test_context_unlinked(run: Run) -> None:
    r = run("context")
    assert r.exit_code == 1 and "No project linked" in r.stderr
