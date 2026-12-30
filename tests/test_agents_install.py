"""sqr install / refresh / uninstall for Codex, Gemini CLI and Copilot CLI (and the chooser)."""

import copy
import json
import os
import sys
import tomllib
from collections.abc import Callable
from pathlib import Path

import pytest
from typer.testing import Result

from sqr import install, paths
from sqr.agents import codex, copilot, files, gemini, projectmd, skills, texts
from sqr.commands import setup as setup_cmd

Run = Callable[..., Result]
GOLDEN = Path(__file__).parent / "golden" / "agents"
SQR_TOKEN = "<SQR>"


def golden(name: str, actual: str, fake_sqr: Path) -> None:
    """Compare with tests/golden/agents/<name>; SQR_UPDATE_GOLDEN=1 rewrites the file."""
    text = actual.replace(str(fake_sqr), SQR_TOKEN)
    target = GOLDEN / name
    if os.environ.get("SQR_UPDATE_GOLDEN") == "1":
        target.write_text(text, encoding="utf-8", newline="")
    assert text == target.read_text(encoding="utf-8"), f"{name} differs (SQR_UPDATE_GOLDEN=1)"


def home_files(home: Path) -> dict[str, bytes]:
    """Every file under home except backups and the sqr config dir."""
    out: dict[str, bytes] = {}
    for f in sorted(home.rglob("*")):
        rel = f.relative_to(home).as_posix()
        if f.is_file() and ".sqr-backup-" not in f.name and not rel.startswith(".config/sqr"):
            out[rel] = f.read_bytes()
    return out


def backups(home: Path) -> list[Path]:
    return sorted(home.rglob("*.sqr-backup-*"))


def codex_dir() -> Path:
    return paths.codex_home()


def gemini_settings() -> Path:
    return paths.gemini_dir() / "settings.json"


def copilot_file() -> Path:
    return paths.copilot_home() / "hooks" / "sqr.json"


# --- generated files (golden) ---


def test_golden_codex(run: Run, fake_sqr: Path) -> None:
    assert run("install", "--agent", "codex").exit_code == 0
    golden("codex-hooks.json", (codex_dir() / "hooks.json").read_text(encoding="utf-8"), fake_sqr)
    golden("codex-AGENTS.md", (codex_dir() / "AGENTS.md").read_text(encoding="utf-8"), fake_sqr)
    golden("skill-checkin.md", skills.skill_file("checkin").read_text(encoding="utf-8"), fake_sqr)
    golden("skill-checkout.md", skills.skill_file("checkout").read_text(encoding="utf-8"), fake_sqr)
    golden("skill-openai.yaml", skills.yaml_file("checkin").read_text(encoding="utf-8"), fake_sqr)


def test_golden_gemini(run: Run, fake_sqr: Path) -> None:
    assert run("install", "--agent", "gemini").exit_code == 0
    golden("gemini-settings.json", gemini_settings().read_text(encoding="utf-8"), fake_sqr)
    golden(
        "gemini-GEMINI.md", (paths.gemini_dir() / "GEMINI.md").read_text(encoding="utf-8"), fake_sqr
    )
    for name in ("checkin", "checkout"):
        golden(
            f"gemini-{name}.toml",
            (paths.gemini_dir() / "commands" / f"{name}.toml").read_text(encoding="utf-8"),
            fake_sqr,
        )


def test_golden_copilot(run: Run, fake_sqr: Path) -> None:
    assert run("install", "--agent", "copilot").exit_code == 0
    golden("copilot-sqr.json", copilot_file().read_text(encoding="utf-8"), fake_sqr)
    golden(
        "copilot-instructions.md",
        (paths.copilot_home() / "copilot-instructions.md").read_text(encoding="utf-8"),
        fake_sqr,
    )


def test_golden_project_block(tmp_path: Path, fake_sqr: Path) -> None:
    projectmd.add(tmp_path)
    golden("project-AGENTS.md", (tmp_path / "AGENTS.md").read_text(encoding="utf-8"), fake_sqr)


def test_claude_commands_are_unchanged() -> None:
    """The Claude Code templates are the source of the others and stay as they are."""
    text = texts.template("checkin")
    assert "!`sqr checkin --md --session=${CLAUDE_SESSION_ID} $ARGUMENTS`" in text
    assert text.startswith("---\ndescription: Check in on this project with sqr")


