"""Codex CLI: hooks in $CODEX_HOME/hooks.json, skills in ~/.agents/skills (typed `$checkin`),
rules in $CODEX_HOME/AGENTS.md."""

import json
import tomllib
from collections.abc import Callable
from pathlib import Path
from typing import Any

from sqr import install, paths
from sqr.agents import codexconfig, files, jsonhooks, skills, texts
from sqr.agents.base import Adapter, InstallError, Result

START_MATCHER = "startup|resume|clear|compact"
# additionalContextLimit 0: without it Codex cuts a hook's text at about 2500 tokens.
# timeout is in seconds.
START_EXTRA: dict[str, Any] = {"timeout": 10, "additionalContextLimit": 0}
END_EXTRA: dict[str, Any] = {"timeout": 1}
SPECS: list[jsonhooks.Spec] = [
    ("SessionStart", START_MATCHER, "session-start", START_EXTRA),
    ("SessionEnd", "", "session-end", END_EXTRA),
]
HOOK_NAMES = tuple(s[2] for s in SPECS)
NETWORK_QUESTION = (
    "Let Codex's shell commands reach the sqr server? This sets a permissions profile in "
    "{config} (shell commands may use the network; file writes stay limited to the project)."
)


def parse_name(command: object) -> str:
    parsed = install.parse_hook(command)
    return parsed[0] if parsed else ""


def _command(name: str) -> str:
    return install.hook_command(name, "codex")


