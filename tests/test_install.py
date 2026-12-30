"""sqr install / uninstall on a temporary HOME."""

import copy
import json
import sys
from collections.abc import Callable
from pathlib import Path

import pytest
from typer.testing import Result

from sqr import install, paths

OLD = Path(__file__).parent / "old_commands"
SQR_EXE = "sqr.exe" if sys.platform.startswith("win") else "sqr"
REAL_SQR_PATH = install.sqr_path  # the conftest fixture replaces it on the module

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
    return json.loads(settings_file().read_text(encoding="utf-8"))


def seed(data: dict | None = None) -> dict:
    data = copy.deepcopy(ORIGINAL if data is None else data)
    settings_file().parent.mkdir(parents=True)
    settings_file().write_text(json.dumps(data, indent=2), encoding="utf-8")
    return data


def backups() -> list[Path]:
    return list(settings_file().parent.glob("settings.json.sqr-backup-*"))


def hook_cmd(name: str) -> str:
    return f"/opt/x/sqr hook {name}"


@pytest.fixture(autouse=True)
def _exe(fake_sqr: Path) -> Path:
    return fake_sqr


def test_round_trip(run: Run, fake_sqr: Path) -> None:
    seed()
    user_cmd = paths.claude_dir() / "commands" / "checkin.md"
    user_cmd.parent.mkdir()
    user_cmd.write_text("my own checkin\n", encoding="utf-8")

    r = run("install")
    assert r.exit_code == 0, r.stderr
    data = load()
    assert list(data) == ["model", "permissions", "hooks", "theme"]
    assert data["hooks"]["SessionStart"][0] == USER_HOOK
    assert data["hooks"]["SessionStart"][1] == {
        "matcher": "startup|resume|clear|compact",
        "hooks": [
            {
                "type": "command",
                "command": f"{fake_sqr} hook session-start --agent claude",
                "timeout": 10,
            }
        ],
    }
    assert [g["hooks"][0]["command"] for g in data["hooks"]["SessionStart"][1:]] == [
        f"{fake_sqr} hook session-start{suffix} --agent claude" for suffix in ("", "-2", "-3", "-4")
    ]
    assert data["hooks"]["PreCompact"][0]["hooks"][0]["command"] == (
        f"{fake_sqr} hook pre-compact --agent claude"
    )
    assert data["hooks"]["SessionEnd"][0]["matcher"] == "*"
    assert len(backups()) == 1 and json.loads(backups()[0].read_text(encoding="utf-8")) == ORIGINAL
    assert (paths.claude_dir() / "commands" / "checkout.md").exists()
    assert not (paths.claude_dir() / "commands" / "handoff.md").exists()
    assert user_cmd.read_text(encoding="utf-8") == "my own checkin\n"  # not ours: left alone
    assert "not managed" in r.stdout

    # Idempotent.
    before = settings_file().read_text(encoding="utf-8")
    assert run("install").exit_code == 0
    assert settings_file().read_text(encoding="utf-8") == before
    assert len(backups()) == 1

    r = run("uninstall")
    assert r.exit_code == 0, r.stderr
    assert load() == ORIGINAL
    assert not (paths.claude_dir() / "commands" / "checkout.md").exists()
    assert not (paths.claude_dir() / "commands" / "handoff.md").exists()
    assert user_cmd.read_text(encoding="utf-8") == "my own checkin\n"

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
        assert install.MARKER in (paths.claude_dir() / "commands" / f"{name}.md").read_text(
            encoding="utf-8"
        )
    assert run("uninstall").exit_code == 0
    assert load() == {}


def test_invalid_json_aborts(run: Run) -> None:
    settings_file().parent.mkdir(parents=True)
    settings_file().write_text("{ nope", encoding="utf-8")
    r = run("install")
    assert r.exit_code == 1 and "not valid JSON" in " ".join(r.stderr.split())
    assert settings_file().read_text(encoding="utf-8") == "{ nope"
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
    edited.write_text(edited.read_text() + "\nmy extra line\n", encoding="utf-8")
    r = run("uninstall")
    assert r.exit_code == 0, r.stderr
    assert edited.exists() and "my extra line" in edited.read_text(encoding="utf-8")
    assert "Kept" in r.stdout and "edited" in r.stdout
    assert not (paths.claude_dir() / "commands" / "checkout.md").exists()


