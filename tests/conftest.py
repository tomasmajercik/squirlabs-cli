"""CLI test fixtures. Every test runs with a temporary HOME and XDG_CONFIG_HOME.

- `home`: the temporary HOME (also the cwd).
- `logged_in`: config + credentials for env "local" pointing at API_URL, with both tokens.
- `run(*args)`: invokes the CLI and returns the click Result (stdout in .stdout, stderr in .stderr).
- `linked(slug)`: writes `.sqr` in the cwd.
Mock HTTP with the `respx_mock` fixture (from respx), against API_URL.
"""

from collections.abc import Callable
from pathlib import Path

import pytest
from typer.testing import CliRunner, Result

from sqr import config
from sqr.main import app
from sqr.state import state

API_URL = "http://sqr.test"
AGENT_TOKEN = "agent-token"
OWNER_TOKEN = "owner-token"


@pytest.fixture(autouse=True)
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home / ".config"))
    for var in ("SQR_ENV", "SQR_AS_ME", "EDITOR", "VISUAL"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("COLUMNS", "100")
    monkeypatch.chdir(home)
    # Most tests were written against a local server: pin the active env to local. Tests of the
    # fresh-install default call `fresh_install` to remove this file.
    config.save_config({"active_env": "local"})
    state.as_me = False
    state.env = None
    return home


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
        (Path.cwd() / ".sqr").write_text(f'project = "{slug}"\n')

    return _link


@pytest.fixture
def run() -> Callable[..., Result]:
    runner = CliRunner()

    def _run(*args: str, input: str | None = None) -> Result:
        return runner.invoke(app, list(args), input=input)

    return _run
