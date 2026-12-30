"""Who is calling sqr: detection order, the 12-hour fallback, session ids, X-Sqr-Agent."""

from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
import respx

from sqr import agent_id, claude_session, config, paths
from tests.conftest import AGENT_TOKEN, API_URL


def record_start(folder: Path, agent: str, hours_ago: float, sid: str = "s-1234567890") -> None:
    state = paths.read_json(paths.state_path())
    when = datetime.now(UTC) - timedelta(hours=hours_ago)
    state[str(folder.resolve())] = {
        "agent": agent,
        "session_id": sid,
        "started_at": when.isoformat(timespec="seconds"),
    }
    paths.write_json(paths.state_path(), state)


@pytest.mark.parametrize(
    ("env", "expected"),
    [
        ({}, "unknown"),
        ({"CLAUDECODE": "1"}, "claude"),
        ({"COPILOT_CLI": "1"}, "copilot"),
        ({"GEMINI_CLI": "1"}, "gemini"),
        ({"CODEX_THREAD_ID": "abc"}, "codex"),
        ({"CODEX_SANDBOX": "seatbelt"}, "codex"),
        ({"CODEX_SANDBOX_NETWORK_DISABLED": "1"}, "codex"),
        # The variables of the agent nearest to the shell win: Codex started from Claude Code.
        ({"CLAUDECODE": "1", "CODEX_THREAD_ID": "abc"}, "codex"),
        ({"CODEX_THREAD_ID": "abc", "GEMINI_CLI": "1"}, "gemini"),
        ({"GEMINI_CLI": "1", "COPILOT_CLI": "1"}, "copilot"),
        ({"CLAUDECODE": "0"}, "unknown"),
    ],
)
def test_detect_from_env(
    env: dict[str, str], expected: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    assert agent_id.detect() == expected


def test_sqr_agent_overrides_and_ignores_junk(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CLAUDECODE", "1")
    monkeypatch.setenv("SQR_AGENT", "gemini")
    assert agent_id.detect() == "gemini"
    monkeypatch.setenv("SQR_AGENT", "emacs")
    assert agent_id.detect() == "claude"


def test_recent_session_start_is_the_fallback(home: Path) -> None:
    record_start(home, "codex", hours_ago=1)
    assert agent_id.detect() == "codex"
    sub = home / "a" / "b"
    sub.mkdir(parents=True)
    assert agent_id.detect(sub) == "codex"  # a parent folder counts


def test_old_session_start_is_forgotten(home: Path) -> None:
    record_start(home, "codex", hours_ago=13)
    assert agent_id.detect() == "unknown"


def test_env_beats_the_fallback(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    record_start(home, "codex", hours_ago=1)
    monkeypatch.setenv("CLAUDECODE", "1")
    assert agent_id.detect() == "claude"


def test_login_kind_is_unknown_for_a_plain_terminal(monkeypatch: pytest.MonkeyPatch) -> None:
    assert agent_id.header_kind() == "unknown"
    assert agent_id.login_kind() == "unknown"
    monkeypatch.setenv("COPILOT_CLI", "1")
    assert agent_id.login_kind() == "copilot"


def test_detect_never_raises_on_a_broken_state_file(home: Path) -> None:
    paths.state_path().parent.mkdir(parents=True, exist_ok=True)
    paths.state_path().write_text("{not json", encoding="utf-8")
    assert agent_id.detect() == "unknown"


# --- session ids ---


def test_session_id_codex_and_copilot_from_their_shell(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CODEX_THREAD_ID", "0197a1b2-c3d4-7e5f-8a6b-7c8d9e0f1a2b")
    assert claude_session.current_id() == "0197a1b2-c3d4-7e5f-8a6b-7c8d9e0f1a2b"
    monkeypatch.delenv("CODEX_THREAD_ID")
    monkeypatch.setenv("COPILOT_CLI", "1")
    monkeypatch.setenv("COPILOT_AGENT_SESSION_ID", "c0p11074-0000-4000-8000-000000000001")
    assert claude_session.current_id() == "c0p11074-0000-4000-8000-000000000001"


def test_session_id_explicit_wins(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CODEX_THREAD_ID", "0197a1b2-c3d4-7e5f-8a6b-7c8d9e0f1a2b")
    assert claude_session.current_id("explicit-123456") == "explicit-123456"


def test_session_id_claude_unchanged(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CLAUDECODE", "1")
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "claude-session-1")
    assert claude_session.current_id() == "claude-session-1"


def test_gemini_session_id_comes_from_the_recorded_start(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    record_start(home, "gemini", hours_ago=0.1, sid="gemini-sess-0001")
    monkeypatch.setenv("GEMINI_CLI", "1")
    assert claude_session.current_id() == "gemini-sess-0001"


def test_no_recorded_start_means_no_session_id(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GEMINI_CLI", "1")
    assert claude_session.current_id() is None


def test_recorded_start_of_another_agent_is_not_used(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    record_start(home, "codex", hours_ago=0.1, sid="codex-sess-0001")
    monkeypatch.setenv("GEMINI_CLI", "1")
    assert claude_session.current_id() is None


# --- X-Sqr-Agent on requests ---


@pytest.mark.usefixtures("logged_in")
@pytest.mark.parametrize(
    ("env", "expected"),
    [({}, "unknown"), ({"CODEX_THREAD_ID": "x"}, "codex"), ({"CLAUDECODE": "1"}, "claude")],
)
def test_every_request_sends_the_agent(
    respx_mock: respx.MockRouter,
    run,  # noqa: ANN001
    monkeypatch: pytest.MonkeyPatch,
    env: dict[str, str],
    expected: str,
) -> None:
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    route = respx_mock.get(f"{API_URL}/spaces").mock(return_value=httpx.Response(200, json=[]))
    run("--as-me", "space", "list")
    assert route.called
    assert route.calls.last.request.headers["X-Sqr-Agent"] == expected
    assert route.calls.last.request.headers["Authorization"] in (
        f"Bearer {AGENT_TOKEN}",
        "Bearer owner-token",
    )


def test_login_start_sends_unknown_from_a_plain_terminal(
    respx_mock: respx.MockRouter,
    run,  # noqa: ANN001
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("SQR_NO_BROWSER", "1")
    config.save_config({"active_env": "qa", "profiles": {"qa": {"api_url": API_URL}}})
    respx_mock.get(f"{API_URL}/meta").mock(
        return_value=httpx.Response(200, json={"auth": "accounts", "api": 2})
    )
    start = respx_mock.post(f"{API_URL}/device/start").mock(
        return_value=httpx.Response(500, json={"detail": "stop here"})
    )
    run("login")
    assert start.called
    assert start.calls.last.request.headers["X-Sqr-Agent"] == "unknown"
