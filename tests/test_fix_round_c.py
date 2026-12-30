"""#42 fix round: Codex's network-off sandbox, `$checkin` spelling, Copilot skills with
COPILOT_HOME, skills never started by the model, per-agent session ids, Windows Codex command,
and the small wording fixes."""

import json
import sys
from collections.abc import Callable
from pathlib import Path

import httpx
import pytest
import respx
import typer
from typer.testing import Result

from sqr import agent_id, api, claude_session, install, paths
from sqr.agents import codex, copilot, files, skills, texts
from sqr.commands import loop
from tests import test_hooks
from tests.conftest import API_URL
from tests.test_agent_hooks import SID, run_hook, start
from tests.test_hooks import Server, point_config

Run = Callable[..., Result]
project = test_hooks.project
serve = test_hooks.serve


# --- 1. Codex's sandbox without network ---


@pytest.mark.usefixtures("logged_in")
@pytest.mark.parametrize(
    ("var", "value", "lead"),
    [
        ("CODEX_SANDBOX_NETWORK_DISABLED", "1", "Codex blocks network access for this command."),
        ("CODEX_SANDBOX", "seatbelt", "If Codex blocks network access for this command:"),
    ],
)
def test_codex_sandbox_connection_error_says_what_to_do(
    respx_mock: respx.MockRouter,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    var: str,
    value: str,
    lead: str,
) -> None:
    monkeypatch.setenv(var, value)
    respx_mock.get(f"{API_URL}/x").mock(side_effect=httpx.ConnectError("blocked"))
    with pytest.raises(typer.Exit):
        api.client().get("/x")
    err = " ".join(capsys.readouterr().err.split())
    assert f"Can't reach the server at {API_URL}." in err
    assert lead in err
    assert "run `sqr install` in a normal terminal" in err
    assert "approve each sqr command when Codex asks" in err
    assert "sandbox_workspace_write" not in err


