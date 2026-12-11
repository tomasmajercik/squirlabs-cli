"""sqr install / uninstall on a temporary HOME."""

import copy
import json
from collections.abc import Callable
from pathlib import Path

from typer.testing import Result

from sqr import install, paths

Run = Callable[..., Result]

USER_HOOK = {"matcher": "startup", "hooks": [{"type": "command", "command": "echo mine"}]}
ORIGINAL = {
    "model": "opus",
    "permissions": {"allow": ["Bash(ls:*)"]},
    "hooks": {
        "SessionStart": [USER_HOOK],
        "Stop": [{"hooks": [{"type": "command", "command": "x"}]}],
    },
    "theme": "dark",
}


def settings_file() -> Path:
    return paths.claude_dir() / "settings.json"


def load() -> dict:
    return json.loads(settings_file().read_text())


def seed(data: dict | None = None) -> dict:
    data = copy.deepcopy(ORIGINAL if data is None else data)
    settings_file().parent.mkdir(parents=True)
    settings_file().write_text(json.dumps(data, indent=2))
    return data


def backups() -> list[Path]:
    return list(settings_file().parent.glob("settings.json.sqr-backup-*"))


def test_round_trip(run: Run) -> None:
    seed()
    user_cmd = paths.claude_dir() / "commands" / "checkin.md"
    user_cmd.parent.mkdir()
    user_cmd.write_text("my own checkin\n")

    r = run("install")
    assert r.exit_code == 0, r.stderr
    data = load()
    assert list(data) == ["model", "permissions", "hooks", "theme"]
    assert data["hooks"]["SessionStart"][0] == USER_HOOK
    assert data["hooks"]["SessionStart"][1] == {
        "matcher": "startup|resume|clear",
        "hooks": [{"type": "command", "command": "sqr hook session-start", "timeout": 10}],
    }
    assert data["hooks"]["PreCompact"][0]["hooks"][0]["command"] == "sqr hook pre-compact"
    assert data["hooks"]["SessionEnd"][0]["matcher"] == "*"
    assert len(backups()) == 1 and json.loads(backups()[0].read_text()) == ORIGINAL
    assert (paths.claude_dir() / "commands" / "checkout.md").exists()
    assert (paths.claude_dir() / "commands" / "handoff.md").exists()
    assert user_cmd.read_text() == "my own checkin\n"  # not ours: left alone
    assert "not managed" in r.stdout

    # Idempotent.
    before = settings_file().read_text()
    assert run("install").exit_code == 0
    assert settings_file().read_text() == before
    assert len(backups()) == 1

    r = run("uninstall")
    assert r.exit_code == 0, r.stderr
    assert load() == ORIGINAL
    assert not (paths.claude_dir() / "commands" / "checkout.md").exists()
    assert not (paths.claude_dir() / "commands" / "handoff.md").exists()
    assert user_cmd.read_text() == "my own checkin\n"

    assert run("uninstall").exit_code == 0
    assert load() == ORIGINAL


def test_install_creates_missing_settings_and_uninstall_cleans_up(run: Run) -> None:
    assert run("install").exit_code == 0
    assert not backups()
    assert set(load()["hooks"]) == {
        "SessionStart",
        "PreCompact",
        "SessionEnd",
        "UserPromptSubmit",
    }
    for name in install.COMMAND_NAMES:
        assert install.MARKER in (paths.claude_dir() / "commands" / f"{name}.md").read_text()
    assert run("uninstall").exit_code == 0
    assert load() == {}


def test_invalid_json_aborts(run: Run) -> None:
    settings_file().parent.mkdir(parents=True)
    settings_file().write_text("{ nope")
    r = run("install")
    assert r.exit_code == 1 and "not valid JSON" in r.stderr
    assert settings_file().read_text() == "{ nope"
    assert not backups()
    assert not (paths.claude_dir() / "commands").exists()


def test_print_changes_nothing(run: Run, home: Path) -> None:
    r = run("install", "--print")
    assert r.exit_code == 0
    assert json.loads(r.stdout) == install.hook_fragment()
    assert not (home / ".claude").exists()


def test_uninstall_keeps_user_hook_sharing_our_group(run: Run) -> None:
    shared = {
        "hooks": {
            "SessionEnd": [
                {
                    "matcher": "*",
                    "hooks": [
                        {"type": "command", "command": "echo mine"},
                        {"type": "command", "command": "sqr hook session-end"},
                    ],
                }
            ]
        }
    }
    seed(shared)
    assert run("uninstall").exit_code == 0
    assert load()["hooks"]["SessionEnd"][0]["hooks"] == [
        {"type": "command", "command": "echo mine"}
    ]


def test_uninstall_keeps_edited_managed_command(run: Run) -> None:
    assert run("install").exit_code == 0
    edited = paths.claude_dir() / "commands" / "checkin.md"
    edited.write_text(edited.read_text() + "\nmy extra line\n")
    r = run("uninstall")
    assert r.exit_code == 0, r.stderr
    assert edited.exists() and "my extra line" in edited.read_text()
    assert "Kept" in r.stdout and "edited" in r.stdout
    assert not (paths.claude_dir() / "commands" / "checkout.md").exists()


def test_uninstall_keeps_user_formatting(run: Run) -> None:
    text = '{\n    "zeta": 1,\n    "alpha": {"b": 2},\n    "hooks": {}\n}\n'
    settings_file().parent.mkdir(parents=True)
    settings_file().write_text(text)
    assert run("install").exit_code == 0
    data = load()
    assert list(data) == ["zeta", "alpha", "hooks"]
    assert settings_file().read_text().startswith('{\n    "zeta": 1,\n    "alpha": {')
    assert run("uninstall").exit_code == 0
    assert list(load()) == ["zeta", "alpha"]
    assert settings_file().read_text().startswith('{\n    "zeta": 1,\n')


def test_uninstall_without_changes_does_not_rewrite(run: Run) -> None:
    text = '{"b":1,   "a":2}'
    settings_file().parent.mkdir(parents=True)
    settings_file().write_text(text)
    assert run("uninstall").exit_code == 0
    assert settings_file().read_text() == text
    assert not backups()


def test_user_prompt_submit_hook_installed_without_matcher_and_removed(run: Run) -> None:
    seed()
    assert run("install").exit_code == 0
    group = load()["hooks"]["UserPromptSubmit"][0]
    assert group == {"hooks": [{"type": "command", "command": "sqr hook user-prompt-submit"}]}
    assert run("uninstall").exit_code == 0
    assert "UserPromptSubmit" not in load().get("hooks", {})


def test_install_updates_outdated_managed_command(run: Run) -> None:
    target = paths.claude_dir() / "commands" / "checkin.md"
    target.parent.mkdir(parents=True)
    target.write_text("<!-- sqr:managed -->\nold version\n")
    assert run("install").exit_code == 0
    assert "sqr handoff show --latest" in target.read_text()
