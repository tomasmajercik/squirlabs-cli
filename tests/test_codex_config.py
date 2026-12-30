"""Codex network profile in config.toml (sqr.agents.codexconfig) and its `sqr install` flow."""

import tomllib
from pathlib import Path

import httpx
import pytest
import respx

from sqr import paths
from sqr.agents import codexconfig as cc
from sqr.commands import setup as setup_cmd
from sqr.commands.integration import _announce
from tests.conftest import AGENT_TOKEN, API_URL

CASES = [
    "",
    'model = "gpt-5"\n',
    'model = "gpt-5"',  # no trailing newline
    '# my notes\n\n[features]\nhooks = true\n\n[projects.x]\ntrust = "trusted"\n',
    "[features]\r\nhooks = true\r\n",  # CRLF
    "[permissions.mine.network]\nenabled = false\n",  # profile table, not default
]


def cfg(tmp_path: Path, text: str | None) -> Path:
    f = tmp_path / "config.toml"
    if text is not None:
        f.write_bytes(text.encode())
    return f


@pytest.mark.parametrize("text", CASES)
def test_apply_idempotent_and_remove_restores(tmp_path: Path, text: str) -> None:
    f = cfg(tmp_path, text)
    assert cc.status(f).kind == "missing"
    assert cc.apply(f)
    once = f.read_bytes()
    data = tomllib.loads(once.decode())
    assert data["default_permissions"] == "sqr"
    assert data["permissions"]["sqr"]["network"]["enabled"] is True
    assert cc.status(f).kind == "ok"
    assert cc.apply(f) and f.read_bytes() == once  # idempotent
    assert once.decode().count("[permissions.sqr]") == 1
    if "\r\n" in text:
        assert b"\n" not in once.replace(b"\r\n", b"")
    # the default line sits before the first table
    lines = once.decode().splitlines()
    first_table = next(i for i, x in enumerate(lines) if x.startswith("["))
    assert lines.index(cc.DEFAULT_LINE) < first_table
    assert cc.remove(f)
    after = f.read_bytes().decode()
    assert after == text or after == text + "\n" or after == text + "\r\n"
    assert cc.status(f).kind == "missing"
    assert not cc.remove(f)


def test_missing_file_is_created(tmp_path: Path) -> None:
    f = tmp_path / "sub" / "config.toml"
    assert cc.status(f).kind == "missing"
    assert cc.apply(f) and cc.status(f).kind == "ok"


def test_users_own_network_profile_is_ok(tmp_path: Path) -> None:
    text = 'default_permissions = "mine"\n[permissions.mine.network]\nenabled = true\n'
    f = cfg(tmp_path, text)
    assert cc.status(f).kind == "ok"
    assert cc.apply(f) and f.read_text(encoding="utf-8") == text


def test_other_profile_without_network_is_left_alone(tmp_path: Path) -> None:
    text = 'default_permissions = "mine"\n\n[permissions.mine]\nextends = ":workspace"\n'
    f = cfg(tmp_path, text)
    st = cc.status(f)
    assert (st.kind, st.profile) == ("other_profile", "mine")
    assert not cc.apply(f) and f.read_text(encoding="utf-8") == text


def test_foreign_sqr_profile_is_a_conflict(tmp_path: Path) -> None:
    text = '[permissions.sqr]\nextends = ":workspace"\n'
    f = cfg(tmp_path, text)
    assert cc.status(f).kind == "conflict"
    assert not cc.apply(f) and f.read_text(encoding="utf-8") == text
    assert not cc.remove(f)


def test_invalid_toml_is_unreadable(tmp_path: Path) -> None:
    f = cfg(tmp_path, "this = = broken\n")
    assert cc.status(f).kind == "unreadable"
    assert not cc.apply(f) and f.read_text(encoding="utf-8") == "this = = broken\n"


def test_block_present_but_line_missing_only_adds_the_line(tmp_path: Path) -> None:
    f = cfg(tmp_path, "[x]\na = 1\n")
    assert cc.apply(f)
    f.write_text(f.read_text().replace(cc.DEFAULT_LINE + "\n", ""), encoding="utf-8")
    assert cc.status(f).kind == "missing"
    assert cc.apply(f) and cc.status(f).kind == "ok"
    assert f.read_text(encoding="utf-8").count("[permissions.sqr]") == 1


