"""The hooks of Codex, Gemini CLI and Copilot CLI: stdin per agent, output per agent, the hard
rules (never raise, exit 0, silent in unlinked folders, SQR_HEADLESS, no network at session end)."""

import json
import os
import stat
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

import pytest
from typer.testing import Result

from sqr import agents, claude_session, install, paths
from tests import test_hooks
from tests.test_hooks import BRIEF, Server, point_config

# Fixtures of test_hooks, registered for this module too.
project = test_hooks.project
serve = test_hooks.serve

Run = Callable[..., Result]
SID = "5b0c1a9e-1d2e-4f30-8a55-0123456789ab"
FAKE_AGENT = Path(__file__).parent / "fake_agents" / "agent.py"

# Recorded sample payloads, per the findings (v023/agents-verified).
SAMPLES = {
    "codex": {
        "session_id": SID,
        "transcript_path": None,
        "cwd": "{cwd}",
        "source": "startup",
        "hook_event_name": "SessionStart",
        "model": "gpt-5",
    },
    "gemini": {
        "session_id": SID,
        "transcript_path": "",
        "cwd": "{cwd}",
        "hook_event_name": "SessionStart",
        "timestamp": "2026-12-23T10:00:00.000Z",
        "source": "startup",
    },
    "copilot": {
        "sessionId": SID,
        "timestamp": 1766484000000,
        "cwd": "{cwd}",
        "source": "new",
    },
}
AGENTS = tuple(SAMPLES)


def sample(kind: str, cwd: Path, **extra: object) -> str:
    data = {k: (str(cwd) if v == "{cwd}" else v) for k, v in SAMPLES[kind].items()}
    data.update(extra)
    return json.dumps(data)


def sqr_on_path() -> str:
    """PATH with the (patched) sqr first: a hook process finds the same sqr that install wrote,
    so it does not report its install as outdated."""
    exe = install.sqr_path()
    return os.pathsep.join([str(Path(exe).parent), os.environ.get("PATH", "")]) if exe else ""


def run_hook(
    name: str, kind: str, stdin: str, home: Path, **env: str
) -> subprocess.CompletedProcess[str]:
    full = {**os.environ, "PATH": sqr_on_path(), **env}
    for var in ("SQR_HEADLESS", "CLAUDE_CODE_SESSION_ID", "CLAUDE_ENV_FILE", "CLAUDECODE"):
        if var not in env:
            full.pop(var, None)
    return subprocess.run(
        [sys.executable, "-m", "sqr", "hook", name, "--agent", kind],
        input=stdin,
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=full,
        cwd=home,
        timeout=20,
    )


# --- stdin normalisation ---


@pytest.mark.parametrize("kind", AGENTS)
def test_normalize_sample_payloads(kind: str, tmp_path: Path) -> None:
    adapter = agents.get(kind)
    assert adapter is not None
    out = adapter.normalize(json.loads(sample(kind, tmp_path)))
    assert out["session_id"] == SID
    assert out["transcript_path"] is None  # null and "" both mean: not recorded yet
    assert out["source"] == "startup"  # Copilot's `new` too
    assert out["cwd"] == str(tmp_path)


def test_normalize_keeps_a_real_transcript_and_other_sources() -> None:
    codex = agents.get("codex")
    assert codex is not None
    out = codex.normalize({"session_id": "x", "transcript_path": "/t/a.jsonl", "source": "resume"})
    assert out["transcript_path"] == "/t/a.jsonl" and out["source"] == "resume"
    copilot = agents.get("copilot")
    assert copilot is not None
    out = copilot.normalize({"sessionId": "x", "transcriptPath": "/t/b", "source": "resume"})
    assert out["session_id"] == "x" and out["transcript_path"] == "/t/b"


# --- output per agent ---


def start(
    kind: str, project: Path, home: Path, **extra: object
) -> subprocess.CompletedProcess[str]:
    return run_hook("session-start", kind, sample(kind, project, **extra), home)


@pytest.mark.parametrize("kind", ["codex", "gemini"])
def test_codex_and_gemini_print_one_json_object(
    kind: str, home: Path, project: Path, serve: Callable[..., Server]
) -> None:
    server = serve(title="maths: Linear algebra")
    point_config(server.url)
    proc = start(kind, project, home)
    assert proc.returncode == 0 and proc.stderr == ""
    doc = json.loads(proc.stdout)  # exactly one object, nothing else on stdout
    assert doc == {
        "hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": BRIEF}
    }
    assert proc.stdout.count("\n") == 1


def test_copilot_prints_top_level_additional_context(
    home: Path, project: Path, serve: Callable[..., Server]
) -> None:
    point_config(serve(title="t").url)
    proc = start("copilot", project, home)
    assert proc.returncode == 0
    assert json.loads(proc.stdout) == {"additionalContext": BRIEF}


