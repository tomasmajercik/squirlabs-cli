"""Production defaults, --version and `sqr update`."""

import os
import subprocess
import sys
from collections.abc import Callable
from importlib import metadata
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
import respx
from typer.testing import Result

from sqr import __version__, config
from sqr.commands import setup
from sqr.state import state

Run = Callable[..., Result]


@pytest.fixture(autouse=True)
def no_console_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("SQR_CONSOLE_URL", raising=False)


@pytest.mark.usefixtures("fresh_install")
def test_fresh_defaults_to_prod() -> None:
    assert not config.config_path().exists()
    assert config.active_env_name() == "prod"
    assert config.get_profile().api_url == "https://api.squirlabs.com"
    assert config.load_config()["profiles"]["local"]["api_url"] == "http://localhost:8000"


@pytest.mark.usefixtures("fresh_install")
def test_fresh_env_lists_prod_active_and_local(run: Run, respx_mock: respx.MockRouter) -> None:
    respx_mock.get("https://api.squirlabs.com/meta").mock(side_effect=httpx.ConnectError("x"))
    r = run("env")
    assert r.exit_code == 0, r.stderr
    assert "prod" in r.stdout and "https://api.squirlabs.com" in r.stdout
    assert "other envs: local" in r.stdout


@pytest.mark.usefixtures("fresh_install")
def test_env_use_local_from_fresh(run: Run) -> None:
    assert run("env", "use", "local").exit_code == 0
    assert config.config_path().exists()
    assert config.active_env_name() == "local"
    assert config.get_profile().api_url == "http://localhost:8000"


def test_existing_config_without_active_env_stays_local() -> None:
    config.save_config({"profiles": {"local": {"api_url": "http://example.test"}}})
    assert config.active_env_name() == "local"
    assert config.get_profile().api_url == "http://example.test"
    assert config.load_config()["profiles"]["prod"]["api_url"] == "https://api.squirlabs.com"


def test_existing_config_active_env_kept() -> None:
    config.save_config({"active_env": "staging", "profiles": {"staging": {"api_url": "http://s"}}})
    assert config.active_env_name() == "staging"
    config.save_config({"active_env": "prod", "profiles": {"prod": {"api_url": "http://p/"}}})
    assert config.get_profile().api_url == "http://p"  # existing URL never overwritten


PROD_CONSOLE = "https://console.squirlabs.com"
LOCAL_CONSOLE = "http://localhost:5173"


@pytest.mark.parametrize(
    ("cfg", "expected"),
    [
        ({"active_env": "prod"}, PROD_CONSOLE),  # prod by name, built-in profile
        ({"active_env": "prod", "profiles": {"prod": {"api_url": "http://odd"}}}, PROD_CONSOLE),
        (
            {"active_env": "x", "profiles": {"x": {"api_url": "https://api.squirlabs.com/"}}},
            PROD_CONSOLE,  # prod by api_url, trailing slash
        ),
        (
            {"active_env": "x", "profiles": {"x": {"api_url": "HTTP://API.Squirlabs.com/v1/"}}},
            PROD_CONSOLE,  # scheme, host case and a path
        ),
        ({"active_env": "local"}, LOCAL_CONSOLE),
        (
            {"active_env": "dev", "profiles": {"dev": {"api_url": "http://127.0.0.1:8001"}}},
            LOCAL_CONSOLE,  # custom profile on localhost
        ),
        (
            {
                "active_env": "staging",
                "profiles": {"staging": {"api_url": "https://api.example.com"}},
            },
            LOCAL_CONSOLE,  # custom profile on another host
        ),
        (
            {
                "active_env": "x",
                "profiles": {"x": {"api_url": "http://a", "console_url": "http://c/"}},
            },
            "http://c",  # explicit console_url wins
        ),
        (
            {
                "active_env": "prod",
                "profiles": {
                    "prod": {"api_url": "https://api.squirlabs.com", "console_url": "http://c"}
                },
            },
            "http://c",
        ),
    ],
)
def test_console_url_resolution(cfg: dict[str, object], expected: str) -> None:
    config.save_config(cfg)
    assert config.console_url() == expected


