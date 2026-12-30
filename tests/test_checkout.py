"""Check-out: transcript lookup, condensing, prompt, worker, command."""

import json
import os
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import respx

from sqr import checkout, paths
from tests.conftest import API_URL

FAKE = Path(__file__).parent / "fake_claude" / "claude"
SESSION_ID = 7


def fake_claude_bin(folder: Path) -> str:
    """The fake `claude`: the script itself on POSIX (shebang), a .cmd wrapper on Windows."""
    if not sys.platform.startswith("win"):
        return str(FAKE)
    wrapper = folder / "claude.cmd"
    wrapper.write_text(f'@echo off\r\n"{sys.executable}" "{FAKE}" %*\r\n', encoding="utf-8")
    return str(wrapper)


def _line(role: str, content: Any, **extra: Any) -> str:
    return json.dumps({"type": role, "message": {"role": role, "content": content}, **extra})


def write_transcript(path: Path, lines: list[str]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


# --- encoding / lookup ---------------------------------------------------------------------------


def test_encode_cwd() -> None:
    assert checkout.encode_cwd("/Users/x/my_proj.v2") == "-Users-x-my-proj-v2"


def test_find_transcript_prefers_state_unless_newer_jsonl(home: Path) -> None:
    proj = home / "work"
    proj.mkdir()
    (proj / ".sqr").write_text('project = "p"\n', encoding="utf-8")
    recorded = write_transcript(home / "elsewhere" / "old.jsonl", [_line("user", "hi")])
    paths.write_json(
        paths.state_path(),
        {str(proj.resolve()): {"transcript_path": str(recorded), "session_id": "S1"}},
    )
    assert checkout.find_transcript(proj, proj) == (recorded, "S1")

    live = write_transcript(
        paths.claude_dir() / "projects" / checkout.encode_cwd(proj.resolve()) / "live.jsonl",
        [_line("user", "hi")],
    )
    now = time.time()
    os.utime(recorded, (now - 100, now - 100))
    os.utime(live, (now, now))
    assert checkout.find_transcript(proj, proj) == (live, "live")
    os.utime(live, (now - 200, now - 200))
    assert checkout.find_transcript(proj, proj) == (recorded, "S1")


def test_find_transcript_none_and_parent_entry(home: Path) -> None:
    root = home / "root"
    sub = root / "sub"
    sub.mkdir(parents=True)
    assert checkout.find_transcript(sub, root) == (None, None)
    rec = write_transcript(home / "t.jsonl", [_line("user", "hi")])
    paths.write_json(
        paths.state_path(), {str(root.resolve()): {"transcript_path": str(rec), "session_id": "R"}}
    )
    assert checkout.find_transcript(sub, root) == (rec, "R")


# --- condensing / prompt -------------------------------------------------------------------------


def test_condense_drops_tool_output_and_keeps_tail(tmp_path: Path) -> None:
    t = write_transcript(
        tmp_path / "t.jsonl",
        [
            _line("user", "first question"),
            _line("assistant", [{"type": "thinking", "thinking": "SECRET-THOUGHT"}]),
            _line(
                "assistant",
                [
                    {"type": "text", "text": "answer one"},
                    {
                        "type": "tool_use",
                        "id": "1",
                        "name": "Bash",
                        "input": {"command": "TOOLCMD"},
                    },
                ],
            ),
            _line("user", [{"type": "tool_result", "tool_use_id": "1", "content": "TOOLOUT"}]),
            _line("user", "meta stuff", isMeta=True),
            json.dumps({"type": "system", "content": "SYSTEMLINE"}),
            "not json at all",
            _line("user", [{"type": "text", "text": "second question"}]),
        ],
    )
    out = checkout.condense_transcript(t)
    assert out == "USER: first question\n\nASSISTANT: answer one\n\nUSER: second question"
    for bad in ("SECRET-THOUGHT", "TOOLCMD", "TOOLOUT", "SYSTEMLINE", "meta stuff"):
        assert bad not in out

    big = write_transcript(
        tmp_path / "b.jsonl", [_line("user", "x" * 300_000), _line("user", "END")]
    )
    short = checkout.condense_transcript(big)
    assert len(short) == 100_000 and short.endswith("USER: END")


def test_prompt_has_rules_note_and_ids() -> None:
    prompt = checkout.build_prompt(
        "left off at 3.14 {{BRIEF}}",
        "the brief",
        [{"id": 5, "number": 15, "column": "todo", "title": "Do thing", "subgoal_id": 2}],
        [{"id": 2, "number": 4, "status": "active", "title": "Sub", "due_on": "2027-01-10"}],
        "USER: hello",
    )
    assert "## How to work with sqr" in prompt
    assert "Never to done." not in prompt
    assert "mv <n> done" in prompt
    assert "Tasks only the user can do are never started by you" in prompt
    assert "left off at 3.14 {{BRIEF}}" in prompt
    assert "15 | todo | 4 | anyone | Do thing" in prompt
    assert "5 | todo | 2" not in prompt  # ids are not shown
    assert "4 | active | 2027-01-10 | Sub" in prompt
    assert "USER: hello" in prompt
    assert "Do NOT use any tools" in prompt
    assert "no code fences" in prompt


def test_extract_json_object_variants() -> None:
    assert checkout.extract_json_object('{"a": 1}') == {"a": 1}
    assert checkout.extract_json_object('```json\n{"a": {"b": 2}}\n```') == {"a": {"b": 2}}
    assert checkout.extract_json_object('hi {nope} then {"a": 3} bye') == {"a": 3}
    assert checkout.extract_json_object("nothing") is None


# --- worker --------------------------------------------------------------------------------------

TASKS = [
    {
        "id": 1,
        "number": 11,
        "column": "in_progress",
        "title": "T1",
        "subgoal_id": 1,
        "notes_md": "",
    },
    {"id": 2, "number": 12, "column": "todo", "title": "T2", "subgoal_id": 1, "notes_md": "old"},
    {"id": 3, "number": 13, "column": "todo", "title": "T3", "subgoal_id": None, "notes_md": ""},
]
SUBGOALS = [{"id": 1, "number": 3, "status": "active", "title": "Sub"}]


@pytest.fixture
def job(home: Path, logged_in: None, monkeypatch: pytest.MonkeyPatch) -> Path:
    tp = write_transcript(
        home / "t.jsonl", [_line("user", "work on 3.14"), _line("assistant", "ok done 3.13")]
    )
    paths.write_json(
        checkout.job_path(SESSION_ID),
        {
            "session_id": SESSION_ID,
            "slug": "maths",
            "env": "local",
            "cwd": str(home),
            "project_root": str(home),
            "transcript_path": str(tp),
            "claude_session_id": "abc",
            "note": "3.14 still wrong",
        },
    )
    monkeypatch.setenv("SQR_CLAUDE_BIN", fake_claude_bin(home.parent))
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "ok")
    return tp


