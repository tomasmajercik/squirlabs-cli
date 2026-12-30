"""#97: activity recording and reporting. Everything runs with a temp HOME / XDG_CONFIG_HOME."""

import json
import socket
import sys
import time
from pathlib import Path

import httpx
import pytest
import typer

from sqr import activity, config, entry, hooks, paths
from tests.conftest import API_URL


def _lines() -> list[dict]:
    p = activity.activity_path()
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines()] if p.exists() else []


def test_record_line_shape_and_mode() -> None:
    activity.record("cli", "cmd:task.mv", False, "exit1")
    (line,) = _lines()
    assert line["source"] == "cli" and line["action"] == "cmd:task.mv" and line["ok"] is False
    assert line["error_code"] == "exit1" and line["client_version"] and line["os"]
    assert set(line) == {"at", "source", "action", "ok", "error_code", "client_version", "os"}
    if sys.platform != "win32":  # Windows has no 600 mode
        assert oct(activity.activity_path().stat().st_mode & 0o777) == "0o600"


def test_error_code_is_sanitised() -> None:
    activity.record("cli", "cmd:x", False, "/Users/me/secret file!")
    assert _lines()[0]["error_code"] == "Usersmesecretfile"


def test_cap_500_lines_drops_oldest() -> None:
    for i in range(700):
        activity.record("cli", f"cmd:n{i}", True)
    lines = _lines()
    assert len(lines) <= 700
    # force the trim check regardless of size heuristics
    activity._trim(activity.activity_path())
    lines = _lines()
    assert (
        len(lines) == 500 and lines[-1]["action"] == "cmd:n699" and lines[0]["action"] == "cmd:n200"
    )


def test_headless_records_and_sends_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SQR_HEADLESS", "1")
    activity.record("cli", "cmd:x", True)
    assert not activity.activity_path().exists()
    assert activity.flush_if_due() is False
    assert hooks.run_hook("session-start") == 0
    assert not activity.activity_path().exists()


def test_record_never_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(activity.os, "open", lambda *a, **k: (_ for _ in ()).throw(OSError("x")))
    activity.record("cli", "cmd:x", True)


def test_record_is_fast() -> None:
    activity.record("cli", "cmd:warm", True)
    t = time.perf_counter()
    for _ in range(20):
        activity.record("hook", "hook:session-start", False, "X")
    assert (time.perf_counter() - t) / 20 < 0.005


def test_command_path_uses_names_only() -> None:
    import typer.main

    from sqr.main import app

    group = typer.main.get_command(app)
    assert activity.command_path(["task", "mv", "3", "secret title"], group) == "task.mv"
    assert activity.command_path(["--env", "local", "checkin"], group) == "checkin"
    assert activity.command_path(["--as-me", "context"], group) == "context"
    assert activity.command_path([], group) == "overview"
    assert activity.command_path(["--version"], group) == "version"
    assert activity.command_path(["nonsense", "words"], group) == "unknown"
    assert activity.command_path(["--help"], group) == "help"
    assert activity.command_path(["task", "--help"], group) == "task.help"


def _app(code: int | None = None, raise_exc: Exception | None = None) -> typer.Typer:
    a = typer.Typer()

    @a.command("hello")
    def hello() -> None:
        typer.echo("hi there")
        if raise_exc:
            raise raise_exc
        if code:
            raise typer.Exit(code)

    @a.command("other")
    def other() -> None: ...

    return a