def test_skill_front_matter_is_plain_yaml() -> None:
    for name in texts.COMMAND_NAMES:
        head = texts.skill_text(name).split("---\n")[1]
        lines = head.strip().splitlines()
        assert lines[0] == f"name: {name}"
        assert lines[1].startswith("description: ") and ": " not in lines[1][len("description: ") :]
        assert lines[2] == "disable-model-invocation: true"
        assert len(lines) == 3


def test_gemini_toml_parses_and_keeps_the_text() -> None:
    check = tomllib.loads(texts.gemini_command_text("checkin"))
    assert check["prompt"].startswith("!{sqr checkin --md {{args}}}\n")
    assert "Walk me through it in chat" in check["prompt"]
    assert "$ARGUMENTS" not in check["prompt"] and "${CLAUDE" not in check["prompt"]
    out = tomllib.loads(texts.gemini_command_text("checkout"))
    assert "My note is: {{args}} (empty = none)" in out["prompt"]
    assert "sqr checkout 'my note' --stdin <<'SQR_EOF'" in out["prompt"]
    assert out["prompt"].count("!{") == 0


def test_skills_carry_the_whole_checkout_text() -> None:
    body = texts.skill_text("checkout")
    assert "**Step 3: save it**" in body and "SQR_EOF" in body
    assert texts.MARKER in body
    assert "Run `sqr checkin --md` in the shell" in texts.skill_text("checkin")


# --- install: idempotent, existing content kept, uninstall restores ---


@pytest.mark.parametrize("agent", ["codex", "gemini", "copilot"])
def test_install_twice_changes_nothing(run: Run, home: Path, agent: str) -> None:
    assert run("install", "--agent", agent).exit_code == 0
    before = home_files(home)
    r = run("install", "--agent", agent)
    assert r.exit_code == 0, r.stderr
    assert home_files(home) == before
    assert backups(home) == []
    assert "already in place" in r.stdout


@pytest.mark.parametrize("agent", ["codex", "gemini", "copilot"])
def test_uninstall_leaves_the_home_as_it_was(run: Run, home: Path, agent: str) -> None:
    before = home_files(home)
    assert run("install", "--agent", agent).exit_code == 0
    assert home_files(home) != before
    r = run("uninstall", "--agent", agent)
    assert r.exit_code == 0, r.stderr
    assert home_files(home) == before


def test_install_all_then_uninstall_all(run: Run, home: Path) -> None:
    before = home_files(home)
    assert run("install", "--agent", "claude,codex,gemini,copilot").exit_code == 0
    assert run("uninstall").exit_code == 0
    left = home_files(home)
    # Only Claude's commands/settings can remain as empty shells; nothing of ours is left.
    assert not [k for k in left if k not in before and "sqr" in left[k].decode(errors="ignore")]
    assert not [k for k in left if k.startswith((".agents", ".copilot", ".gemini/commands"))]


def user_hooks_file() -> dict:
    return {
        "hooks": {
            "SessionStart": [{"hooks": [{"type": "command", "command": "echo mine"}]}],
            "Stop": [{"hooks": [{"type": "command", "command": "echo stop"}]}],
        },
        "other": {"keep": True},
    }


def test_codex_keeps_user_hooks_and_rules(run: Run, home: Path) -> None:
    f = codex_dir() / "hooks.json"
    f.parent.mkdir(parents=True)
    original = user_hooks_file()
    f.write_text(json.dumps(original, indent=4), encoding="utf-8")
    rules = codex_dir() / "AGENTS.md"
    rules.write_text("# My rules\n\nBe kind.\n", encoding="utf-8")
    assert run("install", "--agent", "codex").exit_code == 0
    data = json.loads(f.read_text(encoding="utf-8"))
    assert data["other"] == {"keep": True}
    assert data["hooks"]["Stop"] == original["hooks"]["Stop"]
    assert data["hooks"]["SessionStart"][0] == original["hooks"]["SessionStart"][0]
    assert len(data["hooks"]["SessionStart"]) == 2
    assert f.read_text(encoding="utf-8").startswith('{\n    "hooks"')  # the user's indent
    assert len(backups(home)) == 1
    text = rules.read_text(encoding="utf-8")
    assert text.startswith("# My rules\n\nBe kind.\n\n" + files.BLOCK_BEGIN)
    assert run("uninstall", "--agent", "codex").exit_code == 0
    assert json.loads(f.read_text(encoding="utf-8")) == original
    assert rules.read_text(encoding="utf-8") == "# My rules\n\nBe kind.\n"


