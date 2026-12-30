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

from sqr import claude_session, config, hooks, paths

BRIEF = "# maths\n\n## Top goal\nPass the final\n\n## Active goal\nLinear algebra\n"


class Server:
    def __init__(
        self,
        delay: float = 0.0,
        title: str | None = None,
        brief: str = BRIEF,
        saved: str | None = None,
    ) -> None:
        self.delay = delay
        self.title = title
        self.brief = brief
        self.saved = saved
        self.status = 200
        self.hits: list[str] = []
        self.api_levels: list[str | None] = []
        self.agents: list[str | None] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                outer.hits.append(self.path)
                outer.api_levels.append(self.headers.get("X-Sqr-Api"))
                outer.agents.append(self.headers.get("X-Sqr-Agent"))
                time.sleep(outer.delay)
                body = outer.brief.encode() if outer.status == 200 else b'{"detail": "no"}'
                try:
                    self.send_response(outer.status)
                    self.send_header("Content-Type", "text/markdown")
                    if outer.saved is not None:
                        self.send_header("X-Sqr-Saved", outer.saved)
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

    def _serve(delay: float = 0.0, title: str | None = None, **kw: str) -> Server:
        s = Server(delay, title, **kw)
        servers.append(s)
        return s

    yield _serve
    for s in servers:
        s.close()


def point_config(url: str) -> None:
    config.save_config({"active_env": "local", "profiles": {"local": {"api_url": url}}})
    config.set_profile_credentials("local", agent_name="laptop", agent_token="tok")


