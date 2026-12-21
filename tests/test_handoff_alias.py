"""`sqr handoff ...`: the hidden alias of check-out and check-in."""

import json
from collections.abc import Callable
from typing import Any

import pytest
import respx

from tests.conftest import API_URL

pytestmark = pytest.mark.usefixtures("logged_in")

GOOD = "## Context\nStory.\n\n## Next\n#3: Go.\n"
CTX = {
    "id": 4, "short_id": "a1b2c3d", "agent_name": "laptop", "created_at": "2026-12-10T10:00:00Z",
    "text": GOOD, "newer": 0, "board_changes": [], "renumbered": [],
}  # fmt: skip


def test_push_is_checkout_stdin_with_a_pointer(
    run: Callable[..., Any], linked: Callable[[str], None], respx_mock: respx.MockRouter
) -> None:
    linked("maths")
    respx_mock.get(f"{API_URL}/meta").respond(200, json={"api": 2})
    route = respx_mock.post(f"{API_URL}/projects/maths/sessions").respond(
        201, json={"id": 1, "short_id": "a1b2c3d"}
    )
    res = run("handoff", "push", "--stdin", input="an old style text without headings\n")
    assert res.exit_code == 0, res.stderr
    body = json.loads(route.calls[0].request.content)
    assert (
        body["kind"] == "checkout" and body["context_md"] == "an old style text without headings\n"
    )
    assert "a1b2c3d" in res.stdout
    assert "sqr checkout --stdin" in res.stderr  # one pointer line
    assert len(res.stderr.strip().splitlines()) == 1
    res2 = run("handoff", "--stdin", input=GOOD)  # the oldest spelling
    assert res2.exit_code == 0


def test_push_needs_stdin(run: Callable[..., Any], linked: Callable[[str], None]) -> None:
    linked("maths")
    assert run("handoff", "push").exit_code == 1


@pytest.mark.parametrize("verb", ["pull", "show"])
def test_pull_and_show_print_the_context(
    run: Callable[..., Any],
    linked: Callable[[str], None],
    respx_mock: respx.MockRouter,
    verb: str,
) -> None:
    linked("maths")
    one = respx_mock.get(f"{API_URL}/projects/maths/contexts/a1b2c3d").respond(200, json=CTX)
    latest = respx_mock.get(f"{API_URL}/projects/maths/contexts/latest").respond(200, json=CTX)
    res = run("handoff", verb, "a1b2c3d")
    assert res.exit_code == 0, res.stderr
    assert GOOD in res.stdout and "sqr checkin" in res.stderr
    assert one.call_count == 1
    assert run("handoff", verb).exit_code == 0 and latest.call_count == 1
    assert run("handoff", "show", "--latest").exit_code == 0 and latest.call_count == 2


def test_pull_unknown_and_none_yet(
    run: Callable[..., Any], linked: Callable[[str], None], respx_mock: respx.MockRouter
) -> None:
    linked("maths")
    respx_mock.get(f"{API_URL}/projects/maths/contexts/deadbee").respond(404, json={"detail": "x"})
    respx_mock.get(f"{API_URL}/projects/maths/contexts/latest").respond(404, json={"detail": "x"})
    assert "No saved context deadbee" in run("handoff", "pull", "deadbee").stderr
    res = run("handoff", "pull")
    assert res.exit_code == 1 and "No saved context in maths yet" in res.stderr


def test_log_lists_hash_date_device_first_line(
    run: Callable[..., Any], linked: Callable[[str], None], respx_mock: respx.MockRouter
) -> None:
    linked("maths")
    items = [
        {"id": 3, "short_id": "bbbbbbb", "status": "ready", "created_at": "2026-12-11T10:00:00Z",
         "agent_name": "laptop",
         "context_md": "## Context\nSecond story line.\n\n## Next\n#1: x\n"},
        {"id": 2, "short_id": "aaaaaaa", "status": "ready", "created_at": "2026-12-10T10:00:00Z",
         "agent_name": None, "summary_md": "## Done\nOld checkpoint text", "context_md": None},
        {"id": 1, "short_id": "ccccccc", "status": "failed", "created_at": "2026-12-09T10:00:00Z"},
    ]  # fmt: skip
    respx_mock.get(f"{API_URL}/projects/maths/sessions").respond(200, json=items)
    res = run("handoff", "log")
    assert res.exit_code == 0, res.stderr
    lines = res.stdout.strip().splitlines()
    assert len(lines) == 3
    assert "ccccccc" in lines[2] and "[failed]" in lines[2]
    assert lines[0].startswith("bbbbbbb  2026-12-11") and "laptop" in lines[0]
    assert "Second story line." in lines[0]
    assert (
        lines[1].startswith("aaaaaaa") and "you" in lines[1] and "Old checkpoint text" in lines[1]
    )


def test_unknown_action(run: Callable[..., Any], linked: Callable[[str], None]) -> None:
    linked("maths")
    res = run("handoff", "frobnicate")
    assert res.exit_code == 1 and "Unknown action" in res.stderr


def test_alias_is_hidden(run: Callable[..., Any]) -> None:
    assert "handoff" not in run("--help").stdout