def test_codex_override_file_wins(run: Run) -> None:
    override = codex_dir() / "AGENTS.override.md"
    override.parent.mkdir(parents=True)
    override.write_text("mine\n", encoding="utf-8")
    assert run("install", "--agent", "codex").exit_code == 0
    assert files.has_block(override) and not (codex_dir() / "AGENTS.md").exists()
    assert run("uninstall", "--agent", "codex").exit_code == 0
    assert override.read_text(encoding="utf-8") == "mine\n"


def test_codex_hook_entry_fields(run: Run, fake_sqr: Path) -> None:
    assert run("install", "--agent", "codex").exit_code == 0
    data = json.loads((codex_dir() / "hooks.json").read_text(encoding="utf-8"))["hooks"]
    start = data["SessionStart"][0]
    assert start["matcher"] == "startup|resume|clear|compact"
    assert start["hooks"][0] == {
        "type": "command",
        "command": f"{fake_sqr} hook session-start --agent codex",
        "timeout": 10,
        "additionalContextLimit": 0,
    }
    end = data["SessionEnd"][0]
    assert "matcher" not in end and end["hooks"][0]["timeout"] == 1


def test_codex_trust_notes_and_features_off(run: Run) -> None:
    r = run("install", "--agent", "codex")
    out = " ".join(r.stdout.split())
    assert "Then type /hooks in Codex and trust the sqr hooks" in out
    assert "$checkin and $checkout" in out and "Unrecognized command" in out
    assert "[permissions.sqr.network]" in out and "approve each sqr command" in out
    assert not (codex_dir() / "config.toml").exists()  # non-interactive: nothing written
    assert "Restart Codex" in out and "switched off" not in out
    (codex_dir() / "config.toml").write_text("[features]\nhooks = false\n", encoding="utf-8")
    out2 = " ".join(run("install", "--agent", "codex").stdout.split())
    assert "switched off" in out2 and "[features] hooks = false" in out2


def test_gemini_settings_and_context_filename(run: Run, home: Path) -> None:
    settings = gemini_settings()
    settings.parent.mkdir(parents=True)
    original = {"theme": "dark", "context": {"fileName": "CONTEXT.md", "x": 1}, "hooks": {}}
    settings.write_text(json.dumps(original, indent=2), encoding="utf-8")
    assert run("install", "--agent", "gemini").exit_code == 0
    data = json.loads(settings.read_text(encoding="utf-8"))
    assert data["context"] == {"fileName": ["CONTEXT.md", "AGENTS.md"], "x": 1}
    assert data["theme"] == "dark"
    assert data["hooks"]["SessionStart"][0]["hooks"][0]["timeout"] == 10000
    assert data["hooks"]["SessionEnd"][0]["hooks"][0]["timeout"] == 1000
    assert data["hooks"]["SessionStart"][0]["hooks"][0]["name"] == "sqr-session-start"
    assert run("install", "--agent", "gemini").exit_code == 0  # nothing added twice
    assert json.loads(settings.read_text(encoding="utf-8")) == data
    assert run("uninstall", "--agent", "gemini").exit_code == 0
    assert json.loads(settings.read_text(encoding="utf-8")) == {
        "theme": "dark",
        "context": {"fileName": "CONTEXT.md", "x": 1},
    }


def test_gemini_context_filename_absent_and_listed(run: Run) -> None:
    assert run("install", "--agent", "gemini").exit_code == 0
    assert json.loads(gemini_settings().read_text(encoding="utf-8"))["context"]["fileName"] == [
        "GEMINI.md",
        "AGENTS.md",
    ]
    assert run("uninstall", "--agent", "gemini").exit_code == 0
    assert not gemini_settings().exists()  # it held only what sqr added


def test_gemini_context_already_lists_agents_md(run: Run) -> None:
    gemini_settings().parent.mkdir(parents=True)
    gemini_settings().write_text(
        json.dumps({"context": {"fileName": ["AGENTS.md"]}}), encoding="utf-8"
    )
    assert run("install", "--agent", "gemini").exit_code == 0
    assert json.loads(gemini_settings().read_text(encoding="utf-8"))["context"]["fileName"] == [
        "AGENTS.md"
    ]
    assert run("uninstall", "--agent", "gemini").exit_code == 0  # not ours: stays
    assert json.loads(gemini_settings().read_text(encoding="utf-8"))["context"]["fileName"] == [
        "AGENTS.md"
    ]


def test_gemini_user_removed_agents_md_stays_removed(run: Run) -> None:
    assert run("install", "--agent", "gemini").exit_code == 0
    data = json.loads(gemini_settings().read_text(encoding="utf-8"))
    data["context"]["fileName"] = ["GEMINI.md"]
    gemini_settings().write_text(json.dumps(data), encoding="utf-8")
    assert run("install", "--agent", "gemini").exit_code == 0
    assert json.loads(gemini_settings().read_text(encoding="utf-8"))["context"]["fileName"] == [
        "GEMINI.md"
    ]


