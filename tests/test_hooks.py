"""Hooks, exercised the way Claude Code does: JSON on stdin of `sqr hook <name>`."""

import json
import os
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

from sqr import config, paths

BRIEF = "# maths\n\n## Top goal\nPass the final\n\n## Active sub-goal\nLinear algebra\n"


class Server:
    def __init__(self, delay: float = 0.0, title: str | None = None) -> None:
        self.delay = delay
        self.title = title
        self.hits: list[str] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                outer.hits.append(self.path)
                time.sleep(outer.delay)
                body = BRIEF.encode()
                try:
                    self.send_response(200)
                    self.send_header("Content-Type", "text/markdown")
                    if outer.title is not None:
                        self.send_header("X-Sqr-Session-Title", outer.title)
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                except OSError:
                    pass

            def log_message(self, *args: object) -> None:
                pass

        self.httpd = HTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.httpd.server_port}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()


@pytest.fixture
def serve() -> Iterator[Callable[..., Server]]:
    servers: list[Server] = []

    def _serve(delay: float = 0.0, title: str | None = None) -> Server:
        s = Server(delay, title)
        servers.append(s)
        return s

    yield _serve
    for s in servers:
        s.close()


def point_config(url: str) -> None:
    config.save_config({"active_env": "local", "profiles": {"local": {"api_url": url}}})
    config.set_profile_credentials("local", agent_name="laptop", agent_token="tok")


def hook(
    name: str, stdin: str, home: Path, **env: str
) -> tuple[subprocess.CompletedProcess, float]:
    full = {**os.environ, "HOME": str(home), "XDG_CONFIG_HOME": str(home / ".config")}
    full.pop("SQR_HEADLESS", None)
    full.update(env)
    start = time.monotonic()
    proc = subprocess.run(
        [sys.executable, "-m", "sqr", "hook", name],
        input=stdin,
        capture_output=True,
        text=True,
        env=full,
        cwd=home,
        timeout=20,
    )
    return proc, time.monotonic() - start


def payload(cwd: Path, **extra: str) -> str:
    data = {
        "session_id": "s1",
        "transcript_path": "/t/s1.jsonl",
        "cwd": str(cwd),
        "hook_event_name": "x",
        **extra,
    }
    return json.dumps(data)


@pytest.fixture
def project(home: Path) -> Path:
    folder = home / "maths"
    folder.mkdir()
    (folder / ".sqr").write_text('project = "maths"\n')
    return folder


def state() -> dict:
    return paths.read_json(paths.state_path())


def test_session_start_prints_brief_and_caches(
    home: Path, project: Path, serve: Callable[..., Server]
) -> None:
    server = serve()
    point_config(server.url)
    proc, _ = hook("session-start", payload(project), home)
    assert proc.returncode == 0
    assert proc.stdout == BRIEF
    assert server.hits == ["/projects/maths/context"]
    assert (paths.cache_dir() / "maths.md").read_text() == BRIEF
    entry = state()[str(project.resolve())]
    assert entry["transcript_path"] == "/t/s1.jsonl" and entry["started_at"]


def test_session_start_keeps_ended_at(home: Path, project: Path) -> None:
    paths.write_json(
        paths.state_path(), {str(project.resolve()): {"ended_at": "2026-01-01T00:00:00+00:00"}}
    )
    hook("session-start", payload(project), home)
    assert state()[str(project.resolve())]["ended_at"] == "2026-01-01T00:00:00+00:00"


def test_server_down_uses_cache(home: Path, project: Path) -> None:
    point_config("http://127.0.0.1:1")
    paths.cache_dir().mkdir(parents=True)
    (paths.cache_dir() / "maths.md").write_text(BRIEF)
    proc, _ = hook("session-start", payload(project), home)
    assert proc.returncode == 0
    first, _, rest = proc.stdout.partition("\n")
    assert first.startswith("(sqr: server unreachable, showing the cached brief from ")
    assert rest == BRIEF


