"""Claude Code: hooks in ~/.claude/settings.json, commands in ~/.claude/commands. The logic lives
in sqr.install (it predates the other adapters); this wraps it."""

from pathlib import Path
from typing import Any

from sqr import install, paths
from sqr.agents.base import Adapter, Result


class ClaudeAdapter(Adapter):
    kind = "claude"
    label = "Claude Code"
    binary = "claude"

    def home(self) -> Path:
        return paths.claude_dir()

    def hooks_path(self) -> Path:
        return install.settings_path()

    def is_installed(self) -> bool:
        return install.is_installed()

    def is_outdated(self) -> bool:
        return install.is_outdated()

    def install(self) -> Result:
        return install.install()

    def uninstall(self) -> Result:
        return install.uninstall()

    def hook_fragment(self) -> dict[str, Any]:
        return install.hook_fragment()

    def trust_notes(self, result: Result | None = None) -> list[str]:
        if result is not None and not result.anything:
            return []  # nothing changed: nothing to restart
        return ["Restart Claude Code (or start a new session) so it loads the hooks."]

    def hook_output(self, event: str, text: str, title: str | None = None) -> str:
        import json

        if not title:
            return text
        doc = {
            "hookSpecificOutput": {
                "hookEventName": event,
                "additionalContext": text,
                "sessionTitle": title,
            }
        }
        return json.dumps(doc, ensure_ascii=False) + "\n"


ADAPTER = ClaudeAdapter()
