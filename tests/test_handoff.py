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
