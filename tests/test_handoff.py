"""`sqr handoff --stdin`."""

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import respx

from sqr import paths
from tests.conftest import API_URL


def test_handoff_posts_checkpoint(
    home: Path,
    logged_in: None,
    linked: Callable[[str], None],
    run: Callable[..., Any],
    respx_mock: respx.MockRouter,
) -> None:
    linked("maths")
    paths.write_json(
        paths.state_path(), {str(home.resolve()): {"session_id": "SID", "transcript_path": "x"}}
    )
    route = respx_mock.post(f"{API_URL}/projects/maths/sessions").respond(201, json={"id": 1})
    res = run("handoff", "--stdin", input="Done: A\nNext: B\n")
    assert res.exit_code == 0, res.output
    assert "Checkpoint stashed. Run /clear to start fresh" in res.stdout
    assert json.loads(route.calls[0].request.content) == {
        "kind": "handoff",
        "status": "ready",
        "summary_md": "Done: A\nNext: B",
        "claude_session_id": "SID",
        "cwd": str(home.resolve()),
    }


def test_handoff_empty_and_no_flag(
    logged_in: None,
    linked: Callable[[str], None],
    run: Callable[..., Any],
    respx_mock: respx.MockRouter,
) -> None:
    linked("maths")
    res = run("handoff", "--stdin", input="  \n")
    assert res.exit_code == 1 and "empty" in res.stderr
    res = run("handoff")
    assert res.exit_code == 1 and "--stdin" in res.stderr
    assert not respx_mock.calls


HANDOFF = {
    "id": 7,
    "kind": "handoff",
    "status": "ready",
    "note": "n",
    "summary_md": "Did A\nNext: B",
    "agent_name": "laptop",
    "created_at": "2026-12-10T10:00:00+00:00",
    "ended_at": None,
}


def test_handoff_show_latest(
    logged_in: None,
    linked: Callable[[str], None],
    run: Callable[..., Any],
    respx_mock: respx.MockRouter,
) -> None:
    linked("maths")
    lst = respx_mock.get(f"{API_URL}/projects/maths/sessions").respond(200, json=[HANDOFF])
    respx_mock.get(f"{API_URL}/projects/maths/context").respond(
        200, text="# maths\n\n## Rules\nx\n"
    )
    res = run("handoff", "show", "--latest")
    assert res.exit_code == 0, res.output
    assert dict(lst.calls[0].request.url.params) == {"kind": "handoff", "limit": "1"}
    assert "Hand-off #7" in res.stdout and "laptop" in res.stdout
    assert "Did A" in res.stdout and "## Rules" in res.stdout
    assert res.stdout.index("Did A") < res.stdout.index("# maths")


def test_handoff_show_by_id_and_none(
    logged_in: None,
    linked: Callable[[str], None],
    run: Callable[..., Any],
    respx_mock: respx.MockRouter,
) -> None:
    linked("maths")
    lst = respx_mock.get(f"{API_URL}/projects/maths/sessions").respond(
        200, json=[{**HANDOFF, "summary_md": None}]
    )
    respx_mock.get(f"{API_URL}/projects/maths/context").respond(200, text="brief\n")
    res = run("handoff", "show", "--id", "7")
    assert res.exit_code == 0 and "\nn\n" in res.stdout  # falls back to the note
    assert dict(lst.calls[0].request.url.params) == {"kind": "handoff", "limit": "200"}
    res = run("handoff", "show", "--id", "999")  # unknown id: friendly, exit 0
    assert res.exit_code == 0 and "No hand-off #999" in res.stdout
    lst.respond(200, json=[])
    res = run("handoff", "show")
    assert res.exit_code == 0 and "No hand-off" in res.stdout