def test_server_down_no_cache(home: Path, project: Path) -> None:
    point_config("http://127.0.0.1:1")
    proc, _ = hook("session-start", payload(project), home)
    assert (proc.returncode, proc.stdout) == (0, "")


def test_no_profile_credentials_falls_back_silently(home: Path, project: Path) -> None:
    proc, _ = hook("session-start", payload(project), home)
    assert (proc.returncode, proc.stdout) == (0, "")


def test_slow_server_returns_cached_quickly(
    home: Path, project: Path, serve: Callable[..., Server]
) -> None:
    point_config(serve(delay=5).url)
    paths.cache_dir().mkdir(parents=True)
    (paths.cache_dir() / "maths.md").write_text(BRIEF)
    proc, took = hook("session-start", payload(project), home)
    assert took < 2.5, took
    assert "cached brief" in proc.stdout and BRIEF in proc.stdout


@pytest.mark.parametrize("name", ["session-start", "pre-compact", "session-end"])
def test_unlinked_folder_is_silent(home: Path, name: str, serve: Callable[..., Server]) -> None:
    point_config(serve().url)
    plain = home / "plain"
    plain.mkdir()
    proc, _ = hook(name, payload(plain), home)
    assert (proc.returncode, proc.stdout, proc.stderr) == (0, "", "")
    assert not paths.state_path().exists()


@pytest.mark.parametrize("name", ["session-start", "pre-compact", "session-end"])
def test_headless_does_nothing(
    home: Path, project: Path, name: str, serve: Callable[..., Server]
) -> None:
    server = serve()
    point_config(server.url)
    proc, _ = hook(name, payload(project), home, SQR_HEADLESS="1")
    assert (proc.returncode, proc.stdout) == (0, "")
    assert not paths.state_path().exists() and not server.hits


@pytest.mark.parametrize("stdin", ["", "not json", "[1,2]", "{"])
def test_garbage_stdin(home: Path, stdin: str) -> None:
    proc, _ = hook("session-end", stdin, home)
    assert (proc.returncode, proc.stdout, proc.stderr) == (0, "", "")


def test_malformed_link_is_silent(home: Path) -> None:
    folder = home / "bad"
    folder.mkdir()
    (folder / ".sqr").write_text("this is = = not toml\n")
    for name in ("session-start", "pre-compact", "session-end"):
        proc, _ = hook(name, payload(folder), home)
        assert (proc.returncode, proc.stdout) == (0, "")
    assert not paths.state_path().exists()


def test_unknown_hook_is_silent(home: Path, project: Path) -> None:
    proc, _ = hook("nope", payload(project), home)
    assert (proc.returncode, proc.stdout) == (0, "")


def test_session_end_records_fast(home: Path, project: Path) -> None:
    hook("session-start", payload(project), home)
    started = state()[str(project.resolve())].get("started_at")
    proc, took = hook("session-end", payload(project), home)
    assert proc.returncode == 0 and proc.stdout == ""
    entry = state()[str(project.resolve())]
    assert entry["ended_at"] and entry["session_id"] == "s1" and entry["started_at"] == started
    assert took < 1.0, took


def test_session_end_uses_hook_cwd_not_process_cwd(home: Path, project: Path) -> None:
    sub = project / "src"
    sub.mkdir()
    hook("session-end", payload(sub), home)  # process cwd is `home`, unlinked
    assert str(sub.resolve()) in state()


def test_pre_compact_instruction(home: Path, project: Path) -> None:
    paths.cache_dir().mkdir(parents=True)
    (paths.cache_dir() / "maths.md").write_text(BRIEF)
    proc, _ = hook("pre-compact", payload(project), home)
    lines = proc.stdout.splitlines()
    assert proc.returncode == 0 and 0 < len(lines) <= 5
    assert "top goal" in proc.stdout and "Pass the final" not in proc.stdout.splitlines()[0]
    # Quotes the text under each heading, not the heading itself.
    assert "Top goal: Pass the final" in proc.stdout
    assert "Active sub-goal: Linear algebra" in proc.stdout
    assert "## Top goal" not in proc.stdout