def test_claude_with_the_agent_flag_is_unchanged(
    home: Path, project: Path, serve: Callable[..., Server]
) -> None:
    point_config(serve().url)
    proc = run_hook(
        "session-start",
        "claude",
        json.dumps({"session_id": "s1", "transcript_path": "/t/s1.jsonl", "cwd": str(project)}),
        home,
    )
    assert proc.stdout == BRIEF


@pytest.mark.parametrize("kind", AGENTS)
def test_the_whole_brief_comes_in_one_output(
    kind: str, home: Path, project: Path, serve: Callable[..., Server]
) -> None:
    long = "# maths\n\n" + "".join(f"- line {i} " + "x" * 90 + "\n" for i in range(400))
    assert len(long) > 30000
    point_config(serve(brief=long).url)
    proc = start(kind, project, home)
    doc = json.loads(proc.stdout)
    text = (
        doc["additionalContext"]
        if kind == "copilot"
        else doc["hookSpecificOutput"]["additionalContext"]
    )
    assert text == long  # no 4-part split, no cut


@pytest.mark.parametrize("name", ["session-start-2", "pre-compact", "user-prompt-submit", "bogus"])
@pytest.mark.parametrize("kind", AGENTS)
def test_claude_only_hooks_do_nothing_for_other_agents(
    kind: str, name: str, home: Path, project: Path, serve: Callable[..., Server]
) -> None:
    server = serve()
    point_config(server.url)
    proc = run_hook(name, kind, sample(kind, project, prompt="/checkin"), home)
    assert (proc.returncode, proc.stdout, proc.stderr) == (0, "", "")
    assert server.hits == []


def test_unknown_agent_does_nothing(
    home: Path, project: Path, serve: Callable[..., Server]
) -> None:
    server = serve()
    point_config(server.url)
    proc = run_hook("session-start", "emacs", sample("codex", project), home)
    assert (proc.returncode, proc.stdout, proc.stderr) == (0, "", "")
    assert server.hits == []


# --- the hard rules ---


@pytest.mark.parametrize("name", ["session-start", "session-end"])
@pytest.mark.parametrize("kind", AGENTS)
def test_unlinked_folder_is_silent(
    kind: str, name: str, home: Path, serve: Callable[..., Server]
) -> None:
    server = serve()
    point_config(server.url)
    plain = home / "plain"
    plain.mkdir()
    proc = run_hook(name, kind, sample(kind, plain), home)
    assert (proc.returncode, proc.stdout, proc.stderr) == (0, "", "")
    assert server.hits == [] and not paths.state_path().exists()


@pytest.mark.parametrize("kind", AGENTS)
def test_headless_is_a_no_op(
    kind: str, home: Path, project: Path, serve: Callable[..., Server]
) -> None:
    server = serve()
    point_config(server.url)
    proc = run_hook("session-start", kind, sample(kind, project), home, SQR_HEADLESS="1")
    assert (proc.returncode, proc.stdout, proc.stderr) == (0, "", "")
    assert server.hits == [] and not paths.state_path().exists()


JUNK = [
    "",
    "not json",
    "[1, 2]",
    "null",
    '{"cwd": 5}',
    '{"session_id": {"a": 1}, "cwd": null}',
    "\x00\xff",
]


@pytest.mark.parametrize("junk", JUNK)
@pytest.mark.parametrize("name", ["session-start", "session-end"])
@pytest.mark.parametrize("kind", AGENTS)
def test_junk_stdin_never_breaks_the_session(
    kind: str, name: str, junk: str, home: Path, project: Path
) -> None:
    point_config("http://127.0.0.1:1")
    proc = run_hook(name, kind, junk, project)  # cwd = the linked folder, payload has none
    assert proc.returncode == 0
    assert proc.stderr == ""
    if proc.stdout:  # cached or no brief: still one JSON object when there is output
        json.loads(proc.stdout)


@pytest.mark.parametrize("kind", AGENTS)
def test_server_down_prints_the_cached_brief_as_json(kind: str, home: Path, project: Path) -> None:
    point_config("http://127.0.0.1:1")
    paths.cache_dir().mkdir(parents=True)
    (paths.cache_dir() / "maths.md").write_text(BRIEF, encoding="utf-8")
    proc = start(kind, project, home)
    assert proc.returncode == 0
    doc = json.loads(proc.stdout)
    text = (
        doc["additionalContext"]
        if kind == "copilot"
        else doc["hookSpecificOutput"]["additionalContext"]
    )
    assert "cached brief" in text and BRIEF in text


