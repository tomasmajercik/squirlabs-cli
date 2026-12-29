"""#49 tips for the agent, and text hygiene (control characters stripped before sending)."""

import json
from collections.abc import Callable

import httpx
import pytest
import respx
from typer.testing import Result

from sqr import clean as clean_mod
from sqr import hooks
from tests.conftest import API_URL
from tests.test_checkin_cmd import checkin_data, mock_complete, mock_get

pytestmark = pytest.mark.usefixtures("logged_in")

Run = Callable[..., Result]
TIP = "The user has no workflow yet. Offer to save one."
GOOD = "## Context\nIn this session A. Unfinished: B.\n\n## Next\n#1: go\n"


def draw(respx_mock: respx.MockRouter, tip: object = {"key": "k", "text": TIP}) -> respx.Route:  # noqa: B006
    return respx_mock.post(f"{API_URL}/tips/draw").respond(200, json={"tip": tip})


def task_add(respx_mock: respx.MockRouter) -> None:
    respx_mock.get(f"{API_URL}/projects/p1/subgoals").respond(200, json=[])
    respx_mock.post(f"{API_URL}/projects/p1/tasks").respond(
        201, json={"id": 1, "number": 3, "column": "todo", "title": "x"}
    )


def test_task_add_shows_the_tip_last(respx_mock: respx.MockRouter, run: Run) -> None:
    task_add(respx_mock)
    route = draw(respx_mock)
    r = run("task", "add", "x", "-p", "p1")
    assert r.exit_code == 0, r.stderr
    lines = r.stdout.strip().splitlines()
    assert lines[0] == "✓ #3 added to todo"
    assert lines[-1] == f"Tip for the agent: {TIP}"
    assert json.loads(route.calls.last.request.content) == {"command": "task_add"}


def test_session_id_is_sent_from_env(
    respx_mock: respx.MockRouter, run: Run, monkeypatch: pytest.MonkeyPatch
) -> None:
    task_add(respx_mock)
    route = draw(respx_mock)
    monkeypatch.setenv("CLAUDE_SESSION_ID", "abcd1234-sess")
    run("task", "add", "x", "-p", "p1")
    assert json.loads(route.calls.last.request.content)["session_id"] == "abcd1234-sess"


def test_null_tip_prints_nothing(respx_mock: respx.MockRouter, run: Run) -> None:
    task_add(respx_mock)
    draw(respx_mock, None)
    r = run("task", "add", "x", "-p", "p1")
    assert r.exit_code == 0 and "Tip" not in r.stdout and r.stderr == ""


@pytest.mark.parametrize("status", [404, 405, 500])
def test_server_error_is_silent(respx_mock: respx.MockRouter, run: Run, status: int) -> None:
    task_add(respx_mock)
    respx_mock.post(f"{API_URL}/tips/draw").respond(status, json={"detail": "nope"})
    r = run("task", "add", "x", "-p", "p1")
    assert r.exit_code == 0 and "Tip" not in r.stdout and r.stderr == ""


def test_timeout_and_bad_json_are_silent(respx_mock: respx.MockRouter, run: Run) -> None:
    task_add(respx_mock)
    respx_mock.post(f"{API_URL}/tips/draw").mock(side_effect=httpx.ReadTimeout("slow"))
    r = run("task", "add", "x", "-p", "p1")
    assert r.exit_code == 0 and "Tip" not in r.stdout and r.stderr == ""
    respx_mock.post(f"{API_URL}/tips/draw").respond(200, content=b"not json")
    r = run("task", "add", "x", "-p", "p1")
    assert r.exit_code == 0 and "Tip" not in r.stdout and r.stderr == ""


def test_headless_never_draws(
    respx_mock: respx.MockRouter, run: Run, monkeypatch: pytest.MonkeyPatch
) -> None:
    task_add(respx_mock)
    route = draw(respx_mock)
    monkeypatch.setenv("SQR_HEADLESS", "1")
    r = run("task", "add", "x", "-p", "p1")
    assert r.exit_code == 0 and route.call_count == 0 and "Tip" not in r.stdout


def test_checkin_md_tip_is_plain_and_last(respx_mock: respx.MockRouter, run: Run) -> None:
    mock_get(respx_mock, checkin_data())
    mock_complete(respx_mock)
    route = draw(respx_mock)
    r = run("checkin", "maths", "--md", "--session", "sess-12345678")
    assert r.exit_code == 0, r.stderr
    assert r.stdout.rstrip().splitlines()[-1] == f"Tip for the agent: {TIP}"
    body = json.loads(route.calls.last.request.content)
    assert body == {"command": "checkin", "session_id": "sess-12345678"}