def hook(
    name: str, stdin: str, home: Path, *, launcher: list[str] | None = None, **env: str
) -> tuple[subprocess.CompletedProcess, float]:
    full = {
        **os.environ,
        "HOME": str(home),
        "USERPROFILE": str(home),
        "XDG_CONFIG_HOME": str(home / ".config"),
    }
    for var in ("SQR_HEADLESS", "CLAUDE_CODE_SESSION_ID", "CLAUDE_ENV_FILE", "CLAUDECODE"):
        full.pop(var, None)
    full.update(env)
    start = time.monotonic()
    proc = subprocess.run(
        [*(launcher or [sys.executable, "-m", "sqr"]), "hook", name],
        input=stdin,
        capture_output=True,
        text=True,
        encoding="utf-8",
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
    (folder / ".sqr").write_text('project = "maths"\n', encoding="utf-8")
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
    today = time.strftime("%Y-%m-%d")
    offset = -(time.altzone if time.localtime().tm_isdst > 0 else time.timezone) // 60
    assert server.hits == [f"/projects/maths/context?today={today}&utc_offset={offset}"]
    assert server.api_levels == ["2"]
    assert (paths.cache_dir() / "maths.md").read_text(encoding="utf-8") == BRIEF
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
    (paths.cache_dir() / "maths.md").write_text(BRIEF, encoding="utf-8")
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
    (paths.cache_dir() / "maths.md").write_text(BRIEF, encoding="utf-8")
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
    (folder / ".sqr").write_text("this is = = not toml\n", encoding="utf-8")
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
    (paths.cache_dir() / "maths.md").write_text(BRIEF, encoding="utf-8")
    proc, _ = hook("pre-compact", payload(project), home)
    lines = proc.stdout.splitlines()
    assert proc.returncode == 0 and 0 < len(lines) <= 5
    assert "top goal" in proc.stdout and "Pass the final" not in proc.stdout.splitlines()[0]
    # Quotes the text under each heading, not the heading itself.
    assert "Top goal: Pass the final" in proc.stdout
    assert "Active goal: Linear algebra" in proc.stdout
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
    assert (paths.cache_dir() / "maths.title").read_text(encoding="utf-8") == TITLE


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
    (paths.cache_dir() / "maths.title").write_text(TITLE, encoding="utf-8")
    proc, _ = hook(
        "user-prompt-submit", payload(project, prompt="/checkin"), home, SQR_HEADLESS="1"
    )
    assert (proc.returncode, proc.stdout) == (0, "")


def _outdated_install(home: Path) -> None:
    from sqr import install

    cmds = home / ".claude" / "commands"
    cmds.mkdir(parents=True)
    (cmds / "checkin.md").write_text(f"{install.MARKER}\nold\n", encoding="utf-8")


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


# --- per-session memory, PATH for GUI launches ---------------------------------------------------

SID = "0b8f2c1e-aaaa-4bbb-8ccc-123456789abc"


def transcript_for(home: Path, folder: Path, sid: str = SID) -> str:
    from sqr import checkout

    return str(home / ".claude" / "projects" / checkout.encode_cwd(folder) / f"{sid}.jsonl")


def session_record(sid: str = SID) -> dict:
    return paths.read_json(paths.claude_sessions_dir() / f"{sid}.json")


def start(
    home: Path,
    folder: Path,
    source: str,
    *,
    start: Path | None = None,
    launcher: list[str] | None = None,
    **kw: str,
) -> subprocess.CompletedProcess:
    proc, _ = hook(
        "session-start",
        payload(
            folder,
            source=source,
            session_id=SID,
            transcript_path=transcript_for(home, start or folder),
        ),
        home,
        launcher=launcher,
        **kw,
    )
    return proc


def test_session_start_records_the_session(home: Path, project: Path) -> None:
    point_config("http://127.0.0.1:1")
    proc = start(home, project, "startup")
    assert proc.returncode == 0
    rec = session_record()
    assert rec["project"] == "maths" and rec["have"] == []
    assert rec["start_cwd"] == str(project)
    assert rec["transcript_path"].endswith(f"{SID}.jsonl")


def test_start_cwd_is_the_folder_claude_started_in(home: Path, project: Path) -> None:
    point_config("http://127.0.0.1:1")
    sub = project / "src" / "deep"
    sub.mkdir(parents=True)
    # Claude was started in the project root, then the session moved into a sub folder
    start(home, sub, "startup", start=project)
    assert session_record()["start_cwd"] == str(project)


def test_unknown_start_cwd_is_never_guessed(home: Path, project: Path) -> None:
    point_config("http://127.0.0.1:1")
    other = home / "elsewhere"
    other.mkdir()
    start(home, project, "startup", start=other)
    assert session_record()["start_cwd"] is None


def test_have_reset_on_startup_and_clear_kept_on_resume_and_compact(
    home: Path, project: Path
) -> None:
    from sqr import claude_session

    point_config("http://127.0.0.1:1")
    start(home, project, "startup")
    claude_session.add_have(SID, ["a1b2c3d"])
    for source in ("resume", "compact"):
        start(home, project, source)
        assert session_record()["have"] == ["a1b2c3d"], source
    start(home, project, "clear")
    assert session_record()["have"] == []
    claude_session.add_have(SID, ["a1b2c3d"])
    start(home, project, "startup")
    assert session_record()["have"] == []


def test_session_start_without_valid_session_id_writes_nothing(home: Path, project: Path) -> None:
    point_config("http://127.0.0.1:1")
    hook("session-start", payload(project, source="startup"), home)  # id "s1" is not valid
    assert not paths.claude_sessions_dir().exists()


def test_unlinked_folder_records_nothing(home: Path) -> None:
    plain = home / "plain"
    plain.mkdir()
    proc = start(home, plain, "startup")
    assert (proc.returncode, proc.stdout) == (0, "")
    assert not paths.claude_sessions_dir().exists()


def sqr_script(folder: Path) -> list[str]:
    """A file named `sqr` that runs the real entry point, like the console script does."""
    folder.mkdir(parents=True, exist_ok=True)
    script = folder / "sqr"
    script.write_text("from sqr.entry import run\nrun()\n", encoding="utf-8")
    return [sys.executable, str(script)]


def test_env_file_gets_path_once(home: Path, project: Path, tmp_path: Path) -> None:
    point_config("http://127.0.0.1:1")
    env_file = tmp_path / "claude-env.sh"
    env_file.write_text("export FOO=1", encoding="utf-8")  # no trailing newline
    launcher = sqr_script(tmp_path / "tools" / "bin")
    for _ in range(2):
        start(
            home,
            project,
            "startup",
            launcher=launcher,
            CLAUDE_ENV_FILE=str(env_file),
            PATH=str(Path(sys.executable).parent),
        )
    lines = env_file.read_text(encoding="utf-8").splitlines()
    exports = [ln for ln in lines if ln.startswith("export PATH=")]
    assert lines[0] == "export FOO=1" and len(exports) == 1
    assert hooks._bash_path(str(tmp_path / "tools" / "bin")) in exports[0] and exports[0].endswith(
        ':"$PATH"'
    )


def test_env_file_untouched_when_sqr_folder_is_on_path(
    home: Path, project: Path, tmp_path: Path
) -> None:
    point_config("http://127.0.0.1:1")
    env_file = tmp_path / "claude-env.sh"
    folder = tmp_path / "tools" / "bin"
    launcher = sqr_script(folder)
    start(
        home,
        project,
        "startup",
        launcher=launcher,
        CLAUDE_ENV_FILE=str(env_file),
        PATH=f"{folder}{os.pathsep}{Path(sys.executable).parent}",
    )
    assert not env_file.exists()


def test_hooks_survive_broken_session_store(home: Path, project: Path, tmp_path: Path) -> None:
    point_config("http://127.0.0.1:1")
    (home / ".config" / "sqr").mkdir(parents=True, exist_ok=True)
    (home / ".config" / "sqr" / "claude-sessions").write_text(
        "a file, not a folder", encoding="utf-8"
    )
    for name in ("session-start", "session-end", "pre-compact", "user-prompt-submit"):
        proc, _ = hook(
            name,
            payload(project, source="startup", session_id=SID, prompt="/checkin"),
            home,
            CLAUDE_ENV_FILE="/nonexistent/dir/env.sh",
        )
        assert proc.returncode == 0 and "Traceback" not in proc.stderr, name


# --- The brief split over four hooks, base from X-Sqr-Saved, compact ---------------------------

NAMES = ("session-start", "session-start-2", "session-start-3", "session-start-4")
LIMIT = 9500


def u16(text: str) -> int:
    return len(text.encode("utf-16-le")) // 2


def big_brief(chars: int, line: int = 80) -> str:
    """A brief of about `chars` characters made of numbered lines (with some non-BMP text)."""
    lines = []
    total = 0
    n = 0
    while total < chars:
        n += 1
        text = f"line {n} " + "x" * (line - 10) + ("\U0001f43f" if n % 7 == 0 else "") + "\n"
        lines.append(text)
        total += len(text)
    return "".join(lines)


def run_all(home: Path, project: Path, **extra: str) -> list[str]:
    outs = []
    for name in NAMES:
        proc, _ = hook(name, payload(project, source="resume", **extra), home)
        assert proc.returncode == 0 and proc.stderr == ""
        outs.append(proc.stdout)
    return outs


def strip_header(part: str, n: int, total: int) -> str:
    head = f"(sqr brief, part {n} of {total}: all parts belong together)\n"
    assert part.startswith(head)
    return part[len(head) :]


@pytest.mark.parametrize(
    ("chars", "parts"), [(3000, 1), (12000, 2), (25000, 3), (30000, 4), (50000, 4)]
)
def test_the_brief_is_split_over_the_hooks(
    home: Path, project: Path, serve: Callable[..., Server], chars: int, parts: int
) -> None:
    brief = big_brief(chars)
    point_config(serve(brief=brief).url)
    outs = run_all(home, project)
    assert all(u16(o) <= LIMIT for o in outs)
    if parts == 1:
        assert outs == [brief, "", "", ""]
        return
    assert [bool(o) for o in outs] == [True] * parts + [False] * (4 - parts)
    bodies = [strip_header(o, i + 1, parts) for i, o in enumerate(outs[:parts])]
    note = "Run `sqr context` now and read all of it."
    if chars > 40000:  # does not fit in four parts
        assert bodies[3].endswith("\n") and note in bodies[3]
        bodies[3] = bodies[3][: bodies[3].index("\nThe brief is longer")]
        assert brief.startswith("".join(bodies))
    else:
        assert "".join(bodies) == brief
        assert all(note not in o for o in outs)


def test_a_single_long_line_is_split_hard(
    home: Path, project: Path, serve: Callable[..., Server]
) -> None:
    brief = "# t\n" + "\U0001f43f" * 12000 + "\nend\n"
    point_config(serve(brief=brief).url)
    outs = run_all(home, project)
    assert all(u16(o) <= LIMIT for o in outs)
    bodies = [strip_header(o, i + 1, 3) for i, o in enumerate(outs[:3])]
    assert "".join(bodies) == brief and outs[3] == ""


def test_extra_hooks_use_the_cache_when_the_server_is_down(home: Path, project: Path) -> None:
    brief = big_brief(25000)
    point_config("http://127.0.0.1:1")
    paths.cache_dir().mkdir(parents=True)
    (paths.cache_dir() / "maths.md").write_text(brief, encoding="utf-8")
    outs = run_all(home, project)
    first = strip_header(outs[0], 1, 3)
    assert first.startswith("(sqr: server unreachable")
    assert all(o for o in outs[:3]) and outs[3] == ""
    assert all(u16(o) <= LIMIT for o in outs)


def test_extra_hooks_have_no_side_effects(
    home: Path, project: Path, serve: Callable[..., Server]
) -> None:
    point_config(serve(brief=big_brief(12000), title="Name").url)
    proc, _ = hook("session-start-2", payload(project, source="startup"), home)
    assert proc.stdout.startswith("(sqr brief, part 2 of 2")
    assert not (paths.cache_dir() / "maths.md").exists()
    assert not paths.state_path().exists()
    assert not paths.claude_sessions_dir().exists()


@pytest.mark.parametrize("name", NAMES[1:])
def test_extra_hooks_silent_unlinked_and_headless(
    home: Path, name: str, project: Path, serve: Callable[..., Server]
) -> None:
    server = serve(brief=big_brief(12000))
    point_config(server.url)
    proc, _ = hook(name, payload(home), home)
    assert proc.stdout == "" and proc.stderr == ""
    proc, _ = hook(name, payload(project), home, SQR_HEADLESS="1")
    assert proc.stdout == "" and server.hits == []


def test_title_json_carries_the_limit_on_the_string(
    home: Path, project: Path, serve: Callable[..., Server]
) -> None:
    point_config(serve(brief=big_brief(12000), title="Maths").url)
    proc, _ = hook("session-start", payload(project, source="startup"), home)
    doc = json.loads(proc.stdout)["hookSpecificOutput"]
    assert doc["sessionTitle"] == "Maths"
    assert u16(doc["additionalContext"]) <= LIMIT
    assert doc["additionalContext"].startswith("(sqr brief, part 1 of 2")


def test_slow_server_keeps_every_part_near_two_seconds(
    home: Path, project: Path, serve: Callable[..., Server]
) -> None:
    point_config(serve(delay=5).url)
    paths.cache_dir().mkdir(parents=True)
    (paths.cache_dir() / "maths.md").write_text(big_brief(12000), encoding="utf-8")
    for name in NAMES[:2]:
        proc, took = hook(name, payload(project), home)
        assert proc.returncode == 0 and proc.stdout
        assert took < 3.5


def test_compact_prints_the_brief_again_and_keeps_the_session_memory(
    home: Path, project: Path, serve: Callable[..., Server]
) -> None:
    point_config(serve(saved="a1b2c3d").url)
    sid = "0b8f2c1e-aaaa-4bbb-8ccc-123456789abc"
    claude_session.add_have(sid, ["a1b2c3d"])
    claude_session.set_base(sid, "a1b2c3d")
    pay = payload(project, source="compact", session_id=sid)
    proc, _ = hook("session-start", pay, home)
    assert proc.stdout == BRIEF
    rec = claude_session.read(sid)
    assert rec["have"] == ["a1b2c3d"] and rec["base"] == "a1b2c3d"


@pytest.mark.parametrize(
    ("header", "base"), [("a1b2c3d", "a1b2c3d"), ("none", "none"), (None, None)]
)
def test_startup_stores_the_saved_header_as_base(
    home: Path, project: Path, serve: Callable[..., Server], header: str | None, base: str | None
) -> None:
    point_config(serve(saved=header).url)
    sid = "0b8f2c1e-aaaa-4bbb-8ccc-123456789abc"
    claude_session.add_have(sid, ["zzzzzzz"])
    hook("session-start", payload(project, source="startup", session_id=sid), home)
    rec = claude_session.read(sid)
    assert rec["base"] == base and rec["pulled"] is False and rec["have"] == []


def test_server_down_leaves_base_null(home: Path, project: Path) -> None:
    point_config("http://127.0.0.1:1")
    sid = "0b8f2c1e-aaaa-4bbb-8ccc-123456789abc"
    hook("session-start", payload(project, source="startup", session_id=sid), home)
    assert claude_session.read(sid)["base"] is None


def test_split_brief_unit() -> None:
    from sqr import hooks

    for chars in (100, 9400, 9500, 9700, 20000, 45000, 90000):
        text = big_brief(chars)
        parts, cut = hooks.split_brief(text)
        assert len(parts) <= 4
        if not cut:
            assert "".join(parts) == text
        else:
            assert text.startswith("".join(parts))
        for i, part in enumerate(parts):
            assert (
                hooks.u16_len(part) + hooks.HEADER_RESERVE
                <= LIMIT + (0 if i else -hooks.u16_len(hooks.OUTDATED_HINT))
                or len(parts) == 1
            )


def test_pre_compact_takes_the_last_heading_not_one_in_a_rule(home: Path, project: Path) -> None:
    paths.cache_dir().mkdir(parents=True)
    rule = "## Rules (always follow these)\n\n### Mine (rule 1)\n## Top goal\nWRONG from a rule\n\n"
    (paths.cache_dir() / "maths.md").write_text(rule + BRIEF, encoding="utf-8")
    proc, _ = hook("pre-compact", payload(project), home)
    assert "Top goal: Pass the final" in proc.stdout
    assert "WRONG" not in proc.stdout


@pytest.mark.parametrize("status", [413, 422, 429])
def test_session_start_is_silent_on_limit_errors(
    home: Path, project: Path, serve: Callable[..., Server], status: int
) -> None:
    server = serve()
    server.status = status
    point_config(server.url)
    proc, _ = hook("session-start", payload(project), home)
    assert proc.returncode == 0
    assert proc.stderr == "" and "Slow down" not in proc.stdout and "Too large" not in proc.stdout