def mock_api(r: respx.MockRouter) -> dict[str, respx.Route]:
    return {
        "ctx": r.get(f"{API_URL}/projects/maths/context").respond(200, text="# brief"),
        "tasks_get": r.get(f"{API_URL}/projects/maths/tasks").respond(200, json=TASKS),
        "subs": r.get(f"{API_URL}/projects/maths/subgoals").respond(200, json=SUBGOALS),
        "task_add": r.post(f"{API_URL}/projects/maths/tasks").respond(201, json={"id": 9}),
        "ask": r.post(url__regex=rf"{API_URL}/tasks/\d+/ask").respond(200, json={}),
        "prop": r.post(f"{API_URL}/projects/maths/proposals").respond(201, json={"id": 1}),
        "session": r.patch(f"{API_URL}/sessions/{SESSION_ID}").respond(200, json={}),
        "task_patch": r.patch(url__regex=rf"{API_URL}/tasks/\d+").respond(200, json={}),
    }


def bodies(route: respx.Route) -> list[dict[str, Any]]:
    return [json.loads(c.request.content) for c in route.calls]


def test_worker_ok_applies_everything(
    job: Path, respx_mock: respx.MockRouter, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    prompt_out = tmp_path / "prompt.txt"
    argv_out = tmp_path / "argv.json"
    monkeypatch.setenv("FAKE_CLAUDE_PROMPT_OUT", str(prompt_out))
    monkeypatch.setenv("FAKE_CLAUDE_ARGV_OUT", str(argv_out))
    monkeypatch.setenv("SQR_CHECKOUT_MODEL", "sonnet")
    r = mock_api(respx_mock)
    assert checkout.run_worker(SESSION_ID) is True

    final = bodies(r["session"])[-1]
    assert final["status"] == "ready"
    assert final["summary_md"].startswith("Finished exercises")
    assert final["next_step"]["task_id"] == 1  # number 11 -> id 1
    assert final["context_md"].startswith("## Context\n")
    assert "## Next\n#11:" in final["context_md"]
    assert bodies(r["task_add"]) == [
        {
            "title": "Re-read example 3.6",
            "column": "todo",
            "notes_md": "Needed for 3.14",
            "subgoal_id": 1,
        }
    ]
    patches = {
        int(str(c.request.url).rsplit("/", 1)[1]): json.loads(c.request.content)
        for c in r["task_patch"].calls
    }
    assert patches[1] == {"column": "done"}
    assert patches[2] == {"notes_md": "old\n\nUse the lecture method"}
    assert 3 not in patches and 999 not in patches  # decision move skipped; unknown number skipped
    assert [str(c.request.url).rsplit("/", 2)[1] for c in r["ask"].calls] == ["2"]
    assert bodies(r["ask"]) == [{"question": "Textbook method or lecture method?"}]
    assert bodies(r["prop"]) == [
        {
            "kind": "complete_subgoal",
            "payload": {"subgoal_id": 1},
            "why": "All exercises done.",
            "session_id": SESSION_ID,
        }
    ]
    prompt = prompt_out.read_text(encoding="utf-8")
    assert "3.14 still wrong" in prompt and "work on 3.14" in prompt and "# brief" in prompt
    assert json.loads(argv_out.read_text(encoding="utf-8")) == [
        "-p",
        "--output-format",
        "json",
        "--no-session-persistence",
        "--tools",
        "",
        "--model",
        "sonnet",
    ]


@pytest.mark.parametrize("mode", ["fenced", "prose_around"])
def test_worker_tolerates_fences_and_prose(
    job: Path, respx_mock: respx.MockRouter, monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    monkeypatch.setenv("FAKE_CLAUDE_MODE", mode)
    r = mock_api(respx_mock)
    assert checkout.run_worker(SESSION_ID) is True
    assert bodies(r["session"])[-1]["status"] == "ready"


@pytest.mark.parametrize(
    ("mode", "fragment"),
    [
        ("invalid_json", "no JSON object"),
        ("bad_shape", "wrong shape"),
        ("is_error", "Credit balance"),
        ("exit_1", "code 1"),
        ("slow", "timed out"),
    ],
)
def test_worker_failure_modes(
    job: Path,
    respx_mock: respx.MockRouter,
    monkeypatch: pytest.MonkeyPatch,
    mode: str,
    fragment: str,
) -> None:
    monkeypatch.setenv("FAKE_CLAUDE_MODE", mode)
    monkeypatch.setenv("SQR_CHECKOUT_TIMEOUT", "1")
    r = mock_api(respx_mock)
    assert checkout.run_worker(SESSION_ID) is False
    final = bodies(r["session"])[-1]
    assert final["status"] == "failed"
    assert fragment in final["error"]
    assert not r["task_add"].called and not r["prop"].called


def test_worker_missing_binary_and_transcript(
    job: Path, respx_mock: respx.MockRouter, monkeypatch: pytest.MonkeyPatch
) -> None:
    r = mock_api(respx_mock)
    monkeypatch.setenv("SQR_CLAUDE_BIN", "/nonexistent/claude")
    assert checkout.run_worker(SESSION_ID) is False
    assert "not found" in bodies(r["session"])[-1]["error"]
    job.unlink()
    assert checkout.run_worker(SESSION_ID) is False
    assert "No Claude Code transcript" in bodies(r["session"])[-1]["error"]


def test_worker_server_error_fails_session(job: Path, respx_mock: respx.MockRouter) -> None:
    r = mock_api(respx_mock)
    r["ctx"].respond(500, text="oops")
    assert checkout.run_worker(SESSION_ID) is False
    final = bodies(r["session"])[-1]
    assert final["status"] == "failed" and final["error"]


def test_worker_skips_rejected_change(job: Path, respx_mock: respx.MockRouter) -> None:
    r = mock_api(respx_mock)
    r["task_add"].respond(422, json={"detail": "bad"})
    r["prop"].respond(403, json={"detail": "no"})
    assert checkout.run_worker(SESSION_ID) is True
    assert bodies(r["session"])[-1]["status"] == "ready"


def test_worker_error_has_no_transcript_text(
    job: Path, respx_mock: respx.MockRouter, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "invalid_json")
    r = mock_api(respx_mock)
    checkout.run_worker(SESSION_ID)
    assert "work on 3.14" not in json.dumps(bodies(r["session"]))


# --- command -------------------------------------------------------------------------------------


@pytest.fixture
def popen_calls(monkeypatch: pytest.MonkeyPatch) -> list[tuple[list[str], dict[str, Any]]]:
    calls: list[tuple[list[str], dict[str, Any]]] = []

    class FakePopen:
        def __init__(self, args: list[str], **kw: Any) -> None:
            calls.append((args, kw))

    monkeypatch.setattr(subprocess, "Popen", FakePopen)
    return calls


def test_checkout_command(
    home: Path,
    logged_in: None,
    linked: Callable[[str], None],
    run: Callable[..., Any],
    respx_mock: respx.MockRouter,
    popen_calls: list[tuple[list[str], dict[str, Any]]],
) -> None:
    linked("maths")
    tp = write_transcript(
        paths.claude_dir() / "projects" / checkout.encode_cwd(home.resolve()) / "S9.jsonl",
        [_line("user", "hi")],
    )
    respx_mock.get(f"{API_URL}/meta").respond(200, json={"api": 2})
    route = respx_mock.post(f"{API_URL}/projects/maths/sessions").respond(
        201, json={"id": 42, "short_id": "a1b2c3d"}
    )
    t0 = time.monotonic()
    res = run("checkout", "left off here")
    assert time.monotonic() - t0 < 1.0
    assert res.exit_code == 0, res.output
    assert "Stashed. Squirreling it away in the background." in res.stdout
    assert "a1b2c3d" in res.stdout and "sqr checkin a1b2c3d --open" in res.stdout
    assert json.loads(route.calls[0].request.content) == {
        "kind": "checkout",
        "status": "processing",
        "note": "left off here",
        "claude_session_id": "S9",
        "cwd": str(home.resolve()),
        "start_cwd": None,
    }
    jobf = paths.read_json(checkout.job_path(42))
    assert jobf["slug"] == "maths" and jobf["note"] == "left off here"
    assert jobf["transcript_path"] == str(tp) and jobf["env"] == "local"
    args, kw = popen_calls[0]
    assert args[1:] == ["-m", "sqr", "--env", "local", "_checkout-worker", "42"]
    if sys.platform.startswith("win"):
        assert kw["creationflags"] & 0x8 and kw["creationflags"] & 0x200  # DETACHED, NEW GROUP
        assert "start_new_session" not in kw
    else:
        assert kw["start_new_session"] is True
    assert kw["stdin"] == subprocess.DEVNULL
    assert kw["cwd"] == home.resolve()


def test_checkout_without_transcript_still_proceeds(
    logged_in: None,
    linked: Callable[[str], None],
    run: Callable[..., Any],
    respx_mock: respx.MockRouter,
    popen_calls: list[tuple[list[str], dict[str, Any]]],
) -> None:
    linked("maths")
    respx_mock.get(f"{API_URL}/meta").respond(200, json={"api": 2})
    respx_mock.post(f"{API_URL}/projects/maths/sessions").respond(
        201, json={"id": 3, "short_id": "abc1234"}
    )
    assert run("checkout", "n").exit_code == 0
    assert paths.read_json(checkout.job_path(3))["transcript_path"] is None
    assert len(popen_calls) == 1


def test_checkout_retry_picks_newest_failed(
    logged_in: None,
    linked: Callable[[str], None],
    run: Callable[..., Any],
    respx_mock: respx.MockRouter,
    popen_calls: list[tuple[list[str], dict[str, Any]]],
) -> None:
    linked("maths")
    respx_mock.get(f"{API_URL}/projects/maths/sessions").respond(
        200,
        json=[
            {"id": 30, "kind": "checkout", "status": "ready", "note": "c"},
            {"id": 20, "kind": "handoff", "status": "failed", "note": None},
            {"id": 10, "kind": "checkout", "status": "failed", "note": "keep me"},
            {"id": 5, "kind": "checkout", "status": "failed", "note": "older"},
        ],
    )
    patch = respx_mock.patch(f"{API_URL}/sessions/10").respond(200, json={})
    res = run("checkout", "--retry")
    assert res.exit_code == 0, res.output
    assert json.loads(patch.calls[0].request.content) == {"status": "processing", "error": None}
    assert paths.read_json(checkout.job_path(10))["note"] == "keep me"
    assert popen_calls[0][0][-1] == "10"


def test_checkout_retry_none_failed(
    logged_in: None,
    linked: Callable[[str], None],
    run: Callable[..., Any],
    respx_mock: respx.MockRouter,
    popen_calls: list[tuple[list[str], dict[str, Any]]],
) -> None:
    linked("maths")
    respx_mock.get(f"{API_URL}/projects/maths/sessions").respond(200, json=[])
    res = run("checkout", "--retry")
    assert res.exit_code == 1 and "No failed check-out" in res.stderr
    assert not popen_calls


def test_hidden_worker_command(
    job: Path, run: Callable[..., Any], respx_mock: respx.MockRouter
) -> None:
    r = mock_api(respx_mock)
    res = run("_checkout-worker", str(SESSION_ID))
    assert res.exit_code == 0, res.output
    assert bodies(r["session"])[-1]["status"] == "ready"


def test_worker_drops_next_step_task_from_another_project(
    job: Path, respx_mock: respx.MockRouter
) -> None:
    # The fake's next_step points at task #11; this project has no task #11.
    r = mock_api(respx_mock)
    r["tasks_get"].respond(200, json=[t for t in TASKS if t["id"] != 1])
    assert checkout.run_worker(SESSION_ID) is True
    final = bodies(r["session"])[-1]
    assert final["status"] == "ready"
    assert final["next_step"]["task_id"] is None
    assert final["next_step"]["title"].startswith("Re-read example 3.6")


# --- sqr checkout --stdin: the full context -------------------------------------------------------

GOOD = (
    "## Context\nWe study.  Two spaces, trailing space \n\n\n   indentedé → ok\n\n"
    "## User\nStarts from zero.\n\n## Done\nnone\n\n## In progress\nnone\n\n"
    "## Next\n#12: Redo 3.14. Do not hand out exercises yet.\n\n## Files\nnone\n\n"
    "## Open questions\nnone"  # no trailing newline on purpose
)
SESSION = "0b8f2c1e-aaaa-4bbb-8ccc-123456789abc"


@pytest.fixture
def sessions_route(respx_mock: respx.MockRouter, logged_in: None) -> respx.Route:
    respx_mock.get(f"{API_URL}/meta").respond(200, json={"api": 2})  # checked fresh before saving
    return respx_mock.post(f"{API_URL}/projects/maths/sessions").respond(
        201, json={"id": 5, "short_id": "a1b2c3d"}
    )


def test_stdin_saves_byte_for_byte(
    run: Callable[..., Any], linked: Callable[[str], None], sessions_route: respx.Route, home: Path
) -> None:
    linked("maths")
    res = run("checkout", "my note", "--stdin", input=GOOD)
    assert res.exit_code == 0, res.stderr
    body = json.loads(sessions_route.calls[0].request.content)
    assert body["context_md"] == GOOD
    assert body["note"] == "my note" and body["kind"] == "checkout"
    assert body["cwd"] == str(home.resolve()) and body["claude_session_id"] is None
    assert "status" not in body  # the server makes it ready
    assert "a1b2c3d" in res.stdout
    assert "/checkin" in res.stdout and "sqr checkin a1b2c3d --open" in res.stdout
    assert "Note: no" not in res.stdout


def test_stdin_records_session_and_have(
    run: Callable[..., Any],
    linked: Callable[[str], None],
    sessions_route: respx.Route,
    home: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from sqr import claude_session

    linked("maths")
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", SESSION)
    claude_session.record_start(
        SESSION,
        home.resolve(),
        str(home / ".claude" / "x" / f"{SESSION}.jsonl"),
        "maths",
        reset=True,
    )
    # that transcript folder does not match the cwd: start_cwd stays unknown
    assert claude_session.read(SESSION)["start_cwd"] is None
    tp = paths.claude_dir() / "projects" / checkout.encode_cwd(home.resolve()) / f"{SESSION}.jsonl"
    claude_session.record_start(SESSION, home.resolve(), str(tp), "maths", reset=False)
    assert run("checkout", "--stdin", input=GOOD).exit_code == 0
    body = json.loads(sessions_route.calls[0].request.content)
    assert body["claude_session_id"] == SESSION
    assert body["start_cwd"] == str(home.resolve())
    assert claude_session.have(SESSION) == ["a1b2c3d"]


def test_stdin_session_without_record_is_found_by_its_transcript(
    run: Callable[..., Any],
    linked: Callable[[str], None],
    sessions_route: respx.Route,
    home: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from sqr import claude_session

    linked("maths")
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", SESSION)
    # the session was started in the project folder before this version existed
    write_transcript(
        paths.claude_dir() / "projects" / checkout.encode_cwd(home.resolve()) / f"{SESSION}.jsonl",
        [_line("user", "hi")],
    )
    sub = home / "src"
    sub.mkdir()
    monkeypatch.chdir(sub)
    assert run("checkout", "--stdin", input=GOOD).exit_code == 0
    body = json.loads(sessions_route.calls[0].request.content)
    assert body["start_cwd"] == str(home.resolve())
    assert claude_session.read(SESSION)["start_cwd"] == str(home.resolve())


def test_stdin_unknown_transcript_never_stores_a_guess(
    run: Callable[..., Any],
    linked: Callable[[str], None],
    sessions_route: respx.Route,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    linked("maths")
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", SESSION)
    assert run("checkout", "--stdin", input=GOOD).exit_code == 0
    assert json.loads(sessions_route.calls[0].request.content)["start_cwd"] is None


@pytest.mark.parametrize(
    ("text", "missing"),
    [
        (GOOD.replace("#12: Redo 3.14. Do not hand out exercises yet.", ""), ["## Next"]),
        ("## Context\n   \n\n## Next\n#1: x\n", ["## Context"]),
        ("just text without headings", ["## Context", "## Next"]),
        (GOOD.replace("## Next", "## Next steps"), ["## Next"]),
        # headings inside a code fence are not headings
        ("## Context\nx\n\n```\n## Next\n#1: y\n```\n", ["## Next"]),
    ],
)
def test_stdin_requires_context_and_next(
    run: Callable[..., Any],
    linked: Callable[[str], None],
    sessions_route: respx.Route,
    text: str,
    missing: list[str],
) -> None:
    linked("maths")
    res = run("checkout", "--stdin", input=text)
    assert res.exit_code == 1
    assert sessions_route.call_count == 0  # nothing saved
    assert "Nothing saved" in res.stderr
    first = res.stderr.splitlines()[0]  # the second line is a hint that names both
    for heading in ("## Context", "## Next"):
        assert (f"`{heading}`" in first) == (heading in missing)


def test_stdin_empty_is_refused(
    run: Callable[..., Any], linked: Callable[[str], None], sessions_route: respx.Route
) -> None:
    linked("maths")
    res = run("checkout", "--stdin", input="  \n")
    assert res.exit_code == 1 and sessions_route.call_count == 0


def test_stdin_mentions_only_other_missing_sections(
    run: Callable[..., Any], linked: Callable[[str], None], sessions_route: respx.Route
) -> None:
    linked("maths")
    text = "## Context\nThe story.\n\n## Next\n#3: Go.\n"
    res = run("checkout", "--stdin", input=text)
    assert res.exit_code == 0, res.stderr
    assert json.loads(sessions_route.calls[0].request.content)["context_md"] == text
    assert "no ## User, ## Done, ## In progress, ## Files, ## Open questions" in res.stdout


def test_background_checkout_adds_hash_to_have(
    home: Path,
    logged_in: None,
    linked: Callable[[str], None],
    run: Callable[..., Any],
    respx_mock: respx.MockRouter,
    monkeypatch: pytest.MonkeyPatch,
    popen_calls: list[tuple[list[str], dict[str, Any]]],
) -> None:
    from sqr import claude_session

    linked("maths")
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", SESSION)
    tp = write_transcript(
        paths.claude_dir() / "projects" / checkout.encode_cwd(home.resolve()) / f"{SESSION}.jsonl",
        [_line("user", "hi")],
    )
    respx_mock.get(f"{API_URL}/meta").respond(200, json={"api": 2})
    respx_mock.post(f"{API_URL}/projects/maths/sessions").respond(
        201, json={"id": 8, "short_id": "bbbbbbb"}
    )
    res = run("checkout", "note")
    assert res.exit_code == 0, res.output
    assert "bbbbbbb" in res.stdout
    assert claude_session.have(SESSION) == ["bbbbbbb"]
    job = paths.read_json(checkout.job_path(8))
    assert job["claude_session_id"] == SESSION and job["transcript_path"] == str(tp)
    assert len(popen_calls) == 1


def test_checkout_prunes_old_session_files(
    run: Callable[..., Any], linked: Callable[[str], None], sessions_route: respx.Route
) -> None:
    linked("maths")
    folder = paths.claude_sessions_dir()
    folder.mkdir(parents=True)
    old, new = folder / "old.json", folder / "new.json"
    for f in (old, new):
        f.write_text("{}", encoding="utf-8")
    t = time.time() - 61 * 86400
    os.utime(old, (t, t))
    assert run("checkout", "--stdin", input=GOOD).exit_code == 0
    assert not old.exists() and new.exists()


# --- ## For the team (shared projects, optional) --------------------------------------------------

TEAM_CONTEXT = (
    GOOD + "\n\n## For the team\nThe /tasks API now needs `limit`. Jana's client uses it.\n"
)


def test_for_the_team_is_optional_and_never_reported_missing() -> None:
    assert checkout.check_context(GOOD) == ([], [])
    assert checkout.check_context(TEAM_CONTEXT) == ([], [])
    assert "For the team" not in checkout.SECTIONS


def test_stdin_with_for_the_team_is_sent_unchanged(
    run: Callable[..., Any], linked: Callable[[str], None], sessions_route: respx.Route
) -> None:
    linked("maths")
    res = run("checkout", "--stdin", input=TEAM_CONTEXT)
    assert res.exit_code == 0, res.stderr
    assert json.loads(sessions_route.calls[0].request.content)["context_md"] == TEAM_CONTEXT
    assert "no ##" not in res.stdout


def test_checkout_texts_describe_for_the_team() -> None:
    from importlib import resources

    from sqr.agents import texts

    prompt = (resources.files("sqr") / "prompts" / "checkout.md").read_text(encoding="utf-8")
    for text in (
        texts.template("checkout"),
        texts.skill_text("checkout"),
        texts.gemini_command_text("checkout"),
        prompt,
    ):
        assert "## For the team" in text
        assert "path first" in text