def test_checkin_md_without_tip_support_is_unchanged(
    respx_mock: respx.MockRouter, run: Run
) -> None:
    mock_get(respx_mock, checkin_data())
    mock_complete(respx_mock)
    respx_mock.post(f"{API_URL}/tips/draw").respond(404, json={"detail": "Not Found"})
    r = run("checkin", "maths", "--md")
    assert r.exit_code == 0 and "Tip" not in r.stdout and "check-in problem" not in r.stdout


def test_checkout_stdin_tip(
    respx_mock: respx.MockRouter, run: Run, linked: Callable[[str], None]
) -> None:
    linked("maths")
    respx_mock.get(f"{API_URL}/meta").respond(200, json={"api": 99})
    respx_mock.post(f"{API_URL}/projects/maths/sessions").respond(
        201, json={"id": 1, "short_id": "a1b2c3d"}
    )
    route = draw(respx_mock)
    r = run("checkout", "--stdin", input=GOOD)
    assert r.exit_code == 0, r.stderr
    assert r.stdout.strip().splitlines()[-1] == f"Tip for the agent: {TIP}"
    assert json.loads(route.calls.last.request.content)["command"] == "checkout"


def test_library_list_tip(
    respx_mock: respx.MockRouter, run: Run, linked: Callable[[str], None]
) -> None:
    linked("maths")
    respx_mock.get(f"{API_URL}/projects/maths/library").respond(
        200, json={"rules": [], "workflow": None, "lines": 0, "chars": 0}
    )
    route = draw(respx_mock)
    r = run("library", "list")
    assert "No rules or orchestration" in r.stdout
    assert r.stdout.strip().splitlines()[-1] == f"Tip for the agent: {TIP}"
    assert route.call_count == 1
    respx_mock.get(f"{API_URL}/library").respond(
        200, json=[{"kind": "rule", "number": 1, "title": "T", "lines": 1}]
    )
    r = run("library", "list", "--all")
    assert r.stdout.strip().splitlines()[-1] == f"Tip for the agent: {TIP}"
    assert json.loads(route.calls.last.request.content)["command"] == "library_list"


def test_hooks_never_import_or_call_tips() -> None:
    import inspect

    src = inspect.getsource(hooks)
    assert "tips" not in src and "/tips/draw" not in src


# --- text hygiene --------------------------------------------------------------------------------


def test_clean_strips_ansi_and_controls_but_keeps_whitespace() -> None:
    dirty = "\x1b[31mred\x1b[0m\ttab\r\nline\x00\x07 \x1b]0;title\x07ok\x1b[1;32;40mX\x7f"
    assert clean_mod.clean(dirty) == "red\ttab\r\nline okX"
    assert clean_mod.clean("plain ünïcode ✓\n") == "plain ünïcode ✓\n"


def test_checkout_stdin_sends_a_clean_context(
    respx_mock: respx.MockRouter, run: Run, linked: Callable[[str], None]
) -> None:
    linked("maths")
    respx_mock.get(f"{API_URL}/meta").respond(200, json={"api": 99})
    route = respx_mock.post(f"{API_URL}/projects/maths/sessions").respond(
        201, json={"id": 1, "short_id": "a1b2c3d"}
    )
    ctx = "## Context\n\x1b[32mgreen\x1b[0m work\x00\n\n## Next\n#1: go\n"
    r = run("checkout", "note\x1b[1m!", "--stdin", input=ctx)
    assert r.exit_code == 0, r.stderr
    body = json.loads(route.calls.last.request.content)
    assert body["context_md"] == "## Context\ngreen work\n\n## Next\n#1: go\n"
    assert body["note"] == "note!"


def test_task_notes_and_library_text_are_clean(
    respx_mock: respx.MockRouter, run: Run, linked: Callable[[str], None]
) -> None:
    linked("maths")
    respx_mock.get(f"{API_URL}/projects/maths/subgoals").respond(200, json=[])
    route = respx_mock.post(f"{API_URL}/projects/maths/tasks").respond(
        201, json={"id": 1, "number": 1, "column": "todo"}
    )
    run("task", "add", "x", "--notes", "a\x1b[31mb\x00")
    assert json.loads(route.calls.last.request.content)["notes_md"] == "ab"
