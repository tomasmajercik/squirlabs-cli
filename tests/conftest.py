"""CLI test fixtures. Every test runs with a temporary HOME and XDG_CONFIG_HOME.

- `home`: the temporary HOME (also the cwd).
- `logged_in`: config + credentials for env "local" pointing at API_URL, with both tokens.
- `run(*args)`: invokes the CLI and returns the click Result (stdout in .stdout, stderr in .stderr).
- `linked(slug)`: writes `.sqr` in the cwd.
Mock HTTP with the `respx_mock` fixture (from respx), against API_URL.
"""

import os
import sys
import time
from collections.abc import Callable
from pathlib import Path

import pytest

# GitHub Actions sets GITHUB_ACTIONS (and CI) which makes Typer force Rich terminal and colour
# output, so `--help` text gets ANSI codes and asserts like `"--top-goal" in help` fail. Typer
# reads these when it is imported, so fix the environment before the import below.
_ON_GITHUB = os.environ.get("GITHUB_ACTIONS") == "true"
for _var in ("GITHUB_ACTIONS", "FORCE_COLOR", "PY_COLORS", "TERMINAL_WIDTH"):
    os.environ.pop(_var, None)
os.environ["NO_COLOR"] = "1"
os.environ["_TYPER_FORCE_DISABLE_TERMINAL"] = "1"

from typer.testing import CliRunner, Result  # noqa: E402

from sqr import config, paths  # noqa: E402
from sqr.constants import API_LEVEL  # noqa: E402
from sqr.main import app  # noqa: E402
from sqr.state import state  # noqa: E402

API_URL = "http://sqr.test"
AGENT_TOKEN = "agent-token"
OWNER_TOKEN = "owner-token"


@pytest.fixture(autouse=True)
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))  # Path.home() on Windows
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home / ".config"))
    # We run inside Claude Code, which sets these in our shell; tests must not see them.
    for var in (
        "SQR_ENV",
        "SQR_AS_ME",
        "EDITOR",
        "VISUAL",
        "CLAUDE_CODE_SESSION_ID",
        "CLAUDE_ENV_FILE",
        "CLAUDECODE",
        "SQR_CLAUDE_SESSION",
        "SQR_HEADLESS",
        # The other agents' shells and homes (see sqr.agent_id): tests must not see ours.
        "SQR_AGENT",
        "COPILOT_CLI",
        "COPILOT_AGENT_SESSION_ID",
        "GEMINI_CLI",
        "CODEX_THREAD_ID",
        "CODEX_SANDBOX",
        "CODEX_SANDBOX_NETWORK_DISABLED",
    ):
        monkeypatch.delenv(var, raising=False)
    # Agent homes inside the temp HOME, so nothing here can reach the real ones.
    monkeypatch.setenv("CODEX_HOME", str(home / ".codex"))
    monkeypatch.setenv("GEMINI_CLI_HOME", str(home))
    monkeypatch.setenv("COPILOT_HOME", str(home / ".copilot"))
    monkeypatch.setenv("COLUMNS", "100")
    monkeypatch.chdir(home)
    # Most tests were written against a local server: pin the active env to local. Tests of the
    # fresh-install default call `fresh_install` to remove this file.
    config.save_config({"active_env": "local"})
    # The server check (api._check_server) is already done for the test server.
    paths.write_json(paths.server_api_path(), {API_URL: {"level": API_LEVEL, "at": time.time()}})
    state.as_me = False
    state.env = None
    # No agent binary is "installed" unless a test says so (see sqr.agents.base.which).
    monkeypatch.setattr("sqr.agents.base.which", lambda binary: None)
    return home


