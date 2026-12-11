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
    assert "Checkpoint stashed. Run /clear to start fresh" in res.stdout  # old server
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


# --- push / pull / log (Decision 29) ---------------------------------------------------

SNAP = {
    "active_subgoal": {"id": 3, "title": "Ship v1"},
    "tasks": [
        {"id": 11, "title": "Write tests", "column": "in_progress"},
        {"id": 12, "title": "Pick DB", "column": "decision"},
        {"id": 13, "title": "Fix bug", "column": "in_progress"},
    ],
}
H2 = {
    **HANDOFF,
    "id": 9,
    "short_id": "abc1234",
    "summary_md": "# Checkpoint\n\nDone: " + "x" * 100,
    "agent_name": None,
    "snapshot_json": SNAP,
    "newer": 2,
}


def test_push_prints_short_id(
    logged_in: None,
    linked: Callable[[str], None],
    run: Callable[..., Any],
    respx_mock: respx.MockRouter,
) -> None:
    linked("maths")
    respx_mock.post(f"{API_URL}/projects/maths/sessions").respond(
        201, json={"id": 1, "short_id": "abc1234"}
    )
    res = run("handoff", "push", "--stdin", input="Done: A\n")
    assert res.exit_code == 0, res.output
    assert "Hand-off abc1234 saved." in res.stdout
    assert "/handoff-pull abc1234 (or /handoff-pull for the latest)" in res.stdout


def test_pull_latest_and_ref(
    logged_in: None,
    linked: Callable[[str], None],
    run: Callable[..., Any],
    respx_mock: respx.MockRouter,
) -> None:
    linked("maths")
    respx_mock.get(f"{API_URL}/projects/maths/context").respond(
        200, text="# maths\n\n## Rules\nx\n"
    )
    latest = respx_mock.get(f"{API_URL}/projects/maths/handoffs/latest").respond(200, json=H2)
    byref = respx_mock.get(f"{API_URL}/projects/maths/handoffs/abc1").respond(
        200, json={**H2, "newer": 0}
    )
    res = run("handoff", "pull")
    assert res.exit_code == 0, res.output
    assert latest.called
    out = res.stdout
    assert "Hand-off abc1234 · " in out and "· you" in out
    assert "Note: 2 newer hand-offs exist. See `sqr handoff log`." in out
    assert "## Board at hand-off" in out and "Active sub-goal: #3 Ship v1" in out
    assert "in_progress:\n  #11 Write tests\n  #13 Fix bug" in out
    assert "decision:\n  #12 Pick DB" in out
    assert out.index("Done: xxx") < out.index("## Board") < out.index("---") < out.index("## Rules")
    res = run("handoff", "pull", "abc1")
    assert res.exit_code == 0 and byref.called and "Note:" not in res.stdout


def test_pull_snapshot_null_and_errors(
    logged_in: None,
    linked: Callable[[str], None],
    run: Callable[..., Any],
    respx_mock: respx.MockRouter,
) -> None:
    linked("maths")
    respx_mock.get(f"{API_URL}/projects/maths/context").respond(200, text="brief\n")
    latest = respx_mock.get(f"{API_URL}/projects/maths/handoffs/latest").respond(
        200, json={**H2, "snapshot_json": None, "newer": 0}
    )
    res = run("handoff", "pull")
    assert res.exit_code == 0 and "Board at hand-off" not in res.stdout
    latest.respond(404, json={"detail": "none"})
    res = run("handoff", "pull")
    assert res.exit_code == 0 and "No hand-offs" in res.stdout
    respx_mock.get(f"{API_URL}/projects/maths/handoffs/zzzz").respond(404, json={"detail": "x"})
    res = run("handoff", "pull", "zzzz")
    assert res.exit_code == 1 and "No hand-off zzzz." in res.stderr
    respx_mock.get(f"{API_URL}/projects/maths/handoffs/abc1").respond(
        409, json={"detail": "Ambiguous: abc1234, abc1999"}
    )
    res = run("handoff", "pull", "abc1")
    assert res.exit_code == 1 and "abc1234, abc1999" in res.stderr


def test_log_format(
    logged_in: None,
    linked: Callable[[str], None],
    run: Callable[..., Any],
    respx_mock: respx.MockRouter,
) -> None:
    linked("maths")
    lst = respx_mock.get(f"{API_URL}/projects/maths/handoffs").respond(
        200, json=[H2, {**HANDOFF, "short_id": "def5678", "agent_name": "laptop"}]
    )
    res = run("handoff", "log", "-n", "5")
    assert res.exit_code == 0, res.output
    assert dict(lst.calls[0].request.url.params) == {"limit": "5"}
    l1, l2 = res.stdout.strip().splitlines()
    assert l1.startswith("abc1234  ") and "  you  Done: xxx" in l1 and l1.endswith("…  (latest)")
    assert "# Checkpoint" not in l1
    assert l2.startswith("def5678  ") and "  laptop  Did A" in l2 and "(latest)" not in l2
    lst.respond(200, json=[])
    res = run("handoff", "log")
    assert res.exit_code == 0 and "No hand-offs" in res.stdout


def test_show_aliases(
    logged_in: None,
    linked: Callable[[str], None],
    run: Callable[..., Any],
    respx_mock: respx.MockRouter,
) -> None:
    linked("maths")
    respx_mock.get(f"{API_URL}/projects/maths/context").respond(200, text="brief\n")
    latest = respx_mock.get(f"{API_URL}/projects/maths/handoffs/latest").respond(200, json=H2)
    res = run("handoff", "show", "--latest")
    assert res.exit_code == 0 and latest.called
    sess = respx_mock.get(f"{API_URL}/sessions/7").respond(200, json=HANDOFF)
    res = run("handoff", "show", "--id", "7")
    assert res.exit_code == 0 and sess.called and "Hand-off #7" in res.stdout
    byref = respx_mock.get(f"{API_URL}/projects/maths/handoffs/abc1234").respond(200, json=H2)
    res = run("handoff", "show", "abc1234")
    assert res.exit_code == 0 and byref.called
    respx_mock.get(f"{API_URL}/sessions/999").respond(404, json={"detail": "x"})
    res = run("handoff", "show", "--id", "999")
    assert res.exit_code == 1 and "No hand-off #999" in res.stderr