def test_uninstall_keeps_user_formatting(run: Run) -> None:
    text = '{\n    "zeta": 1,\n    "alpha": {"b": 2},\n    "hooks": {}\n}\n'
    settings_file().parent.mkdir(parents=True)
    settings_file().write_text(text, encoding="utf-8")
    assert run("install").exit_code == 0
    data = load()
    assert list(data) == ["zeta", "alpha", "hooks"]
    assert (
        settings_file().read_text(encoding="utf-8").startswith('{\n    "zeta": 1,\n    "alpha": {')
    )
    assert run("uninstall").exit_code == 0
    assert list(load()) == ["zeta", "alpha"]
    assert settings_file().read_text(encoding="utf-8").startswith('{\n    "zeta": 1,\n')


def test_uninstall_without_changes_does_not_rewrite(run: Run) -> None:
    text = '{"b":1,   "a":2}'
    settings_file().parent.mkdir(parents=True)
    settings_file().write_text(text, encoding="utf-8")
    assert run("uninstall").exit_code == 0
    assert settings_file().read_text(encoding="utf-8") == text
    assert not backups()


def test_user_prompt_submit_hook_installed_without_matcher_and_removed(
    run: Run, fake_sqr: Path
) -> None:
    seed()
    assert run("install").exit_code == 0
    group = load()["hooks"]["UserPromptSubmit"][0]
    assert group == {
        "hooks": [
            {"type": "command", "command": f"{fake_sqr} hook user-prompt-submit --agent claude"}
        ]
    }
    assert run("uninstall").exit_code == 0
    assert "UserPromptSubmit" not in load().get("hooks", {})


def test_install_updates_outdated_managed_command(run: Run) -> None:
    target = paths.claude_dir() / "commands" / "checkin.md"
    target.parent.mkdir(parents=True)
    target.write_text("<!-- sqr:managed -->\nold version\n", encoding="utf-8")
    assert run("install").exit_code == 0
    assert target.read_text(encoding="utf-8") == install._template("checkin")


# --- refresh / is_outdated -------------------------------------------------------------


def old_install() -> Path:
    """An older install: old checkin.md, no UserPromptSubmit hook, plus the user's own files."""
    data = copy.deepcopy(ORIGINAL)
    for event, matcher, name, timeout in install.HOOK_SPECS:
        if event != "UserPromptSubmit":
            data["hooks"].setdefault(event, []).append(
                install._group(matcher, f"sqr hook {name}", timeout)
            )
    seed(data)
    cmds = paths.claude_dir() / "commands"
    cmds.mkdir()
    (cmds / "checkin.md").write_text(f"{install.MARKER}\nold checkin\n", encoding="utf-8")
    (cmds / "mine.md").write_text("my own command\n", encoding="utf-8")
    return cmds


def test_refresh_nothing_installed(run: Run) -> None:
    r = run("install", "--refresh")
    assert r.exit_code == 0
    assert "nothing to refresh" in r.stderr
    assert not paths.claude_dir().exists()
    assert not install.is_installed()


def test_refresh_ignores_user_only_files(run: Run) -> None:
    seed()
    cmds = paths.claude_dir() / "commands"
    cmds.mkdir()
    (cmds / "checkin.md").write_text("my own\n", encoding="utf-8")
    r = run("install", "--refresh")
    assert r.exit_code == 0
    assert load() == ORIGINAL
    assert (cmds / "checkin.md").read_text(encoding="utf-8") == "my own\n"
    assert not backups()


def test_refresh_updates_old_install_then_is_idempotent(run: Run) -> None:
    cmds = old_install()
    assert install.is_outdated()
    r = run("install", "--refresh")
    assert r.exit_code == 0, r.stderr
    assert "Claude Code: hooks, commands and instructions updated." in r.stdout
    data = load()
    assert data["hooks"]["UserPromptSubmit"][0]["hooks"][0]["command"].endswith(
        "user-prompt-submit --agent claude"
    )
    assert data["hooks"]["SessionStart"][0] == USER_HOOK
    assert data["hooks"]["Stop"] == ORIGINAL["hooks"]["Stop"]
    assert (cmds / "checkin.md").read_text(encoding="utf-8") == install._template("checkin")
    assert (cmds / "checkout.md").exists()
    assert (cmds / "mine.md").read_text(encoding="utf-8") == "my own command\n"
    assert len(backups()) == 1
    assert not install.is_outdated()

    r2 = run("install", "--refresh")
    assert "Claude Code: everything is up to date." in r2.stdout
    assert len(backups()) == 1