@pytest.mark.usefixtures("logged_in")
def test_other_connection_errors_are_unchanged(
    respx_mock: respx.MockRouter,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("CODEX_THREAD_ID", "t-12345678")  # Codex, but not its sandbox
    respx_mock.get(f"{API_URL}/x").mock(side_effect=httpx.ConnectError("down"))
    with pytest.raises(typer.Exit):
        api.client().get("/x")
    err = capsys.readouterr().err
    assert "Can't reach the server" in err and "Codex blocks" not in err


def test_hooks_stay_silent_in_codex_sandbox(
    home: Path, project: Path, serve: Callable[..., Server]
) -> None:
    point_config("http://127.0.0.1:9")  # nothing listens here
    proc = run_hook(
        "session-start",
        "codex",
        json.dumps({"session_id": SID, "cwd": str(project), "source": "startup"}),
        home,
        CODEX_SANDBOX_NETWORK_DISABLED="1",
    )
    assert proc.returncode == 0 and proc.stderr == ""
    assert "Codex blocks" not in proc.stdout


# --- 2. spelling ---


@pytest.mark.parametrize(
    ("env", "checkin", "checkout"),
    [
        ({}, "/checkin", "/checkout"),
        ({"CLAUDECODE": "1"}, "/checkin", "/checkout"),
        ({"GEMINI_CLI": "1"}, "/checkin", "/checkout"),
        ({"CODEX_THREAD_ID": "abc"}, "$checkin", "$checkout"),
    ],
)
def test_command_spelling_follows_the_agent(
    monkeypatch: pytest.MonkeyPatch, env: dict[str, str], checkin: str, checkout: str
) -> None:
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    assert agent_id.command("checkin") == checkin
    assert agent_id.command("checkout") == checkout
    assert checkin in loop.PICK_UP.format(cmd=agent_id.command("checkin"), h="abc1234")


@pytest.mark.usefixtures("logged_in")
def test_checkout_without_stdin_names_the_agents_command(
    run: Run, linked: Callable[[str], None], monkeypatch: pytest.MonkeyPatch
) -> None:
    linked("maths")
    monkeypatch.setenv("CODEX_THREAD_ID", "t-12345678")
    r = run("checkout")
    assert r.exit_code == 1
    err = " ".join(r.stderr.split())
    assert "you are in Codex" in err and "Type $checkout" in err
    monkeypatch.delenv("CODEX_THREAD_ID")
    monkeypatch.setenv("GEMINI_CLI", "1")
    err = " ".join(run("checkout").stderr.split())
    assert "you are in Gemini CLI" in err and "Type /checkout" in err


# --- 3 + 4. skills ---


def test_copilot_home_gets_its_own_skills(run: Run, home: Path) -> None:
    own = paths.copilot_home() / "skills"
    assert run("install", "--agent", "copilot").exit_code == 0
    for name in texts.COMMAND_NAMES:
        assert skills.skill_file(name, own).read_text(encoding="utf-8") == texts.skill_text(name)
        assert skills.yaml_file(name, own).exists()
        assert skills.skill_file(name).exists()  # the shared ones too
    assert not copilot.ADAPTER.is_outdated()
    skills.skill_file("checkin", own).write_text("<!-- sqr:managed -->\nold\n", encoding="utf-8")
    assert copilot.ADAPTER.is_outdated()
    assert run("install", "--agent", "copilot").exit_code == 0
    assert not copilot.ADAPTER.is_outdated()
    assert run("uninstall", "--agent", "copilot").exit_code == 0
    assert not own.exists() and not paths.agents_skills_dir().exists()


def test_copilot_default_home_uses_only_the_shared_skills(
    run: Run, home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("COPILOT_HOME")
    assert run("install", "--agent", "copilot").exit_code == 0
    assert skills.skill_file("checkin").exists()
    assert not (home / ".copilot" / "skills").exists()
    assert run("uninstall", "--agent", "copilot").exit_code == 0
    assert not (home / ".copilot" / "skills").exists()


def test_skills_are_never_started_by_the_model(run: Run) -> None:
    assert run("install", "--agent", "codex").exit_code == 0
    for name in texts.COMMAND_NAMES:
        text = skills.skill_file(name).read_text(encoding="utf-8")
        front = dict(ln.split(": ", 1) for ln in text.split("---\n")[1].splitlines())
        assert front["disable-model-invocation"] == "true"
        assert set(front) == {"name", "description", "disable-model-invocation"}
        assert "only when the user types the command" in front["description"]
        policy = skills.yaml_file(name).read_text(encoding="utf-8").splitlines()
        assert policy[-2:] == ["policy:", "  allow_implicit_invocation: false"][-2:] or (
            policy[1:] == ["policy:", "  allow_implicit_invocation: false"]
        )
        assert skills.yaml_file(name).read_text(encoding="utf-8") == skills.OPENAI_YAML
    assert "sqr checkin --md" in skills.skill_file("checkin").read_text(
        encoding="utf-8"
    )  # works in Gemini too


def test_skills_policy_file_is_removed_and_foreign_one_kept(run: Run) -> None:
    assert run("install", "--agent", "codex").exit_code == 0
    policy = skills.yaml_file("checkout")
    policy.write_text(
        "policy:\n  allow_implicit_invocation: true\n", encoding="utf-8"
    )  # not ours any more
    assert run("install", "--agent", "codex").exit_code == 0
    assert "true" in policy.read_text(encoding="utf-8")  # left alone
    policy.unlink()
    assert run("uninstall", "--agent", "codex").exit_code == 0
    assert not skills.skill_file("checkin").parent.exists()
    assert not paths.agents_skills_dir().exists()


# --- 5. session ids per agent ---


def test_session_ids_are_kept_per_agent_in_one_folder(
    home: Path, project: Path, serve: Callable[..., Server], monkeypatch: pytest.MonkeyPatch
) -> None:
    point_config(serve().url)
    gemini_sid = "gem-0000-1111-2222"
    claude_sid = "claude-3333-4444-5555"
    start("gemini", project, home, session_id=gemini_sid)
    proc = run_hook(
        "session-start",
        "claude",
        json.dumps(
            {"session_id": claude_sid, "transcript_path": "/t/c.jsonl", "cwd": str(project)}
        ),
        home,
    )
    assert proc.returncode == 0
    entry = paths.read_json(paths.state_path())[str(project.resolve())]
    assert entry["session_id"] == claude_sid and entry["agent"] == "claude"  # old fields: latest
    assert entry["by_agent"]["gemini"]["session_id"] == gemini_sid
    monkeypatch.chdir(project)
    monkeypatch.setenv("GEMINI_CLI", "1")
    assert claude_session.current_id() == gemini_sid
    assert agent_id.recorded_session_id("gemini") == gemini_sid
    assert agent_id.recorded_session_id("claude") == claude_sid


def test_old_state_without_by_agent_still_reads(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tests.test_agent_id import record_start

    record_start(home, "codex", hours_ago=1, sid="codex-1234567890")
    assert agent_id.recorded_session_id("codex", home) == "codex-1234567890"
    assert agent_id.recorded_session_id("gemini", home) is None


# --- 6. Windows Codex command ---


@pytest.fixture
def windows(monkeypatch: pytest.MonkeyPatch) -> Callable[[str | None], None]:
    monkeypatch.setattr(sys, "platform", "win32")

    def use(exe: str | None) -> None:
        monkeypatch.setattr(install, "sqr_path", lambda: exe)

    return use


def test_codex_command_windows_is_stable_and_current(
    run: Run, windows: Callable[[str | None], None]
) -> None:
    windows("C:\\Program Files\\sqr\\sqr.exe")
    assert run("install", "--agent", "codex").exit_code == 0
    entry = json.loads((paths.codex_home() / "hooks.json").read_text(encoding="utf-8"))["hooks"][
        "SessionEnd"
    ][0]["hooks"][0]
    assert entry["command"] == '"C:/Program Files/sqr/sqr.exe" hook session-end --agent codex'
    assert entry["commandWindows"] == (
        "powershell -NoProfile -Command "
        "\"& 'C:/Program Files/sqr/sqr.exe' hook session-end --agent codex\""
    )
    assert not codex.ADAPTER.is_outdated()
    assert install.parse_hook(entry["command"]) is not None


def test_codex_command_windows_python_fallback_with_space(
    windows: Callable[[str | None], None], monkeypatch: pytest.MonkeyPatch
) -> None:
    windows(None)
    monkeypatch.setattr(sys, "executable", "C:\\Program Files\\Python\\python.exe")
    assert install.codex_windows_command("session-start") == (
        "powershell -NoProfile -Command "
        "\"& 'C:/Program Files/Python/python.exe' -m sqr hook session-start --agent codex\""
    )


# --- 7. nits ---


def test_install_does_not_offer_an_agent_that_is_already_set_up(
    run: Run, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("sqr.agents.base.which", lambda b: f"/bin/{b}")
    assert run("install", "--agent", "codex").exit_code == 0
    monkeypatch.setenv("CLAUDECODE", "1")
    out = " ".join(run("install").stdout.split())
    assert "Codex is here too" not in out
    assert "Gemini CLI is here too. Add it with: sqr install --agent gemini" in out


def test_codex_notes_order_and_no_restart_when_nothing_changed(run: Run) -> None:
    out = " ".join(run("install", "--agent", "codex").stdout.split())
    assert out.index("Restart Codex") < out.index("Then type /hooks")
    assert "Still to do" in out
    again = " ".join(run("install", "--agent", "codex").stdout.split())
    assert "Restart" not in again and "Still to do" not in again


def test_refresh_note_only_for_changed_agents(run: Run) -> None:
    assert run("install", "--agent", "gemini,copilot").exit_code == 0
    r = run("install", "--refresh")
    assert "Restart" not in r.stdout and "Still to do" not in r.stdout


def test_help_texts_are_agent_neutral(run: Run) -> None:
    init = " ".join(run("init", "--help").stdout.split())
    assert "when Claude Code runs it" not in init
    login = " ".join(run("login", "--help").stdout.split())
    assert "Device name for this machine" in login


@pytest.mark.usefixtures("logged_in")
def test_task_show_history_columns_line_up(
    respx_mock: respx.MockRouter, run: Run, linked: Callable[[str], None]
) -> None:
    from tests.test_tasks_cmd import _task, _tasks

    linked("maths")
    _tasks(respx_mock)
    names = ["copilot@qa-laptop", "codex@qa-laptop-with-a-long-name"]
    events = [
        {
            "id": 30 + i,
            "task_id": 12,
            "agent_id": 2,
            "agent_name": n,
            "kind": "move",
            "before_json": {"column": "todo", "position": 0},
            "after_json": {"column": "done", "position": 0},
            "undone_at": None,
            "created_at": "2026-03-12T14:05:00+00:00",
        }
        for i, n in enumerate(names)
    ]
    respx_mock.get(f"{API_URL}/tasks/120").mock(
        return_value=httpx.Response(200, json=_task(events=events))
    )
    r = run("task", "show", "12")
    lines = [ln for ln in r.stdout.splitlines() if "@qa-laptop" in ln]
    assert len(lines) == 2
    assert lines[0].index("todo") == lines[1].index("todo")


@pytest.mark.parametrize("has_newline", [True, False])
def test_uninstall_restores_a_rules_file_exactly(run: Run, home: Path, has_newline: bool) -> None:
    rules = paths.gemini_dir() / "GEMINI.md"
    rules.parent.mkdir(parents=True)
    original = b"my rules" + (b"\n" if has_newline else b"")
    rules.write_bytes(original)
    assert run("install", "--agent", "gemini").exit_code == 0
    assert files.has_block(rules)
    assert run("install", "--agent", "gemini").exit_code == 0  # idempotent
    assert run("uninstall", "--agent", "gemini").exit_code == 0
    assert rules.read_bytes() == original
    assert not (paths.gemini_dir() / "commands").exists()


def test_uninstall_keeps_commands_folder_with_user_files(run: Run) -> None:
    assert run("install", "--agent", "gemini").exit_code == 0
    mine = paths.gemini_dir() / "commands" / "mine.toml"
    mine.write_text('prompt = "x"\n', encoding="utf-8")
    assert run("uninstall", "--agent", "gemini").exit_code == 0
    assert mine.exists()
