"""Copilot CLI: our own hooks file $COPILOT_HOME/hooks/sqr.json (camelCase events), skills in
~/.agents/skills (typed `/checkin`), rules in $COPILOT_HOME/copilot-instructions.md."""

import contextlib
import json
import os
from pathlib import Path
from typing import Any

from sqr import install, paths
from sqr.agents import files, skills, texts
from sqr.agents.base import Adapter, Result

EVENTS = (("sessionStart", "session-start", 10), ("sessionEnd", "session-end", 2))


class CopilotAdapter(Adapter):
    kind = "copilot"
    label = "Copilot CLI"
    binary = "copilot"

    def home(self) -> Path:
        return paths.copilot_home()

    def hooks_path(self) -> Path:
        return self.home() / "hooks" / "sqr.json"

    def rules_path(self) -> Path:
        return self.home() / "copilot-instructions.md"

    def _own_skills_root(self) -> Path | None:
        """$COPILOT_HOME/skills when COPILOT_HOME is set: then Copilot does not read the shared
        ~/.agents/skills, so it gets its own copy."""
        return self.home() / "skills" if os.environ.get("COPILOT_HOME") else None

    def _own_skills_current(self) -> bool:
        root = self._own_skills_root()
        return root is None or skills.is_current(root)

    def hook_fragment(self) -> dict[str, Any]:
        hooks: dict[str, Any] = {}
        for event, name, timeout in EVENTS:
            hooks[event] = [
                {
                    "type": "command",
                    "bash": install.hook_command(name, "copilot"),
                    "powershell": install.hook_command(name, "copilot", "powershell"),
                    "timeoutSec": timeout,
                }
            ]
        return {"version": 1, "hooks": hooks}

    def _hooks_file_state(self) -> str:
        """ "missing", "ours" (every command in it is sqr's) or "foreign"."""
        path = self.hooks_path()
        if not path.exists():
            return "missing"
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return "foreign"
        hooks = data.get("hooks") if isinstance(data, dict) else None
        if not isinstance(hooks, dict) or not hooks:
            return "foreign"
        commands = [
            h.get(key)
            for entries in hooks.values()
            if isinstance(entries, list)
            for h in entries
            if isinstance(h, dict)
            for key in ("bash", "powershell", "command")
            if key in h
        ]
        return "ours" if commands and all(install.parse_hook(c) for c in commands) else "foreign"

    def is_installed(self) -> bool:
        return self._hooks_file_state() == "ours" or files.has_block(self.rules_path())

    def is_outdated(self) -> bool:
        try:
            if not self.is_installed():
                return False
            if self._hooks_file_state() != "ours":
                return True
            data = json.loads(self.hooks_path().read_text(encoding="utf-8"))
            if data != self.hook_fragment():
                return True
            if not files.block_is_current(self.rules_path(), texts.global_block("copilot")):
                return True
            return not (skills.is_current() and self._own_skills_current())
        except Exception:  # noqa: BLE001 - the hooks call this: never raise
            return False

    def install(self) -> Result:
        result = Result()
        state = self._hooks_file_state()
        text = json.dumps(self.hook_fragment(), indent=2, ensure_ascii=False) + "\n"
        if state == "foreign":
            result.skipped.append(self.hooks_path())  # never overwrite a file that is not ours
        elif state == "missing" or self.hooks_path().read_text(encoding="utf-8") != text:
            files.write_text(self.hooks_path(), text)
            result.changed = True
        if files.apply_block(self.rules_path(), texts.global_block("copilot")):
            result.rules.append(self.rules_path())
        skills.write(result)
        if self._own_skills_root():
            skills.write(result, self._own_skills_root())
        return result

    def uninstall(self) -> Result:
        result = Result()
        if self._hooks_file_state() == "ours":
            self.hooks_path().unlink()
            result.removed.append(self.hooks_path())
            with contextlib.suppress(OSError):
                self.hooks_path().parent.rmdir()
        if files.remove_block(self.rules_path()):
            result.rules_removed.append(self.rules_path())
        from sqr.agents import codex

        if self._own_skills_root():
            skills.remove(result, self._own_skills_root())
        if not codex.ADAPTER.is_installed():
            skills.remove(result)
        return result

    def trust_notes(self, result: Result | None = None) -> list[str]:
        if result is not None and not result.anything:
            return []
        return ["Restart Copilot CLI (it loads hooks at startup). Nothing to approve."]

    def hook_output(self, event: str, text: str, title: str | None = None) -> str:
        return json.dumps({"additionalContext": text}, ensure_ascii=False) + "\n"


ADAPTER = CopilotAdapter()