def codex_cfg() -> Path:
    return paths.codex_home() / "config.toml"


def test_install_asks_and_writes_on_yes(run, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: ANN001
    monkeypatch.setattr(setup_cmd, "_stdin_is_tty", lambda: True)
    r = run("install", "--agent", "codex", input="\n")  # Enter = yes
    assert r.exit_code == 0, r.output
    assert "Let Codex's shell commands reach the sqr server?" in r.output
    assert cc.status(codex_cfg()).kind == "ok"
    assert "permissions profile 'sqr' written" in " ".join(r.stdout.split())
    r = run("uninstall", "--agent", "codex")
    assert r.exit_code == 0 and "Network profile removed" in " ".join(r.stdout.split())
    assert not codex_cfg().exists() or cc.status(codex_cfg()).kind == "missing"


def test_install_no_prints_toml_and_writes_nothing(run, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: ANN001
    monkeypatch.setattr(setup_cmd, "_stdin_is_tty", lambda: True)
    r = run("install", "--agent", "codex", input="n\n")
    out = " ".join(r.stdout.split())
    assert not codex_cfg().exists()
    assert "[permissions.sqr.network]" in out and "approve each sqr command" in out


def test_refresh_never_prompts(run) -> None:  # noqa: ANN001
    assert run("install", "--agent", "codex").exit_code == 0
    r = run("install", "--refresh")
    assert r.exit_code == 0 and not codex_cfg().exists()
    assert "sqr install --agent codex" in " ".join(r.stdout.split())


def test_agent_prompt_empty_means_all_found(run, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: ANN001
    monkeypatch.setattr(setup_cmd, "_stdin_is_tty", lambda: True)
    paths.codex_home().mkdir(parents=True)
    r = run("install", input="\nn\n")
    assert "Press Enter for all found (Codex)" in " ".join(r.stdout.split())
    assert (paths.codex_home() / "hooks.json").exists()


def test_windows_sandbox_note(run, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: ANN001
    assert "sandbox the first time" not in " ".join(
        run("install", "--agent", "codex").stdout.split()
    )
    monkeypatch.setattr(paths, "is_windows", lambda: True)
    out = " ".join(run("install", "--agent", "codex").stdout.split())
    assert "On Windows, Codex offers to set up its sandbox" in out


def test_announce_sends_agent_header(logged_in, respx_mock: respx.MockRouter) -> None:  # noqa: ANN001
    route = respx_mock.get(f"{API_URL}/auth/me").mock(return_value=httpx.Response(200, json={}))
    _announce("codex")
    req = route.calls.last.request
    assert req.headers["X-Sqr-Agent"] == "codex"
    assert req.headers["Authorization"] == f"Bearer {AGENT_TOKEN}"


def test_announce_swallows_errors_and_needs_login(respx_mock: respx.MockRouter) -> None:
    _announce("codex")  # no credentials: no call
    assert not respx_mock.calls


def test_builtin_profile_hint_gives_the_full_profile() -> None:
    hint = cc.other_profile_hint(":workspace")
    assert 'default_permissions = "sqr"' in hint
    assert "[permissions.sqr.network]" in hint
    assert "docs above" not in hint


def test_legacy_sandbox_mode_gets_a_note(tmp_path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    from sqr.agents import codex

    home = tmp_path / "codex"
    home.mkdir()
    (home / "config.toml").write_text('sandbox_mode = "workspace-write"\n', encoding="utf-8")
    monkeypatch.setattr(codex.CodexAdapter, "home", lambda self: home)
    notes = codex.ADAPTER.trust_notes(None)
    assert any("sandbox_mode" in n and "Remove that line" in n for n in notes)
    (home / "config.toml").write_text('model = "x"\n', encoding="utf-8")
    assert not any("sandbox_mode" in n for n in codex.ADAPTER.trust_notes(None))
