"""0.2.0: parallel contexts (#130), library commands, edit proposals, server age, archived."""

import json
import re
import stat
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
import pytest
import respx
from typer.testing import Result

from sqr import api, claude_session, paths
from sqr.constants import API_LEVEL
from tests.conftest import API_URL
from tests.test_checkin_cmd import checkin_data, ctx, md, mock_complete, mock_get

pytestmark = pytest.mark.usefixtures("logged_in")
Run = Callable[..., Result]
SID = "0b8f2c1e-aaaa-4bbb-8ccc-123456789abc"
NOW = "2026-12-08T10:00:00Z"


def contexts_route(respx_mock: respx.MockRouter) -> respx.Route:
    return respx_mock.routes[0]  # mock_get registers the contexts route first


# --- /checkin: base, pulled, have, parallel ----


def test_first_checkin_asks_for_the_newest_without_base_or_have(
    respx_mock: respx.MockRouter, run: Run, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", SID)
    claude_session.record_start(SID, "/x", None, "maths", reset=True)
    claude_session.set_base(SID, "1111111")
    claude_session.add_have(SID, ["5555555"])  # e.g. `/checkin 5555555` before
    mock_get(respx_mock, checkin_data(), items=[ctx("a1b2c3d")])
    mock_complete(respx_mock)
    assert md(run, "maths").exit_code == 0
    assert dict(contexts_route(respx_mock).calls.last.request.url.params) == {}
    rec = claude_session.read(SID)
    assert rec["base"] == "a1b2c3d" and rec["pulled"] is True
    assert rec["have"] == ["5555555", "a1b2c3d"]


def test_first_checkin_is_quiet_when_the_session_has_the_newest(
    respx_mock: respx.MockRouter, run: Run, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", SID)
    claude_session.record_start(SID, "/x", None, "maths", reset=True)
    claude_session.add_have(SID, ["a1b2c3d"])
    mock_get(respx_mock, checkin_data(), items=[ctx("a1b2c3d")])
    mock_complete(respx_mock)
    r = md(run, "maths")
    assert r.exit_code == 0 and "Saved context" not in r.stdout
    assert claude_session.read(SID)["base"] == "a1b2c3d" and claude_session.pulled(SID)


def test_first_checkin_with_nothing_saved_remembers_none(
    respx_mock: respx.MockRouter, run: Run, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Otherwise the next /checkin would load only the newest of several new contexts."""
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", SID)
    claude_session.record_start(SID, "/x", None, "maths", reset=True)
    mock_get(respx_mock, checkin_data(), items=[])
    mock_complete(respx_mock)
    assert md(run, "maths").exit_code == 0
    assert claude_session.base(SID) == "none" and claude_session.pulled(SID)


def test_later_checkin_sends_have_and_base_and_adds_more(
    respx_mock: respx.MockRouter, run: Run, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", SID)
    claude_session.record_start(SID, "/x", None, "maths", reset=True)
    claude_session.set_base(SID, "none")
    claude_session.mark_pulled(SID, "1111111")
    claude_session.add_have(SID, ["1111111"])
    more = [{"short_id": "bbbbbbb", "created_at": NOW, "agent_name": "x", "summary_md": "S.",
             "parallel": True}]  # fmt: skip
    mock_get(respx_mock, checkin_data(), items=[ctx("a1b2c3d", parallel=True)], more=more)
    mock_complete(respx_mock)
    r = md(run, "maths")
    params = dict(contexts_route(respx_mock).calls.last.request.url.params)
    assert params == {"have": "1111111", "base": "1111111"}
    assert claude_session.have(SID) == ["1111111", "a1b2c3d", "bbbbbbb"]
    assert "Saved in parallel by another session" in r.stdout
    assert "saved in parallel by another session" in r.stdout  # the `more` line
    assert claude_session.read(SID)["base"] == "1111111"  # base stays after the first load


def test_a_record_from_0_1_keeps_working(
    respx_mock: respx.MockRouter, run: Run, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", SID)
    paths.write_json(
        paths.claude_sessions_dir() / f"{SID}.json",
        {"start_cwd": None, "transcript_path": None, "project": "maths", "have": ["9999999"]},
    )
    mock_get(respx_mock, checkin_data(), items=[ctx("a1b2c3d")])
    mock_complete(respx_mock)
    assert md(run, "maths").exit_code == 0
    assert dict(contexts_route(respx_mock).calls.last.request.url.params) == {"have": "9999999"}
    assert claude_session.have(SID) == ["9999999", "a1b2c3d"]


def test_saving_adds_to_have_sets_pulled_and_fills_a_null_base(home: Path) -> None:
    claude_session.record_start(SID, "/x", None, "maths", reset=True)
    claude_session.note_saved(SID, "a1b2c3d")
    rec = claude_session.read(SID)
    assert rec["have"] == ["a1b2c3d"] and rec["pulled"] is True and rec["base"] == "a1b2c3d"
    claude_session.note_saved(SID, "bbbbbbb")
    assert claude_session.read(SID)["base"] == "a1b2c3d"
    claude_session.set_base(SID, "none")
    claude_session.note_saved(SID, "ccccccc")
    assert claude_session.read(SID)["base"] == "none"


# --- utc_offset ----


def test_context_sends_utc_offset(
    respx_mock: respx.MockRouter, run: Run, linked: Callable[[str], None]
) -> None:
    linked("maths")
    route = respx_mock.get(f"{API_URL}/projects/maths/context").respond(200, text="# b\n")
    assert run("context").exit_code == 0
    params = route.calls.last.request.url.params
    assert re.fullmatch(r"-?\d+", params["utc_offset"]) and -840 <= int(params["utc_offset"]) <= 840


def test_offset_is_minutes_east() -> None:
    from datetime import datetime, timedelta, timezone

    from sqr import localtime

    now = datetime(2026, 12, 1, 23, 30, tzinfo=timezone(timedelta(hours=5, minutes=30)))
    assert localtime.today_and_offset(now) == ("2026-12-01", 330)


# --- Server age ----


def seed_known(value: Any) -> None:
    paths.write_json(paths.server_api_path(), {API_URL: value})


def test_server_check_is_remembered_for_ten_minutes_only(respx_mock: respx.MockRouter) -> None:
    meta = respx_mock.get(f"{API_URL}/meta").respond(200, json={"api": API_LEVEL})
    respx_mock.get(f"{API_URL}/projects").respond(200, json=[])
    seed_known({"level": API_LEVEL, "at": time.time() - 30})
    api.client().get("/projects")
    assert meta.call_count == 0
    seed_known({"level": API_LEVEL, "at": time.time() - 601})
    api.client().get("/projects")
    assert meta.call_count == 1
    api.client().get("/projects")
    assert meta.call_count == 1  # remembered again


def test_old_file_format_is_asked_again(respx_mock: respx.MockRouter) -> None:
    meta = respx_mock.get(f"{API_URL}/meta").respond(200, json={"api": API_LEVEL})
    respx_mock.get(f"{API_URL}/projects").respond(200, json=[])
    seed_known(API_LEVEL)
    api.client().get("/projects")
    assert meta.call_count == 1
    assert paths.read_json(paths.server_api_path())[API_URL]["level"] == API_LEVEL


GOOD = "## Context\nIn this session A. Unfinished: B.\n\n## Next\n#1: go\n"


def test_saving_always_asks_the_server_again(
    respx_mock: respx.MockRouter, run: Run, linked: Callable[[str], None]
) -> None:
    linked("maths")
    meta = respx_mock.get(f"{API_URL}/meta").respond(200, json={"api": API_LEVEL})
    respx_mock.post(f"{API_URL}/projects/maths/sessions").respond(
        201, json={"id": 1, "short_id": "a1b2c3d"}
    )
    assert run("checkout", "--stdin", input=GOOD).exit_code == 0
    assert meta.call_count == 1  # the check was fresh in the temp config, so only this one


def unsaved_files() -> list[Path]:
    return sorted(paths.unsaved_dir().glob("*.md"))


def test_older_server_keeps_the_text_and_says_so(
    respx_mock: respx.MockRouter, run: Run, linked: Callable[[str], None]
) -> None:
    linked("maths")
    respx_mock.get(f"{API_URL}/meta").respond(200, json={"api": API_LEVEL - 1})
    write = respx_mock.post(f"{API_URL}/projects/maths/sessions")
    r = run("checkout", "my note", "--stdin", input=GOOD)
    assert r.exit_code == 1 and not write.called
    assert "The server is older than this sqr" in r.stderr
    assert "Nothing was saved to the server" in r.stderr
    (kept,) = unsaved_files()
    assert kept.read_text() == GOOD
    if sys.platform != "win32":  # Windows has no 600 mode
        assert stat.S_IMODE(kept.stat().st_mode) == 0o600
    assert str(kept) in r.stderr.replace("\n", "")
    assert "sqr checkout 'my note' --stdin -p maths < " in r.stderr.replace("\n", "")


def test_unreachable_server_keeps_the_text_too(
    respx_mock: respx.MockRouter, run: Run, linked: Callable[[str], None]
) -> None:
    linked("maths")
    respx_mock.get(f"{API_URL}/meta").mock(side_effect=httpx.ConnectError("x"))
    respx_mock.post(f"{API_URL}/projects/maths/sessions").mock(side_effect=httpx.ConnectError("x"))
    r = run("checkout", "--stdin", input=GOOD)
    assert r.exit_code == 1
    assert "Can't reach the server" in r.stderr and "Nothing was saved" in r.stderr
    (kept,) = unsaved_files()
    assert kept.read_text() == GOOD


def test_a_good_save_leaves_no_file(
    respx_mock: respx.MockRouter, run: Run, linked: Callable[[str], None]
) -> None:
    linked("maths")
    respx_mock.get(f"{API_URL}/meta").respond(200, json={"api": API_LEVEL})
    respx_mock.post(f"{API_URL}/projects/maths/sessions").respond(201, json={"id": 1})
    assert run("checkout", "--stdin", input=GOOD).exit_code == 0
    assert unsaved_files() == []


# --- Archived ----


def test_archived_project_says_so_in_both_outputs(
    respx_mock: respx.MockRouter, run: Run, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SQR_CONSOLE_URL", "https://console.test")
    data = checkin_data()
    data["project"]["archived"] = True
    mock_get(respx_mock, data)
    mock_complete(respx_mock)
    r = md(run, "maths")
    lines = r.stdout.splitlines()
    assert lines[2] == "This project is archived. Restore it in the Console: https://console.test"
    assert "## Heading to" in r.stdout  # the normal output follows
    r = run("checkin", "maths")
    assert "archived" in r.stdout and "Heading" in r.stdout.replace("HEADING TO", "Heading")


def test_active_project_has_no_archived_line(respx_mock: respx.MockRouter, run: Run) -> None:
    mock_get(respx_mock, checkin_data())
    mock_complete(respx_mock)
    assert "archived" not in md(run, "maths").stdout


# --- Library ----


def item(number: int, kind: str = "rule", **kw: Any) -> dict[str, Any]:
    out: dict[str, Any] = {
        "id": 100 + number, "number": number, "kind": kind, "title": f"Item {number}",
        "body_md": "Be brief.\n", "lines": 1, "chars": 9, "diagram_mmd": None,
        "diagram_state": "none" if kind == "workflow" else None,
    }  # fmt: skip
    out.update(kw)
    return out


def test_library_list_shows_what_applies_here(
    respx_mock: respx.MockRouter, run: Run, linked: Callable[[str], None]
) -> None:
    linked("maths")
    respx_mock.get(f"{API_URL}/projects/maths/library").respond(
        200,
        json={
            "space": {"id": 1, "name": "School"},
            "rules": [
                {"item": item(1), "source": "space", "on": True},
                {"item": item(2), "source": "space", "on": False},
                {"item": item(3), "source": "project", "on": True},
            ],
            "workflow": {"item": item(4, "workflow"), "source": "space", "space_item": None},
            "lines": 4, "chars": 40, "size": "ok",
        },
    )  # fmt: skip
    r = run("library", "list")
    assert r.exit_code == 0, r.stderr
    assert "rule 1  Item 1" in r.stdout and "turned off in this project" in r.stdout
    assert "workflow 4  Item 4" in r.stdout and "4 lines, 40 characters" in r.stdout


def test_library_list_all_and_show(respx_mock: respx.MockRouter, run: Run) -> None:
    items = [item(1), item(2, "workflow", body_md="Do X.\n", diagram_mmd="flowchart TD\nA-->B")]
    respx_mock.get(f"{API_URL}/library").respond(200, json=items)
    r = run("library", "list", "--all")
    assert "rule 1" in r.stdout and "workflow 2" in r.stdout
    r = run("library", "show", "2")
    assert r.exit_code == 0 and "Do X." in r.stdout and "A-->B" in r.stdout
    r = run("library", "show", "9")
    assert r.exit_code == 1 and "No rule or workflow number 9" in r.stderr


def test_library_diagram_saves_and_confirms(respx_mock: respx.MockRouter, run: Run) -> None:
    respx_mock.get(f"{API_URL}/library").respond(200, json=[item(2, "workflow")])
    put = respx_mock.put(f"{API_URL}/library/102/diagram").respond(200, json=item(2, "workflow"))
    r = run("library", "diagram", "2", "--text", "abcd1234", input="flowchart TD\nA-->B\n")
    assert r.exit_code == 0, r.stderr
    assert r.stdout.strip() == "✓ Diagram saved for workflow 2."
    assert json.loads(put.calls.last.request.content) == {
        "diagram_mmd": "flowchart TD\nA-->B\n",
        "text_hash": "abcd1234",
    }


def test_library_diagram_passes_the_422_reason_through(
    respx_mock: respx.MockRouter, run: Run
) -> None:
    respx_mock.get(f"{API_URL}/library").respond(200, json=[item(2, "workflow")])
    respx_mock.put(f"{API_URL}/library/102/diagram").respond(
        422, json={"detail": "The diagram must start with flowchart or graph."}
    )
    r = run("library", "diagram", "2", input="pie\n")
    assert r.exit_code == 1
    assert "The diagram must start with flowchart or graph." in r.stderr


def test_library_diagram_refuses_rules_and_empty_input(
    respx_mock: respx.MockRouter, run: Run
) -> None:
    respx_mock.get(f"{API_URL}/library").respond(200, json=[item(1)])
    assert "only workflows" in run("library", "diagram", "1", input="flowchart TD\n").stderr
    assert "empty" in run("library", "diagram", "1", input="  \n").stderr


# --- propose edit-text and the diff ---------------------------------------------------------------


def edit_proposal(pid: int = 7, body: str = "Be brief.\nAlways test.", **kw: Any) -> dict[str, Any]:
    out: dict[str, Any] = {
        "id": pid, "project_id": 1, "session_id": None, "kind": "edit_library_item",
        "payload_json": {"item_id": 101, "body_md": body, "base_hash": "abcd1234"},
        "why": "tests were skipped", "status": "pending", "decided_at": None, "created_at": NOW,
        "library_item": {"id": 101, "number": 1, "kind": "rule", "title": "Item 1",
                         "body_md": "Be brief.\nNever test.\n"},
    }  # fmt: skip
    out.update(kw)
    return out


def test_propose_edit_text_from_stdin(
    respx_mock: respx.MockRouter, run: Run, linked: Callable[[str], None]
) -> None:
    linked("maths")
    respx_mock.get(f"{API_URL}/library").respond(200, json=[item(1)])
    post = respx_mock.post(f"{API_URL}/projects/maths/proposals").respond(201, json=edit_proposal())
    r = run("propose", "edit-text", "1", "--title", "New", "--why", "because", input="New text\n")
    assert r.exit_code == 0, r.stderr
    assert json.loads(post.calls.last.request.content) == {
        "kind": "edit_library_item",
        "payload": {"item_id": 101, "body_md": "New text", "title": "New"},
        "why": "because",
        "session_id": None,
    }


def test_propose_edit_text_needs_text_why_and_a_real_number(
    respx_mock: respx.MockRouter, run: Run, linked: Callable[[str], None], home: Path
) -> None:
    linked("maths")
    respx_mock.get(f"{API_URL}/library").respond(200, json=[item(1)])
    assert "empty" in run("propose", "edit-text", "1", "--why", "w", input="\n").stderr
    assert "--why is required" in run("propose", "edit-text", "1", "--why", " ", input="x").stderr
    r = run("propose", "edit-text", "9", "--why", "w", input="x")
    assert r.exit_code == 1 and "No rule or workflow number 9" in r.stderr
    (home / "t.md").write_text("From file\n")
    post = respx_mock.post(f"{API_URL}/projects/maths/proposals").respond(201, json=edit_proposal())
    assert run("propose", "edit-text", "1", "--why", "w", "--file", "t.md").exit_code == 0
    assert json.loads(post.calls.last.request.content)["payload"]["body_md"] == "From file"


def test_review_shows_the_diff(
    respx_mock: respx.MockRouter, run: Run, linked: Callable[[str], None]
) -> None:
    linked("maths")
    respx_mock.get(f"{API_URL}/projects/maths/proposals").respond(200, json=[edit_proposal()])
    r = run("review")
    assert r.exit_code == 0, r.stderr
    assert 'change the text of rule 1 "Item 1"' in r.stdout
    assert "-Never test." in r.stdout and "+Always test." in r.stdout


def test_md_checkin_shows_the_diff_and_a_deleted_item(
    respx_mock: respx.MockRouter, run: Run
) -> None:
    gone = edit_proposal(8, library_item=None)
    mock_get(respx_mock, checkin_data(proposals=[edit_proposal(), gone]))
    mock_complete(respx_mock)
    out = md(run, "maths").stdout
    assert "```diff" in out and "-Never test." in out and "+Always test." in out
    assert "no longer exists" in out
    assert "sqr --as-me review accept 7" in out


# --- Texts that must stay in step ----


def test_checkout_prompt_and_command_have_the_same_seven_headings() -> None:
    from importlib import resources

    def headings(text: str) -> list[str]:
        return re.findall(
            r"^## (Context|User|Done|In progress|Next|Files|Open questions)$", text, re.M
        )

    cmd = (resources.files("sqr") / "templates" / "commands" / "checkout.md").read_text("utf-8")
    prompt = (resources.files("sqr") / "prompts" / "checkout.md").read_text("utf-8")
    # the prompt writes them inside a JSON example ("## Context\n...") and a sentence
    in_prompt = re.findall(r"## (Context|User|Done|In progress|Next|Files|Open questions)", prompt)
    expected = ["Context", "User", "Done", "In progress", "Next", "Files", "Open questions"]
    assert headings(cmd) == expected
    order = [h for h in in_prompt if h in expected]
    assert order[:7] == expected  # first mention, in the "exactly these headings" sentence
    assert re.search(
        r'"## Context", "## User", "## Done",\s+"## In progress", "## Next", "## Files", '
        r'"## Open questions"',
        prompt,
    )


def test_prompt_rules_block_has_the_edit_text_line() -> None:
    from sqr import checkout

    line = (
        '- To change a rule or workflow: `sqr propose edit-text <n> --why "..."` '
        "with the new text on stdin. Never edit them otherwise."
    )
    text = checkout.load_template()
    assert line in text
    assert text.index("Goal or sub-goal changes") < text.index(line)