@pytest.fixture(autouse=True)
def fake_sqr(home: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Hook commands name the absolute path of sqr; pin it to a real file in the temp dir so the
    tests do not depend on the machine."""
    from sqr import install

    name = "sqr.exe" if sys.platform == "win32" else "sqr"  # which() needs .exe on Windows
    exe = home.parent / "bin" / name
    exe.parent.mkdir(exist_ok=True)
    exe.write_text("#!/bin/sh\n", encoding="utf-8")
    exe.chmod(0o755)  # executable, so a hook process finds it with shutil.which too
    monkeypatch.setattr(install, "sqr_path", lambda: str(exe))
    return exe


@pytest.fixture
def logged_in(home: Path) -> None:
    config.save_config({"active_env": "local", "profiles": {"local": {"api_url": API_URL}}})
    config.set_profile_credentials(
        "local", agent_name="laptop", agent_token=AGENT_TOKEN, owner_token=OWNER_TOKEN
    )


@pytest.fixture
def fresh_install(home: Path) -> None:
    """No config.toml at all, like a machine that never ran sqr."""
    config.config_path().unlink(missing_ok=True)


@pytest.fixture
def linked(home: Path) -> Callable[[str], None]:
    def _link(slug: str) -> None:
        (Path.cwd() / ".sqr").write_text(f'project = "{slug}"\n', encoding="utf-8")

    return _link


@pytest.fixture
def run() -> Callable[..., Result]:
    runner = CliRunner()

    def _run(*args: str, input: str | None = None) -> Result:
        return runner.invoke(app, list(args), input=input)

    return _run


def make_fake_editor(folder: Path, text: str) -> str:
    """An $EDITOR that writes `text` into the file it is given. A shebang script on POSIX; on
    Windows a .cmd wrapper around a Python script (Windows cannot spawn a shebang script)."""
    body = f"import sys\nopen(sys.argv[1], 'w', encoding='utf-8').write({text!r})\n"
    script = folder / "fake_editor.py"
    script.write_text(body, encoding="utf-8")
    if sys.platform != "win32":
        exe = folder / "fake_editor"
        exe.write_text(f"#!{sys.executable}\n{body}", encoding="utf-8")
        exe.chmod(0o755)
        return str(exe)
    wrapper = folder / "fake_editor.cmd"
    wrapper.write_text(f'@echo off\r\n"{sys.executable}" "{script}" %*\r\n', encoding="utf-8")
    return str(wrapper)


def file_mode(path: Path) -> int:
    """POSIX permission bits of a file. Windows has no such modes (always 0o666): report 0o600,
    the private mode the code asks for, so mode assertions only bite on POSIX."""
    if sys.platform == "win32":
        return 0o600
    return path.stat().st_mode & 0o777


# --- CI annotations -------------------------------------------------------------------------
# The Actions job log needs a login, but check-run annotations are public. On GitHub Actions
# every failed test becomes an `::error` annotation (test id + the last lines of the message),
# plus one summary annotation that lists all failed ids. Does nothing anywhere else.

_FAILED: list[str] = []


def _esc(text: str) -> str:
    return text.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")


def pytest_runtest_logreport(report: pytest.TestReport) -> None:
    if not _ON_GITHUB or not report.failed:
        return
    _FAILED.append(f"{report.nodeid} ({report.when})")
    file, line, _ = report.location
    longrepr = report.longreprtext.strip().splitlines()
    detail = "\n".join(longrepr[-12:])
    title = _esc(f"{report.nodeid} ({report.when})")
    where = f"file=tests/{Path(file).name},line={(line or 0) + 1}"
    sys.__stdout__.write(f"\n::error {where},title={title}::{_esc(detail)}\n")  # type: ignore[union-attr]
    sys.__stdout__.flush()  # type: ignore[union-attr]


def pytest_sessionfinish(session: pytest.Session, exitstatus: int) -> None:
    if _ON_GITHUB and _FAILED:
        msg = _esc(f"{len(_FAILED)} failed: " + "; ".join(_FAILED))
        sys.__stdout__.write(f"\n::error title=pytest failures::{msg}\n")  # type: ignore[union-attr]
        sys.__stdout__.flush()  # type: ignore[union-attr]