def test_typer_hook_command(home: Path, project: Path) -> None:
    from typer.testing import CliRunner

    from sqr.main import app

    r = CliRunner().invoke(app, ["hook", "session-end"], input=payload(project))
    assert r.exit_code == 0
    assert str(project.resolve()) in state()


TITLE = "maths \u00b7 Linear algebra"
QUOTED = "maths%20%C2%B7%20Linear%20algebra"


def test_session_start_startup_sets_title(
    home: Path, project: Path, serve: Callable[..., Server]
) -> None:
    point_config(serve(title=QUOTED).url)
    proc, _ = hook("session-start", payload(project, source="startup"), home)
    assert proc.returncode == 0
    out = json.loads(proc.stdout)["hookSpecificOutput"]
    assert out["hookEventName"] == "SessionStart"
    assert out["additionalContext"] == BRIEF
    assert out["sessionTitle"] == TITLE
    assert (paths.cache_dir() / "maths.title").read_text() == TITLE


def test_session_start_keeps_plain_text_otherwise(
    home: Path, project: Path, serve: Callable[..., Server]
) -> None:
    point_config(serve(title=QUOTED).url)
    for extra in ({"source": "resume"}, {"source": "startup", "session_title": "mine"}, {}):
        proc, _ = hook("session-start", payload(project, **extra), home)
        assert proc.stdout == BRIEF
    # old server without the header: plain text even on startup
    point_config(serve().url)
    proc, _ = hook("session-start", payload(project, source="startup"), home)
    assert proc.stdout == BRIEF


def test_user_prompt_submit_names_session_on_checkin(
    home: Path, project: Path, serve: Callable[..., Server]
) -> None:
    server = serve(title=QUOTED)
    point_config(server.url)
    hook("session-start", payload(project, source="resume"), home)  # fills the cache
    server.hits.clear()
    proc, _ = hook("user-prompt-submit", payload(project, prompt="  /checkin now"), home)
    assert proc.returncode == 0
    out = json.loads(proc.stdout)["hookSpecificOutput"]
    assert out == {"hookEventName": "UserPromptSubmit", "sessionTitle": TITLE}
    assert not server.hits  # no network call
    for extra in ({"prompt": "hello"}, {"prompt": "/checkin", "session_title": "mine"}, {}):
        proc, _ = hook("user-prompt-submit", payload(project, **extra), home)
        assert (proc.returncode, proc.stdout) == (0, "")


def test_user_prompt_submit_silent_unlinked_headless_and_uncached(
    home: Path, project: Path
) -> None:
    point_config("http://127.0.0.1:1")
    plain = home / "plain"
    plain.mkdir()
    proc, _ = hook("user-prompt-submit", payload(plain, prompt="/checkin"), home)
    assert (proc.returncode, proc.stdout, proc.stderr) == (0, "", "")
    proc, _ = hook("user-prompt-submit", payload(project, prompt="/checkin"), home)
    assert (proc.returncode, proc.stdout) == (0, "")  # no cached title
    paths.cache_dir().mkdir(parents=True, exist_ok=True)
    (paths.cache_dir() / "maths.title").write_text(TITLE)
    proc, _ = hook(
        "user-prompt-submit", payload(project, prompt="/checkin"), home, SQR_HEADLESS="1"
    )
    assert (proc.returncode, proc.stdout) == (0, "")


def _outdated_install(home: Path) -> None:
    from sqr import install

    cmds = home / ".claude" / "commands"
    cmds.mkdir(parents=True)
    (cmds / "checkin.md").write_text(f"{install.MARKER}\nold\n")


def test_session_start_hint_only_when_outdated(
    home: Path, project: Path, serve: Callable[..., Server]
) -> None:
    s = serve()
    point_config(s.url)
    proc, _ = hook("session-start", payload(project, source="resume"), home)
    assert "outdated" not in proc.stdout
    _outdated_install(home)
    proc, _ = hook("session-start", payload(project, source="resume"), home)
    assert proc.stdout.rstrip().endswith("run `sqr update`.")
    proc, _ = hook("session-end", payload(project), home)
    assert proc.stdout == ""