def test_is_outdated_false_when_not_installed_or_current(run: Run) -> None:
    assert not install.is_outdated()
    run("install")
    assert install.is_installed()
    assert not install.is_outdated()


def test_missing_command_file_is_outdated_and_refreshed(run: Run) -> None:
    assert run("install").exit_code == 0
    out = paths.claude_dir() / "commands" / "checkout.md"
    out.unlink()
    assert install.is_outdated()
    assert run("install", "--refresh").exit_code == 0
    assert out.exists() and not install.is_outdated()


# --- #106: absolute paths ------------------------------------------------------------------------


def test_sqr_command_forms(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(install, "sqr_path", REAL_SQR_PATH)
    exe = tmp_path / "a b" / SQR_EXE
    exe.parent.mkdir()
    exe.write_text("", encoding="utf-8")
    monkeypatch.setattr("sys.argv", [str(exe), "install"])
    assert install.sqr_command() == f'"{exe.as_posix()}"'  # quoted: has a space
    plain = tmp_path / "plainbin" / SQR_EXE
    plain.parent.mkdir()
    plain.write_text("", encoding="utf-8")
    plain.chmod(0o755)
    monkeypatch.setattr("sys.argv", [str(plain)])
    assert install.sqr_command() == plain.as_posix()
    # argv[0] is something else: fall back to PATH, then to python -m sqr
    monkeypatch.setattr("sys.argv", ["pytest"])
    monkeypatch.setenv("PATH", str(plain.parent))
    assert install.sqr_command() == plain.as_posix()
    monkeypatch.setenv("PATH", str(tmp_path / "nothing"))
    assert install.sqr_command().endswith(" -m sqr")


@pytest.mark.skipif(sys.platform.startswith("win"), reason="symlinks need privileges on Windows")
def test_symlink_is_not_resolved(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(install, "sqr_path", REAL_SQR_PATH)
    real = tmp_path / "tools" / "sqr"
    real.parent.mkdir()
    real.write_text("", encoding="utf-8")
    link = tmp_path / "linkbin" / "sqr"
    link.parent.mkdir()
    link.symlink_to(real)
    monkeypatch.setattr("sys.argv", [str(link)])
    assert install.sqr_command() == str(link)


@pytest.mark.parametrize(
    ("command", "expected"),
    [
        ("sqr hook session-start", ("session-start", "sqr")),
        ("/home/me/.local/bin/sqr hook session-end", ("session-end", "/home/me/.local/bin/sqr")),
        ('"/Users/me/My Tools/sqr" hook pre-compact', ("pre-compact", "/Users/me/My Tools/sqr")),
        ("python -m sqr hook user-prompt-submit", ("user-prompt-submit", "python")),
        ('"/usr/bin/python 3" -m sqr hook session-start', ("session-start", "/usr/bin/python 3")),
        ("echo sqr hook session-start", None),
        ("sqr hook nonsense", None),
        ("sqr hook session-start --extra", None),
        ("mysqr hook session-start", None),
    ],
)
def test_parse_hook(command: str, expected: tuple[str, str] | None) -> None:
    assert install.parse_hook(command) == expected


def mixed_install() -> None:
    """Every old form at once, one of them inside the user's own group."""
    data = {
        "hooks": {
            "SessionStart": [
                {
                    "matcher": "startup|resume|clear",
                    "hooks": [
                        {"type": "command", "command": "echo mine"},
                        {"type": "command", "command": "sqr hook session-start", "timeout": 10},
                    ],
                },
                {
                    "matcher": "startup",
                    "hooks": [{"type": "command", "command": "python -m sqr hook session-start"}],
                },
            ],
            "SessionEnd": [
                {"hooks": [{"type": "command", "command": '"/gone/My Tools/sqr" hook session-end'}]}
            ],
            "PreCompact": [
                {"matcher": "*", "hooks": [{"type": "command", "command": "sqr hook pre-compact"}]},
                {"matcher": "*", "hooks": [{"type": "command", "command": "sqr hook pre-compact"}]},
            ],
        }
    }
    seed(data)


def all_hook_commands(data: dict) -> list[str]:
    return [h["command"] for groups in data["hooks"].values() for g in groups for h in g["hooks"]]


def test_refresh_rewrites_every_old_form_in_place(run: Run, fake_sqr: Path) -> None:
    mixed_install()
    assert install.is_outdated()
    assert run("install", "--refresh").exit_code == 0
    data = load()
    cmds = all_hook_commands(data)
    ours = [c for c in cmds if c != "echo mine"]
    assert sorted(ours) == sorted(f"{fake_sqr} hook {n} --agent claude" for n in install.HOOK_NAMES)
    # the user's group keeps its own matcher; ours moved to groups of their own with `compact`
    groups = data["hooks"]["SessionStart"]
    assert groups[0] == {
        "matcher": "startup|resume|clear",
        "hooks": [{"type": "command", "command": "echo mine"}],
    }
    assert all(g["matcher"] == "startup|resume|clear|compact" for g in groups[1:])
    assert len(groups) == 5  # the duplicate group is gone
    assert len(data["hooks"]["PreCompact"]) == 1
    assert not install.is_outdated()
    before = settings_file().read_text(encoding="utf-8")
    assert run("install", "--refresh").exit_code == 0
    assert settings_file().read_text(encoding="utf-8") == before


def test_uninstall_removes_every_form(run: Run) -> None:
    mixed_install()
    assert run("uninstall").exit_code == 0
    assert all_hook_commands(load()) == ["echo mine"]


def test_is_outdated_for_bare_and_missing_file(run: Run, fake_sqr: Path) -> None:
    assert run("install").exit_code == 0
    assert not install.is_outdated()
    fake_sqr.unlink()  # sqr was moved or removed
    assert install.is_outdated()
    fake_sqr.write_text("", encoding="utf-8")
    data = load()
    data["hooks"]["SessionEnd"][0]["hooks"][0]["command"] = "sqr hook session-end"
    settings_file().write_text(json.dumps(data), encoding="utf-8")
    assert install.is_outdated()  # bare form


def test_install_after_move_points_at_new_path(
    run: Run, fake_sqr: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    assert run("install").exit_code == 0
    new = tmp_path / "new" / "sqr"
    new.parent.mkdir()
    new.write_text("", encoding="utf-8")
    fake_sqr.unlink()
    monkeypatch.setattr(install, "sqr_path", lambda: str(new))
    assert run("install", "--refresh").exit_code == 0
    assert set(all_hook_commands(load())) == {
        f"{new} hook {n} --agent claude" for n in install.HOOK_NAMES
    }


# --- old /handoff commands -----------------------------------------------------------------------


def put_old(name: str, version: str) -> Path:
    cmds = paths.claude_dir() / "commands"
    cmds.mkdir(parents=True, exist_ok=True)
    target = cmds / f"{name}.md"
    target.write_bytes((OLD / f"{name}.{version}.md").read_bytes())
    return target


def test_shipped_old_hashes_match_the_fixtures() -> None:
    import hashlib

    for name, version in (("handoff", "v1"), ("handoff", "v2"), ("handoff-pull", "v1")):
        digest = hashlib.sha256((OLD / f"{name}.{version}.md").read_bytes()).hexdigest()
        assert digest in install.SHIPPED_OLD_HASHES[name]


@pytest.mark.parametrize("command", ["install", "refresh", "uninstall"])
def test_unedited_old_handoff_files_are_deleted(run: Run, command: str) -> None:
    run("install")
    a = put_old("handoff", "v1")
    b = put_old("handoff-pull", "v1")
    assert install.is_outdated()
    args = {"install": ["install"], "refresh": ["install", "--refresh"], "uninstall": ["uninstall"]}
    r = run(*args[command])
    assert r.exit_code == 0, r.stderr
    assert not a.exists() and not b.exists()
    assert "old /handoff" in r.stdout
    assert not list((paths.claude_dir() / "commands").glob("*.sqr-old*"))


def test_second_shipped_version_is_deleted_too(run: Run) -> None:
    run("install")
    a = put_old("handoff", "v2")
    assert run("install", "--refresh").exit_code == 0
    assert not a.exists()


def test_edited_old_handoff_is_renamed_and_reported(run: Run) -> None:
    run("install")
    a = put_old("handoff", "v2")
    a.write_text(a.read_text() + "\nmy own rule\n", encoding="utf-8")
    r = run("install", "--refresh")
    assert r.exit_code == 0, r.stderr
    assert not a.exists()
    kept = a.with_name("handoff.md.sqr-old")
    assert "my own rule" in kept.read_text(encoding="utf-8")
    assert "handoff.md.sqr-old" in r.stdout and "edited" in r.stdout
    assert not install.is_outdated()
    # a second one does not overwrite the first copy
    b = put_old("handoff", "v2")
    b.write_text(b.read_text() + "\nanother edit\n", encoding="utf-8")
    assert run("install").exit_code == 0
    assert a.with_name("handoff.md.sqr-old-2").exists() and kept.exists()


def test_old_handoff_without_marker_is_left_alone(run: Run) -> None:
    run("install")
    cmds = paths.claude_dir() / "commands"
    (cmds / "handoff.md").write_text("my own handoff command\n", encoding="utf-8")
    for args in (["install"], ["install", "--refresh"], ["uninstall"]):
        assert run(*args).exit_code == 0
        assert (cmds / "handoff.md").read_text(encoding="utf-8") == "my own handoff command\n"
        run("install")
    assert not list(cmds.glob("*.sqr-old*"))


def test_old_update_refresh_does_everything(run: Run) -> None:
    """`sqr update` of the previous version runs `install --refresh` of the new one."""
    mixed_install()
    put_old("handoff", "v2")
    put_old("handoff-pull", "v1")
    cmds = paths.claude_dir() / "commands"
    (cmds / "checkin.md").write_text(f"{install.MARKER}\nold\n", encoding="utf-8")
    r = run("install", "--refresh")
    assert r.exit_code == 0, r.stderr
    assert not (cmds / "handoff.md").exists() and not (cmds / "handoff-pull.md").exists()
    assert (cmds / "checkin.md").read_text(encoding="utf-8") == install._template("checkin")
    assert (cmds / "checkout.md").exists()
    assert not install.is_outdated()


def test_checkout_template_quotes_the_note_safely() -> None:
    text = install._template("checkout")
    assert '"$ARGUMENTS"' not in text and "Never paste it into double quotes" in text
    assert "Leave the note argument out when my note is empty" in text


def test_a_0_1_install_is_outdated_and_refresh_adds_the_new_hooks(run: Run, fake_sqr: Path) -> None:
    """The 0.1.0 shape: one session-start hook without `compact`."""
    seed(
        {
            "hooks": {
                "SessionStart": [
                    {
                        "matcher": "startup|resume|clear",
                        "hooks": [{"type": "command", "command": f"{fake_sqr} hook session-start"}],
                    }
                ],
                "PreCompact": [
                    {
                        "matcher": "*",
                        "hooks": [{"type": "command", "command": f"{fake_sqr} hook pre-compact"}],
                    }
                ],
                "SessionEnd": [
                    {
                        "matcher": "*",
                        "hooks": [{"type": "command", "command": f"{fake_sqr} hook session-end"}],
                    }
                ],
                "UserPromptSubmit": [
                    {
                        "hooks": [
                            {"type": "command", "command": f"{fake_sqr} hook user-prompt-submit"}
                        ]
                    }
                ],
            }
        }
    )
    assert install.is_outdated()
    assert run("install", "--refresh").exit_code == 0
    cmds = all_hook_commands(load())
    assert sorted(cmds) == sorted(f"{fake_sqr} hook {n} --agent claude" for n in install.HOOK_NAMES)
    assert "session-start-4" in install.HOOK_NAMES
    assert not install.is_outdated()
    assert run("uninstall").exit_code == 0
    assert "hooks" not in load()


def test_parse_hook_takes_digits() -> None:
    assert install.parse_hook("/x/sqr hook session-start-3") == ("session-start-3", "/x/sqr")
    assert install.parse_hook("/x/sqr hook session-start-9") is None


def test_refresh_replaces_an_unmodified_023_checkout(run: Run) -> None:
    from pathlib import Path

    assert run("install").exit_code == 0
    out = paths.claude_dir() / "commands" / "checkout.md"
    old = (Path(__file__).parent / "old_commands" / "checkout.v0.2.3.md").read_text(
        encoding="utf-8"
    )
    assert "## For the team" not in old
    out.write_text(old, encoding="utf-8")
    assert install.is_outdated()
    assert run("install", "--refresh").exit_code == 0
    assert "## For the team" in out.read_text(encoding="utf-8")
    assert not install.is_outdated()