def test_gemini_commands_not_ours_are_skipped(run: Run) -> None:
    mine = paths.gemini_dir() / "commands" / "checkin.toml"
    mine.parent.mkdir(parents=True)
    mine.write_text('prompt = "mine"\n', encoding="utf-8")
    r = run("install", "--agent", "gemini")
    assert r.exit_code == 0
    assert mine.read_text(encoding="utf-8") == 'prompt = "mine"\n'
    assert "not managed by sqr" in " ".join(r.stdout.split())
    assert (paths.gemini_dir() / "commands" / "checkout.toml").exists()
    run("uninstall", "--agent", "gemini")
    assert mine.read_text(encoding="utf-8") == 'prompt = "mine"\n'


def test_gemini_invalid_settings_changes_nothing(run: Run, home: Path) -> None:
    gemini_settings().parent.mkdir(parents=True)
    gemini_settings().write_text("{ // comment\n}", encoding="utf-8")
    r = run("install", "--agent", "gemini")
    assert r.exit_code == 1 and "not valid JSON" in " ".join(r.stderr.split())
    assert gemini_settings().read_text(encoding="utf-8") == "{ // comment\n}"


def test_copilot_file_is_ours_alone(run: Run) -> None:
    foreign = copilot_file()
    foreign.parent.mkdir(parents=True)
    foreign.write_text(
        '{"version": 1, "hooks": {"sessionStart": [{"bash": "echo hi"}]}}\n', encoding="utf-8"
    )
    r = run("install", "--agent", "copilot")
    assert r.exit_code == 0
    assert "not managed by sqr" in " ".join(r.stdout.split())
    assert "echo hi" in foreign.read_text(encoding="utf-8")
    run("uninstall", "--agent", "copilot")
    assert "echo hi" in foreign.read_text(encoding="utf-8")


def test_copilot_hook_fields(run: Run, fake_sqr: Path) -> None:
    assert run("install", "--agent", "copilot").exit_code == 0
    data = json.loads(copilot_file().read_text(encoding="utf-8"))
    assert data["version"] == 1
    start = data["hooks"]["sessionStart"][0]
    assert start["type"] == "command" and start["timeoutSec"] == 10
    assert start["bash"] == start["powershell"] == f"{fake_sqr} hook session-start --agent copilot"
    assert data["hooks"]["sessionEnd"][0]["timeoutSec"] == 2
    assert not (paths.copilot_home() / "hooks" / "sqr.json.sqr-backup").exists()


def test_other_files_in_rules_survive_with_crlf(run: Run) -> None:
    rules = paths.copilot_home() / "copilot-instructions.md"
    rules.parent.mkdir(parents=True)
    rules.write_bytes(b"line one\r\nline two\r\n")
    assert run("install", "--agent", "copilot").exit_code == 0
    raw = rules.read_bytes()
    assert raw.startswith(b"line one\r\nline two\r\n\r\n")
    assert b"\r\n" in raw and b"\n" not in raw.replace(b"\r\n", b"")
    assert run("install", "--agent", "copilot").exit_code == 0
    assert rules.read_bytes() == raw
    assert run("uninstall", "--agent", "copilot").exit_code == 0
    assert rules.read_bytes() == b"line one\r\nline two\r\n"


# --- shared skills ---


def test_skills_stay_until_neither_codex_nor_copilot_is_set_up(run: Run) -> None:
    run("install", "--agent", "codex,copilot")
    assert skills.present()
    run("uninstall", "--agent", "codex")
    assert skills.present()
    run("uninstall", "--agent", "copilot")
    assert not skills.present()
    assert not paths.agents_skills_dir().joinpath("checkin").exists()


def test_foreign_skill_is_not_overwritten(run: Run) -> None:
    mine = skills.skill_file("checkin")
    mine.parent.mkdir(parents=True)
    mine.write_text("---\nname: checkin\n---\nmy own\n", encoding="utf-8")
    r = run("install", "--agent", "codex")
    assert r.exit_code == 0 and "not managed by sqr" in " ".join(r.stdout.split())
    assert mine.read_text(encoding="utf-8").endswith("my own\n")
    assert skills.skill_file("checkout").exists()