@pytest.mark.parametrize("kind", AGENTS)
def test_session_end_makes_no_network_call_and_records(
    kind: str, home: Path, project: Path, serve: Callable[..., Server]
) -> None:
    server = serve()
    point_config(server.url)
    proc = run_hook("session-end", kind, sample(kind, project, hook_event_name="SessionEnd"), home)
    assert (proc.returncode, proc.stdout) == (0, "")
    assert server.hits == []
    entry = paths.read_json(paths.state_path())[str(project.resolve())]
    assert entry["ended_at"] and entry["agent"] == kind and entry["session_id"] == SID


@pytest.mark.parametrize("kind", AGENTS)
def test_start_records_the_agent_session_and_asks_with_the_agent_header(
    kind: str, home: Path, project: Path, serve: Callable[..., Server]
) -> None:
    server = serve()
    point_config(server.url)
    start(kind, project, home)
    assert server.agents == [kind]
    entry = paths.read_json(paths.state_path())[str(project.resolve())]
    assert (
        entry["agent"] == kind and entry["session_id"] == SID and entry["transcript_path"] is None
    )
    record = claude_session.read(SID)
    assert record["agent"] == kind and record["project"] == "maths"
    assert record["start_cwd"] == str(project)  # these agents do not name folders like Claude
    assert record["have"] == []


def test_resume_keeps_what_the_session_has(
    home: Path, project: Path, serve: Callable[..., Server]
) -> None:
    point_config(serve().url)
    start("codex", project, home)
    claude_session.add_have(SID, ["abc1234"])
    start("codex", project, home, source="resume")
    assert claude_session.have(SID) == ["abc1234"]
    start("codex", project, home, source="clear")
    assert claude_session.have(SID) == []


def test_the_hook_does_not_name_the_chat_for_other_agents(
    home: Path, project: Path, serve: Callable[..., Server]
) -> None:
    point_config(serve(title="maths: Linear algebra").url)
    out = start("gemini", project, home).stdout
    assert "sessionTitle" not in out


# --- the outdated hint is per agent ---


def test_outdated_hint_is_for_the_agents_own_install(
    run: Run,
    home: Path,
    project: Path,
    serve: Callable[..., Server],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    point_config(serve().url)
    run("install", "--agent", "codex")
    run("install", "--agent", "gemini")
    # Break Gemini's install only.
    (paths.gemini_dir() / "commands" / "checkin.toml").unlink()
    codex_out = json.loads(start("codex", project, home).stdout)
    gemini_out = json.loads(start("gemini", project, home).stdout)
    assert "outdated" not in codex_out["hookSpecificOutput"]["additionalContext"]
    assert "run `sqr update`" in gemini_out["hookSpecificOutput"]["additionalContext"]


def test_typer_entry_accepts_agent(run: Run, home: Path, project: Path) -> None:
    r = run("hook", "session-end", "--agent", "codex", input=sample("codex", project))
    assert r.exit_code == 0
    assert paths.read_json(paths.state_path())[str(project.resolve())]["agent"] == "codex"


# --- end to end with fake agent binaries ---


@pytest.fixture
def real_sqr(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A real, runnable `sqr` (a script that starts this checkout) for the hook commands."""
    exe = tmp_path / "realbin" / "sqr"
    exe.parent.mkdir()
    exe.write_text(f'#!/bin/sh\nexec "{sys.executable}" -m sqr "$@"\n', encoding="utf-8")
    exe.chmod(exe.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setattr(install, "sqr_path", lambda: str(exe))
    return exe


def fake_agent(kind: str, event: str, cwd: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(FAKE_AGENT), kind, event, str(cwd)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env={
            **{k: v for k, v in os.environ.items() if k != "SQR_HEADLESS"},
            "PATH": sqr_on_path(),
        },
        timeout=30,
    )


@pytest.mark.skipif(sys.platform == "win32", reason="the fake agent runs the hook through sh")
@pytest.mark.parametrize("kind", AGENTS)
def test_end_to_end_with_a_fake_agent(
    kind: str,
    run: Run,
    home: Path,
    project: Path,
    serve: Callable[..., Server],
    real_sqr: Path,
) -> None:
    server = serve()
    point_config(server.url)
    assert run("install", "--agent", kind).exit_code == 0
    assert server.agents == [kind]  # install announced the agent once, so the server lists it
    server.agents.clear()
    server.hits.clear()
    started = fake_agent(kind, "start", project)
    assert started.returncode == 0, started.stderr
    doc = json.loads(started.stdout)
    text = (
        doc["additionalContext"]
        if kind == "copilot"
        else doc["hookSpecificOutput"]["additionalContext"]
    )
    assert text == BRIEF
    assert server.agents == [kind]
    ended = fake_agent(kind, "end", project)
    assert (ended.returncode, ended.stdout) == (0, "")
    state = paths.read_json(paths.state_path())[str(project.resolve())]
    assert state["agent"] == kind and state["ended_at"]
    assert len(server.hits) == 1  # the session end made no call