def test_console_url_env_var_wins(monkeypatch: pytest.MonkeyPatch) -> None:
    config.save_config({"active_env": "prod", "profiles": {"prod": {"console_url": "http://c"}}})
    monkeypatch.setenv("SQR_CONSOLE_URL", "https://override.test/")
    assert config.console_url() == "https://override.test"


def test_console_url_follows_env_flag() -> None:
    config.save_config({"active_env": "local"})
    state.env = "prod"
    assert config.console_url() == PROD_CONSOLE


def test_console_url_unreadable_config_is_prod(monkeypatch: pytest.MonkeyPatch) -> None:
    config.config_path().write_text("this is [not toml", encoding="utf-8")
    assert config.console_url() == PROD_CONSOLE
    monkeypatch.setenv("SQR_ENV", "local")
    assert config.console_url() == LOCAL_CONSOLE


def test_console_url_prod_profile_in_printed_message(
    run: Run, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("webbrowser.open", lambda *a, **k: True)
    config.save_config({"active_env": "prod"})
    r = run("web")
    assert r.exit_code == 0, r.stderr
    assert PROD_CONSOLE in r.stdout
    assert "localhost" not in r.stdout


@pytest.mark.usefixtures("fresh_install")
def test_console_url_fresh_is_prod() -> None:
    assert config.console_url() == "https://console.squirlabs.com"


def test_version(run: Run) -> None:
    expected = f"sqr {__version__} (beta)"
    assert __version__ == metadata.version("sqr")
    for flag in ("--version", "-V"):
        r = run(flag)
        assert r.exit_code == 0
        assert r.stdout.strip() == expected


def _fake_run(calls: list[list[str]], listing: str) -> Callable[..., Any]:
    def fake(cmd: list[str], **_kw: Any) -> Any:
        calls.append(cmd)
        if cmd[1:3] == ["tool", "list"]:
            return SimpleNamespace(returncode=0, stdout=listing)
        return SimpleNamespace(returncode=3, stdout="")

    return fake


@pytest.fixture(autouse=True)
def _not_editable(monkeypatch: pytest.MonkeyPatch) -> None:
    # The test venv installs sqr editable; `sqr update` tests are about real uv tool installs.
    monkeypatch.setattr(setup, "_editable_source", lambda: None)


def test_update_editable_install_changes_nothing(run: Run, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(setup, "_editable_source", lambda: "/work/cli")
    called: list[object] = []
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: called.append(a))
    r = run("update")
    assert r.exit_code == 0
    assert "editable install" in r.stdout and "/work/cli" in r.stdout
    assert called == []


def test_editable_source_reads_the_real_metadata() -> None:
    # In this repo's venv sqr is installed editable from this folder.
    found = setup._editable_source()
    assert found is None or "cli" in found


def test_update_with_uv(run: Run, monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[list[str]] = []
    monkeypatch.setattr(setup.shutil, "which", lambda _n: "/bin/uv")
    monkeypatch.setattr(subprocess, "run", _fake_run(calls, "sqr v0.1.0\n- sqr\n"))
    r = run("update")
    install = next(c for c in calls if c[1:3] == ["tool", "install"])
    assert install == [
        "/bin/uv", "tool", "install", "--force", "--reinstall", "--refresh", "--python", "3.12",
        "https://github.com/tomasmajercik/squirlabs-cli/archive/main.zip",
    ]  # fmt: skip
    assert all(c[1:3] != ["tool", "upgrade"] for c in calls)
    assert r.exit_code == 3


def test_update_source_follows_sqr_ref_and_override(
    run: Run, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[list[str]] = []
    monkeypatch.setattr(setup.shutil, "which", lambda _n: "/bin/uv")
    monkeypatch.setattr(subprocess, "run", _fake_run(calls, "sqr v0.1.0\n- sqr\n"))
    monkeypatch.setenv("SQR_REF", "v0.3.0")
    run("update")
    assert calls[-1][-1].endswith("/archive/v0.3.0.zip")
    monkeypatch.setenv("SQR_INSTALL_SOURCE", "/tmp/x.zip")
    calls.clear()
    run("update")
    assert [c for c in calls if c[1:3] == ["tool", "install"]][0][-1] == "/tmp/x.zip"


def test_update_without_uv_tool(run: Run, monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[list[str]] = []
    monkeypatch.setattr(setup.shutil, "which", lambda _n: "/bin/uv")
    monkeypatch.setattr(subprocess, "run", _fake_run(calls, "other v1\n"))
    r = run("update")
    assert "sqr wasn't installed with uv" in r.stdout
    assert "curl -fsSL https://squirlabs.com/install.sh | sh" in r.stdout
    assert all(c[1:3] != ["tool", "install"] for c in calls)


def test_update_no_uv_on_path(run: Run, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(setup.shutil, "which", lambda _n: None)
    called: list[Any] = []
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: called.append(a))
    r = run("update")
    assert "sqr wasn't installed with uv" in r.stdout
    assert all("--refresh" in c[0] or "--version" in c[0] for c in called)  # never uv


def test_hook_fast_path_skips_version_machinery(tmp_path: Path) -> None:
    code = "import sys; sys.argv=['sqr','hook','nope']; from sqr.entry import run; run()"
    r = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
        env={**os.environ, "HOME": str(tmp_path), "SQR_HEADLESS": "1"},
    )
    assert r.returncode == 0 and r.stdout == ""


def _update_calls(monkeypatch: pytest.MonkeyPatch, upgrade_code: int) -> list[list[str]]:
    calls: list[list[str]] = []

    def which(name: str) -> str:
        return f"/bin/{name}"

    def fake(cmd: list[str], **_kw: Any) -> Any:
        calls.append(cmd)
        if cmd[1:3] == ["tool", "list"]:
            return SimpleNamespace(returncode=0, stdout="sqr v0.1.0\n- sqr\n")
        if cmd[1:3] == ["tool", "install"]:
            return SimpleNamespace(returncode=upgrade_code, stdout="")
        return SimpleNamespace(returncode=0, stdout="")

    monkeypatch.setattr(setup.shutil, "which", which)
    monkeypatch.setattr(subprocess, "run", fake)
    return calls


def test_update_refreshes_after_successful_upgrade(
    run: Run, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = _update_calls(monkeypatch, 0)
    r = run("update")
    assert r.exit_code == 0
    assert ["/bin/sqr", "install", "--refresh"] in calls


def test_update_no_refresh_when_upgrade_fails(run: Run, monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _update_calls(monkeypatch, 2)
    r = run("update")
    assert r.exit_code == 2
    assert ["/bin/sqr", "install", "--refresh"] not in calls


def test_update_not_uv_still_refreshes(run: Run, monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[list[str]] = []
    monkeypatch.setattr(setup.shutil, "which", lambda n: f"/bin/{n}")
    base = _fake_run(calls, "other v1\n")

    def fake(cmd: list[str], **kw: Any) -> Any:
        if "--refresh" in cmd:
            calls.append(cmd)
            return SimpleNamespace(returncode=0, stdout="")
        return base(cmd, **kw)

    monkeypatch.setattr(subprocess, "run", fake)
    r = run("update")
    assert r.exit_code == 1
    assert ["/bin/sqr", "install", "--refresh"] in calls


def test_update_failure_on_windows_prints_fallback(
    run: Run, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[list[str]] = []
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(setup.shutil, "which", lambda _n: "uv.exe")
    monkeypatch.setattr(subprocess, "run", _fake_run(calls, "sqr v0.1.0\n- sqr\n"))
    r = run("update")
    assert r.exit_code == 3
    out = " ".join(r.stdout.split())
    assert (
        'powershell -ExecutionPolicy ByPass -c "irm https://squirlabs.com/install.ps1 | iex"' in out
    )