def test_edited_skill_is_kept_on_uninstall(run: Run) -> None:
    run("install", "--agent", "codex")
    f = skills.skill_file("checkout")
    f.write_text(f.read_text() + "\nmy addition\n", encoding="utf-8")
    r = run("uninstall", "--agent", "codex")
    assert r.exit_code == 0 and "Kept" in r.stdout
    assert f.exists() and not skills.skill_file("checkin").exists()


# --- managed block ---


def test_block_replace_in_place_and_remove(tmp_path: Path) -> None:
    f = tmp_path / "R.md"
    f.write_text("top\n\n<!-- mine -->\n", encoding="utf-8")
    assert files.apply_block(f, "one\ntwo\n")
    first = f.read_text(encoding="utf-8")
    assert first.startswith("top\n\n<!-- mine -->\n\n" + files.BLOCK_BEGIN)
    f.write_text(first + "\nafter the block\n", encoding="utf-8")
    assert files.apply_block(f, "new\n")
    text = f.read_text(encoding="utf-8")
    assert "one" not in text and "new" in text and text.endswith("\nafter the block\n")
    assert not files.apply_block(f, "new\n")
    assert files.block_is_current(f, "new\n")
    assert files.remove_block(f)
    assert f.read_text(encoding="utf-8") == "top\n\n<!-- mine -->\n\nafter the block\n"


def test_block_only_file_is_deleted(tmp_path: Path) -> None:
    f = tmp_path / "R.md"
    assert files.apply_block(f, "x")
    assert files.remove_block(f)
    assert not f.exists()
    assert not files.remove_block(f)


def test_block_roundtrip_is_exact(tmp_path: Path) -> None:
    for original in ("a\n", "a\n\n", "", "a\nb\n\nc\n"):
        f = tmp_path / "R.md"
        f.write_text(original, encoding="utf-8")
        files.apply_block(f, "x")
        files.remove_block(f)
        assert (f.read_text(encoding="utf-8") if f.exists() else "") == original


# --- the chooser ---


def found(monkeypatch: pytest.MonkeyPatch, *binaries: str) -> None:
    monkeypatch.setattr("sqr.agents.base.which", lambda b: f"/bin/{b}" if b in binaries else None)


def test_install_shows_what_it_found(run: Run, monkeypatch: pytest.MonkeyPatch, home: Path) -> None:
    (home / ".claude").mkdir()
    found(monkeypatch, "codex")
    r = run("install", "--all")
    assert r.exit_code == 0, r.stderr
    out = r.stdout
    assert "1. Claude Code" in out and "found (~/.claude)" in out
    assert "2. Codex" in out and "found (codex on PATH)" in out
    assert "3. Gemini CLI" in out and "not found" in out
    assert "4. Copilot CLI" in out
    assert (codex_dir() / "hooks.json").exists()
    assert (home / ".claude" / "settings.json").exists()
    assert not gemini_settings().exists() and not copilot_file().exists()


def test_non_interactive_picks_claude_and_names_the_others(
    run: Run, monkeypatch: pytest.MonkeyPatch, home: Path
) -> None:
    (home / ".claude").mkdir()
    found(monkeypatch, "codex", "gemini")
    r = run("install")
    out = " ".join(r.stdout.split())
    assert (home / ".claude" / "settings.json").exists()
    assert not (codex_dir() / "hooks.json").exists()
    assert "sqr install --agent codex" in out and "sqr install --agent gemini" in out


def test_non_interactive_prefers_the_calling_agent(
    run: Run, monkeypatch: pytest.MonkeyPatch, home: Path
) -> None:
    (home / ".claude").mkdir()
    found(monkeypatch, "codex")
    monkeypatch.setenv("CODEX_THREAD_ID", "abc")
    run("install")
    assert (codex_dir() / "hooks.json").exists()
    assert not (home / ".claude" / "settings.json").exists()
    assert "sqr install --agent claude" in " ".join(run("install").stdout.split())


def test_non_interactive_nothing_found_is_claude(run: Run, home: Path) -> None:
    assert run("install").exit_code == 0
    assert (home / ".claude" / "settings.json").exists()
    assert not codex_dir().exists()


def test_non_interactive_without_claude_takes_all_found(
    run: Run, monkeypatch: pytest.MonkeyPatch
) -> None:
    found(monkeypatch, "gemini", "copilot")
    run("install")
    assert gemini_settings().exists() and copilot_file().exists()


def test_agent_flag_can_name_an_undetected_agent(run: Run) -> None:
    r = run("install", "--agent", "codex,gemini")
    assert r.exit_code == 0
    assert "Codex was not found here; setting it up anyway." in " ".join(r.stdout.split())
    assert (codex_dir() / "hooks.json").exists() and gemini_settings().exists()