class CodexAdapter(Adapter):
    kind = "codex"
    label = "Codex"
    binary = "codex"

    def home(self) -> Path:
        return paths.codex_home()

    def hooks_path(self) -> Path:
        return self.home() / "hooks.json"

    def rules_files(self) -> list[Path]:
        return [self.home() / "AGENTS.override.md", self.home() / "AGENTS.md"]

    def rules_target(self) -> Path:
        """Codex reads AGENTS.override.md instead of AGENTS.md when it exists."""
        override, plain = self.rules_files()
        return override if override.exists() else plain

    # --- hooks ---

    def _mine(self, command: object) -> bool:
        return install.parse_hook(command) is not None

    def _sync_windows(self, hooks: dict[str, Any]) -> bool:
        """On Windows Codex runs `commandWindows` when it is there: keep it right."""
        if not paths.is_windows():
            return False
        changed = False
        for _, _, h in jsonhooks.items(hooks):
            if not self._mine(h.get("command")):
                continue
            want = install.codex_windows_command(str(parse_name(h["command"])))
            if h.get("commandWindows") != want:
                h["commandWindows"] = want
                changed = True
        return changed

    def _merge(self, data: dict[str, Any]) -> bool:
        hooks = data.setdefault("hooks", {})
        if not isinstance(hooks, dict):
            raise InstallError(f"`hooks` in {self.hooks_path()} is not an object. Nothing changed.")
        changed = jsonhooks.merge(
            hooks,
            SPECS,
            command_for=_command,
            parse=install.parse_hook,
            matcher_events=frozenset({"SessionStart"}),
            where=str(self.hooks_path()),
        )
        return self._sync_windows(hooks) or changed

    def hook_fragment(self) -> dict[str, Any]:
        data: dict[str, Any] = {}
        self._merge(data)
        return data

    def is_installed(self) -> bool:
        try:
            data = files.load_json_object(self.hooks_path()) or {}
        except InstallError:
            data = {}
        if any(self._mine(h.get("command")) for _, _, h in jsonhooks.items(data.get("hooks"))):
            return True
        return any(files.has_block(f) for f in self.rules_files())

    def is_outdated(self) -> bool:
        try:
            if not self.is_installed():
                return False
            data = files.load_json_object(self.hooks_path()) or {}
            probe = json.loads(json.dumps(data))
            if self._merge(probe) or probe != data:
                return True
            if not files.block_is_current(self.rules_target(), texts.global_block("codex")):
                return True
            return not skills.is_current()
        except Exception:  # noqa: BLE001 - the hooks call this: never raise
            return False

    def install(self) -> Result:
        result = Result()
        data = files.load_json_object(self.hooks_path())
        existed = data is not None
        data = data if data is not None else {}
        if self._merge(data):
            files.save_json(self.hooks_path(), data, existed, result)
        target = self.rules_target()
        if files.apply_block(target, texts.global_block("codex")):
            result.rules.append(target)
        skills.write(result)
        return result

    def config_path(self) -> Path:
        return self.home() / "config.toml"

    def network_status(self) -> codexconfig.Status:
        return codexconfig.status(self.config_path())

    def network_setup(self, ask: Callable[[str], bool] | None) -> tuple[str | None, list[str]]:
        """Let Codex's shell commands reach the sqr server. `ask` is None when nobody can answer.
        Returns (what was done, notes for the user)."""
        config = _config_hint(self.home())
        st = self.network_status()
        if st.kind == "ok":
            return None, []
        if st.kind == "other_profile":
            return None, [
                f"Codex shell commands have no network under your permissions profile "
                f"'{st.profile}'. To let `sqr` reach its server, add this to {config} "
                f"(sqr leaves your profile alone), or approve each sqr command when Codex asks:\n"
                + codexconfig.other_profile_hint(st.profile)
            ]
        if st.kind in ("conflict", "unreadable"):
            why = (
                "has a [permissions.sqr] profile that sqr did not write"
                if st.kind == "conflict"
                else "could not be read as TOML"
            )
            return None, [
                f"{config} {why}, so sqr left it alone. To let `sqr` reach its server from "
                "Codex, give your default profile network access, or approve each sqr command "
                "when Codex asks."
            ]
        if (
            ask is not None
            and ask(NETWORK_QUESTION.format(config=config))
            and codexconfig.apply(self.config_path())
        ):
            return (
                f"Codex shell commands may use the network now: permissions profile 'sqr' "
                f"written to {config} (file writes stay limited to the project).",
                [],
            )
        return None, [
            f"To let `sqr` reach its server from Codex's shell, add this to {config}:\n"
            + codexconfig.manual_toml()
            + "\nor approve each sqr command when Codex asks."
        ]

    def uninstall(self) -> Result:
        result = Result()
        if codexconfig.remove(self.config_path()):
            result.config_removed.append(self.config_path())
        data = files.load_json_object(self.hooks_path())
        if data is not None and jsonhooks.strip(data, install.parse_hook):
            if data:
                files.save_json(self.hooks_path(), data, True, result)
            else:  # the file held only our hooks
                result.backup = files.backup(self.hooks_path())
                self.hooks_path().unlink()
                result.changed = True
        for f in self.rules_files():
            if files.remove_block(f):
                result.rules_removed.append(f)
        # The skills stay while Copilot CLI is still set up (it reads them too).
        from sqr.agents import copilot

        if not copilot.ADAPTER.is_installed():
            skills.remove(result)
        return result

    def trust_notes(self, result: Result | None = None) -> list[str]:
        notes = []
        if result is None or result.anything:
            notes = [
                "Restart Codex so it loads the hooks.",
                "Then type /hooks in Codex and trust the sqr hooks "
                "(once; again after sqr changes them).",
                "In Codex, type $checkin and $checkout (not /checkin: Codex says "
                '"Unrecognized command").',
            ]
            if paths.is_windows():
                notes.append(
                    "On Windows, Codex offers to set up its sandbox the first time it starts "
                    "(administrator prompt, takes a few minutes): accept it."
                )
        if _legacy_sandbox_mode(self.home() / "config.toml"):
            notes.append(
                f"{_config_hint(self.home())} sets `sandbox_mode` at the top: with it Codex "
                "uses its "
                "old sandbox settings and ignores the network profile. Remove that line."
            )
        if _hooks_switched_off(self.home() / "config.toml"):
            notes.insert(
                0,
                f"Hooks are switched off in {_config_hint(self.home())} "
                "([features] hooks = false): remove that line, or sqr's hooks will not run.",
            )
        return notes

    def refresh_notes(self, result: Result) -> list[str]:
        if result.changed:  # Codex trusts hooks by hash: a changed entry needs a new review
            return ["Type /hooks in Codex and trust the changed sqr hooks again."]
        return []

    def hook_output(self, event: str, text: str, title: str | None = None) -> str:
        doc = {"hookSpecificOutput": {"hookEventName": event, "additionalContext": text}}
        return json.dumps(doc, ensure_ascii=False) + "\n"


def _config_hint(home: Path) -> str:
    from sqr.agents.base import tilde

    return tilde(home / "config.toml")


def _legacy_sandbox_mode(config: Path) -> bool:
    """A top-level `sandbox_mode` makes Codex use the legacy keys, not default_permissions."""
    try:
        data = tomllib.loads(config.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return "sandbox_mode" in data


def _hooks_switched_off(config: Path) -> bool:
    try:
        data = tomllib.loads(config.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    features = data.get("features")
    if not isinstance(features, dict):
        return False
    return features.get("hooks") is False or features.get("codex_hooks") is False


ADAPTER = CodexAdapter()