def test_run_app_records_and_keeps_output_and_exit(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(sys, "argv", ["sqr", "hello"])
    with pytest.raises(SystemExit) as e:
        activity.run_app(_app(code=3), ["hello"])
    assert e.value.code == 3
    assert "hi there" in capsys.readouterr().out
    (line,) = _lines()
    assert line["action"] == "cmd:hello" and line["ok"] is False and line["error_code"] == "exit3"


def test_run_app_ok_and_exception_class(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "argv", ["sqr", "hello"])
    with pytest.raises(SystemExit) as e:
        activity.run_app(_app(), ["hello"])
    assert e.value.code == 0
    assert _lines()[-1]["ok"] is True

    a = _app(raise_exc=ValueError("secret"))
    a.pretty_exceptions_enable = False  # type: ignore[attr-defined]
    with pytest.raises(ValueError):
        activity.run_app(a, ["hello"])
    assert _lines()[-1]["error_code"] == "ValueError"
    assert "secret" not in activity.activity_path().read_text(encoding="utf-8")


def test_internal_workers_not_recorded(monkeypatch: pytest.MonkeyPatch) -> None:
    a = typer.Typer()

    @a.command("_checkout-worker")
    def w() -> None: ...

    @a.command("x")
    def x() -> None: ...

    monkeypatch.setattr(sys, "argv", ["sqr", "_checkout-worker"])
    with pytest.raises(SystemExit):
        activity.run_app(a, ["_checkout-worker"])
    assert not activity.activity_path().exists()


def test_entry_run_uses_wrapper(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "argv", ["sqr", "--version"])
    with pytest.raises(SystemExit) as e:
        entry.run()
    assert e.value.code == 0
    assert _lines()[-1]["action"] == "cmd:version"


@pytest.mark.usefixtures("logged_in")
def test_flush_success_truncates_sent_lines(respx_mock) -> None:
    route = respx_mock.post(f"{API_URL}/activity").respond(200, json={"accepted": 2})
    activity.record("cli", "cmd:a", True)
    activity.record("cli", "cmd:b", True)
    assert activity.flush_if_due() is True
    req = route.calls.last.request
    assert req.headers["authorization"] == "Bearer agent-token"
    assert req.headers["x-sqr-client"].startswith("cli/")
    body = json.loads(req.content)
    assert [e["action"] for e in body["events"]] == ["cmd:a", "cmd:b"]
    assert _lines() == []
    # not due again right away (fewer than 20 lines, flushed just now)
    activity.record("cli", "cmd:c", True)
    assert activity.flush_if_due() is False
    assert len(route.calls) == 1


@pytest.mark.usefixtures("logged_in")
def test_flush_failure_keeps_lines_and_backs_off(respx_mock) -> None:
    route = respx_mock.post(f"{API_URL}/activity").mock(side_effect=httpx.ConnectError("down"))
    activity.record("cli", "cmd:a", True)
    assert activity.flush_if_due() is False
    assert len(_lines()) == 1
    assert activity.flush_if_due() is False  # backs off, no second attempt
    assert len(route.calls) == 1


@pytest.mark.usefixtures("logged_in")
def test_flush_server_error_keeps_lines(respx_mock) -> None:
    respx_mock.post(f"{API_URL}/activity").respond(500)
    activity.record("cli", "cmd:a", True)
    assert activity.flush_if_due() is False
    assert len(_lines()) == 1


@pytest.mark.usefixtures("logged_in")
def test_flush_threshold_20_lines(respx_mock) -> None:
    route = respx_mock.post(f"{API_URL}/activity").respond(200, json={"accepted": 20})
    paths.write_json(activity._state_path(), {"last_flush": time.time()})
    for i in range(19):
        activity.record("cli", f"cmd:n{i}", True)
    assert activity.flush_if_due() is False
    activity.record("cli", "cmd:n19", True)
    assert activity.flush_if_due() is True
    assert len(route.calls) == 1


def test_flush_without_token_sends_nothing(respx_mock) -> None:
    config.save_config({"active_env": "local", "profiles": {"local": {"api_url": API_URL}}})
    route = respx_mock.post(f"{API_URL}/activity").respond(200, json={"accepted": 1})
    activity.record("cli", "cmd:a", True)
    assert activity.flush_if_due() is False
    assert not route.called


@pytest.mark.usefixtures("logged_in")
def test_hook_path_never_opens_a_socket(
    monkeypatch: pytest.MonkeyPatch, linked, home: Path
) -> None:
    """A failing hook records a line; no network call is made for reporting."""
    linked("proj")

    def no_net(*a, **k):
        raise AssertionError("socket used")

    posts: list[str] = []
    monkeypatch.setattr(httpx, "post", lambda *a, **k: posts.append("post"))
    monkeypatch.setattr(socket, "create_connection", no_net)
    monkeypatch.setattr(socket.socket, "connect", no_net)
    # the brief fetch fails (patched to raise inside the hook's own thread guard)
    monkeypatch.setattr(hooks, "_fetch_brief", lambda slug: (_ for _ in ()).throw(OSError("x")))
    monkeypatch.setattr(sys, "stdin", __import__("io").StringIO(json.dumps({"cwd": str(home)})))
    assert hooks.run_hook("session-start") == 0
    assert posts == []
    line = _lines()[-1]
    assert line["source"] == "hook" and line["action"] == "hook:session-start"
    assert line["ok"] is False and line["error_code"] == "fetch_failed"


def test_hook_exception_is_recorded_and_swallowed(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(_payload):
        raise RuntimeError("secret")

    monkeypatch.setitem(hooks._HOOKS, "session-end", boom)
    monkeypatch.setattr(sys, "stdin", __import__("io").StringIO("{}"))
    assert hooks.run_hook("session-end") == 0
    (line,) = _lines()
    assert line["action"] == "hook:session-end" and line["error_code"] == "RuntimeError"
    assert "secret" not in activity.activity_path().read_text(encoding="utf-8")


def test_api_sends_client_header(respx_mock, logged_in) -> None:
    from sqr import api

    route = respx_mock.get(f"{API_URL}/spaces").respond(200, json=[])
    api.client().get("/spaces")
    assert route.calls.last.request.headers["x-sqr-client"] == activity.client_header()
    assert activity.client_header().split("/")[0] == "cli"