def test_agent_flag_rejects_unknown_names(run: Run) -> None:
    r = run("install", "--agent", "emacs")
    assert r.exit_code == 1 and "Unknown agent 'emacs'" in r.stderr


@pytest.fixture
def tty(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(setup_cmd, "_stdin_is_tty", lambda: True)


@pytest.mark.usefixtures("tty")
def test_interactive_numbers_and_names(run: Run) -> None:
    r = run("install", input="2,gemini\nn\n")
    assert r.exit_code == 0, r.stderr
    assert "Set up sqr for which agents?" in r.stdout
    assert (codex_dir() / "hooks.json").exists() and gemini_settings().exists()
    assert not copilot_file().exists()


@pytest.mark.usefixtures("tty")
def test_interactive_default_is_all_found(run: Run, monkeypatch: pytest.MonkeyPatch) -> None:
    found(monkeypatch, "copilot", "codex")
    run("install", input="\nn\n")
    assert copilot_file().exists() and (codex_dir() / "hooks.json").exists()
    assert not gemini_settings().exists()


@pytest.mark.usefixtures("tty")
def test_interactive_all_and_bad_answer_asks_again(run: Run) -> None:
    r = run("install", input="bogus\nall\nn\n")
    assert "I don't know 'bogus'" in r.stdout
    assert copilot_file().exists() and gemini_settings().exists()


def test_print_per_agent(run: Run, fake_sqr: Path) -> None:
    for agent, adapter in (("codex", codex), ("gemini", gemini), ("copilot", copilot)):
        r = run("install", "--print", "--agent", agent)
        assert r.exit_code == 0
        assert json.loads(r.stdout) == adapter.ADAPTER.hook_fragment()
        assert not (Path.home() / f".{agent}").exists()
    assert json.loads(run("install", "--print").stdout) == install.hook_fragment()


# --- refresh ---


def test_refresh_only_touches_agents_that_are_set_up(run: Run) -> None:
    r = run("install", "--refresh")
    assert "not set up for any agent" in r.stderr
    run("install", "--agent", "codex")
    r = run("install", "--refresh")
    out = r.stdout
    assert "Codex: everything is up to date." in out and "Gemini" not in out
    assert "/hooks" not in out
    assert not gemini_settings().exists()


def test_refresh_rewrites_codex_and_repeats_the_trust_note(run: Run, fake_sqr: Path) -> None:
    run("install", "--agent", "codex")
    f = codex_dir() / "hooks.json"
    data = json.loads(f.read_text(encoding="utf-8"))
    data["hooks"]["SessionStart"][0]["hooks"][0]["command"] = "sqr hook session-start"
    f.write_text(json.dumps(data), encoding="utf-8")
    assert codex.ADAPTER.is_outdated()
    r = run("install", "--refresh")
    assert "Codex: hooks, commands and instructions updated." in r.stdout
    assert "trust the changed sqr hooks again" in " ".join(r.stdout.split())
    assert json.loads(f.read_text(encoding="utf-8"))["hooks"]["SessionStart"][0]["hooks"][0][
        "command"
    ] == (f"{fake_sqr} hook session-start --agent codex")
    assert not codex.ADAPTER.is_outdated()


def test_outdated_when_a_rules_block_or_command_changed(run: Run) -> None:
    run("install", "--agent", "codex,gemini,copilot")
    for adapter in (codex.ADAPTER, gemini.ADAPTER, copilot.ADAPTER):
        assert not adapter.is_outdated()
    rules = codex_dir() / "AGENTS.md"
    rules.write_text(rules.read_text().replace("sqr context", "sqr nothing"), encoding="utf-8")
    assert codex.ADAPTER.is_outdated()
    (paths.gemini_dir() / "commands" / "checkout.toml").unlink()
    assert gemini.ADAPTER.is_outdated()
    copilot_file().write_text(
        copilot_file().read_text().replace("timeoutSec", "timeout"), encoding="utf-8"
    )
    assert copilot.ADAPTER.is_outdated()
    run("install", "--refresh")
    assert not any(a.is_outdated() for a in (codex.ADAPTER, gemini.ADAPTER, copilot.ADAPTER))


def test_is_outdated_never_raises_on_junk() -> None:
    codex_dir().mkdir(parents=True)
    (codex_dir() / "hooks.json").write_text("{nope", encoding="utf-8")
    assert codex.ADAPTER.is_outdated() is False
    assert codex.ADAPTER.is_installed() is False


# --- uninstall chooser ---


def test_uninstall_default_is_every_agent_that_is_set_up(run: Run) -> None:
    run("install", "--agent", "codex,gemini")
    r = run("uninstall")
    assert r.exit_code == 0 and "Acorns returned" in r.stdout
    assert not (codex_dir() / "AGENTS.md").exists() and not gemini_settings().exists()
    assert "Nothing to remove." in run("uninstall").stdout


def test_uninstall_one_agent_keeps_the_others(run: Run) -> None:
    run("install", "--agent", "codex,gemini")
    run("uninstall", "--agent", "gemini")
    assert codex.ADAPTER.is_installed() and not gemini.ADAPTER.is_installed()


# --- AGENTS.md in a project ---


def test_agents_md_command_add_refresh_remove(
    run: Run, home: Path, linked: Callable[[str], None]
) -> None:
    linked("maths")
    target = home / "AGENTS.md"
    target.write_text("# Project\n\nOwn text.\n", encoding="utf-8")
    r = run("agents-md")
    assert r.exit_code == 0 and "written" in r.stdout
    assert target.read_text(encoding="utf-8").startswith(
        "# Project\n\nOwn text.\n\n" + files.BLOCK_BEGIN
    )
    assert "sqr instructions" not in run("agents-md").stdout
    assert "already up to date" in run("agents-md").stdout
    assert run("agents-md", "--remove").exit_code == 0
    assert target.read_text(encoding="utf-8") == "# Project\n\nOwn text.\n"
    assert "Nothing to remove" in run("agents-md", "--remove").stdout


def test_agents_md_needs_a_linked_folder(run: Run) -> None:
    r = run("agents-md")
    assert r.exit_code == 1 and "No project linked" in r.stderr


def test_agents_md_removed_file_when_only_the_block(
    run: Run, home: Path, linked: Callable[[str], None]
) -> None:
    linked("maths")
    run("agents-md")
    assert (home / "AGENTS.md").exists()
    run("agents-md", "--remove")
    assert not (home / "AGENTS.md").exists()


# --- Windows command strings ---


@pytest.fixture
def windows(monkeypatch: pytest.MonkeyPatch) -> Callable[[str], None]:
    monkeypatch.setattr(sys, "platform", "win32")

    def use(exe: str) -> None:
        monkeypatch.setattr(install, "sqr_path", lambda: exe)

    return use


@pytest.mark.parametrize(
    ("exe", "plain", "ps", "cw"),
    [
        (
            "C:\\Users\\me\\.local\\bin\\sqr.exe",
            "C:/Users/me/.local/bin/sqr.exe",
            "C:/Users/me/.local/bin/sqr.exe",
            "C:/Users/me/.local/bin/sqr.exe hook session-start --agent codex",
        ),
        (
            "C:\\Program Files\\sqr\\sqr.exe",
            '"C:/Program Files/sqr/sqr.exe"',
            '& "C:/Program Files/sqr/sqr.exe"',
            "powershell -NoProfile -Command "
            "\"& 'C:/Program Files/sqr/sqr.exe' hook session-start --agent codex\"",
        ),
        (
            "C:\\Users\\O'Neil\\sqr.exe",
            "C:/Users/O'Neil/sqr.exe",
            "C:/Users/O'Neil/sqr.exe",
            "C:/Users/O'Neil/sqr.exe hook session-start --agent codex",
        ),
        (
            "C:\\Users\\O'Neil jr\\sqr.exe",
            '"C:/Users/O\'Neil jr/sqr.exe"',
            '& "C:/Users/O\'Neil jr/sqr.exe"',
            "powershell -NoProfile -Command "
            "\"& 'C:/Users/O''Neil jr/sqr.exe' hook session-start --agent codex\"",
        ),
    ],
)
def test_windows_command_strings(
    windows: Callable[[str], None], exe: str, plain: str, ps: str, cw: str
) -> None:
    windows(exe)
    assert install.hook_command("session-start") == f"{plain} hook session-start --agent claude"
    assert codex.ADAPTER.hook_fragment()["hooks"]["SessionStart"][0]["hooks"][0] == {
        "type": "command",
        "command": f"{plain} hook session-start --agent codex",
        "timeout": 10,
        "additionalContextLimit": 0,
        "commandWindows": cw,
    }
    g = gemini.ADAPTER.hook_fragment()["hooks"]["SessionEnd"][0]["hooks"][0]
    assert g["command"] == f"{ps} hook session-end --agent gemini"
    c = copilot.ADAPTER.hook_fragment()["hooks"]["sessionStart"][0]
    assert c["bash"] == f"{plain} hook session-start --agent copilot"
    assert c["powershell"] == f"{ps} hook session-start --agent copilot"


def test_windows_commands_are_recognised_as_ours(windows: Callable[[str], None]) -> None:
    windows("C:\\Program Files\\sqr\\sqr.exe")
    for cmd in (
        gemini.ADAPTER.hook_fragment()["hooks"]["SessionStart"][0]["hooks"][0]["command"],
        copilot.ADAPTER.hook_fragment()["hooks"]["sessionEnd"][0]["powershell"],
    ):
        assert install.parse_hook(cmd) is not None, cmd


def test_windows_python_fallback_form(
    windows: Callable[[str], None], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(install, "sqr_path", lambda: None)
    monkeypatch.setattr(sys, "executable", "C:\\Program Files\\Python312\\python.exe")
    cmd = gemini.ADAPTER.hook_fragment()["hooks"]["SessionStart"][0]["hooks"][0]["command"]
    assert (
        cmd == '& "C:/Program Files/Python312/python.exe" -m sqr hook session-start --agent gemini'
    )
    assert install.parse_hook(cmd) == ("session-start", "C:/Program Files/Python312/python.exe")


def test_codex_windows_install_writes_command_windows(
    run: Run, windows: Callable[[str], None]
) -> None:
    windows("C:\\x\\sqr.exe")
    run("install", "--agent", "codex")
    entry = json.loads((codex_dir() / "hooks.json").read_text(encoding="utf-8"))["hooks"][
        "SessionEnd"
    ][0]["hooks"][0]
    assert (
        entry["commandWindows"] == entry["command"] == "C:/x/sqr.exe hook session-end --agent codex"
    )
    assert not codex.ADAPTER.is_outdated()


# --- parse_hook ---


@pytest.mark.parametrize(
    ("cmd", "expected"),
    [
        ("sqr hook session-start --agent codex", ("session-start", "sqr", "codex")),
        ("/x/sqr hook session-end --agent claude", ("session-end", "/x/sqr", "claude")),
        ("/x/sqr hook session-end", ("session-end", "/x/sqr", None)),
        (
            '& "C:/a b/sqr.exe" hook session-end --agent gemini',
            ("session-end", "C:/a b/sqr.exe", "gemini"),
        ),
        ("sqr hook session-end --agent emacs", None),
        ("sqr hook session-end --agent unknown", None),
        ("sqr hook session-end --agent codex extra", None),
    ],
)
def test_parse_hook_agent(cmd: str, expected: tuple | None) -> None:
    assert install.parse_hook_agent(cmd) == expected


def test_refresh_moves_claude_hooks_to_the_agent_form(run: Run, fake_sqr: Path) -> None:
    settings = paths.claude_dir() / "settings.json"
    settings.parent.mkdir(parents=True)
    old = {
        "hooks": {
            "SessionEnd": [
                {
                    "matcher": "*",
                    "hooks": [{"type": "command", "command": f"{fake_sqr} hook session-end"}],
                }
            ]
        }
    }
    settings.write_text(json.dumps(old), encoding="utf-8")
    assert install.is_outdated()
    r = run("install", "--refresh")
    assert r.exit_code == 0
    cmds = [
        h["command"]
        for groups in json.loads(settings.read_text(encoding="utf-8"))["hooks"].values()
        for g in groups
        for h in g["hooks"]
    ]
    assert cmds and all(c.endswith("--agent claude") for c in cmds)
    assert not install.is_outdated()


def test_copy_of_helpers_is_deep() -> None:
    assert copy.deepcopy(codex.SPECS) == codex.SPECS


def test_tilde_paths_show_in_output(run: Run, home: Path) -> None:
    out = run("install", "--agent", "copilot").stdout
    assert "~/.copilot/hooks/sqr.json" in out
    assert str(home) not in out


def test_background_checkout_is_for_claude_only(
    run: Run, linked: Callable[[str], None], monkeypatch: pytest.MonkeyPatch
) -> None:
    linked("maths")
    monkeypatch.setenv("CODEX_THREAD_ID", "abc")
    r = run("checkout")
    assert r.exit_code == 1
    assert "works only with Claude Code" in " ".join(r.stderr.split())
    assert "$checkout" in r.stderr
    monkeypatch.delenv("CODEX_THREAD_ID")
    monkeypatch.setenv("GEMINI_CLI", "1")
    assert "/checkout" in run("checkout").stderr
