"""Gemini CLI: hooks under `hooks` in ~/.gemini/settings.json (timeouts in milliseconds), commands
in ~/.gemini/commands/*.toml, rules in ~/.gemini/GEMINI.md. Hooks run in PowerShell on Windows."""

import contextlib
import json
from pathlib import Path
from typing import Any

from sqr import install, paths
from sqr.agents import files, jsonhooks, texts
from sqr.agents.base import Adapter, InstallError, Result

SPECS: list[jsonhooks.Spec] = [
    ("SessionStart", "", "session-start", {"name": "sqr-session-start", "timeout": 10000}),
    ("SessionEnd", "", "session-end", {"name": "sqr-session-end", "timeout": 1000}),
]
CONTEXT_FILE = "AGENTS.md"
TRUST_NOTE = (
    "Gemini runs hooks only in folders you trust: trust the project folder when Gemini asks "
    "(hooks, also sqr's, never run in untrusted folders)."
)


def _command(name: str) -> str:
    return install.hook_command(name, "gemini", "powershell" if paths.is_windows() else "bash")


def _is_ours_file(path: Path) -> bool:
    return files.has_marker(path, texts.TOML_MARKER)


class GeminiAdapter(Adapter):
    kind = "gemini"
    label = "Gemini CLI"
    binary = "gemini"

    def home(self) -> Path:
        return paths.gemini_dir()

    def hooks_path(self) -> Path:
        return self.home() / "settings.json"

    def rules_path(self) -> Path:
        return self.home() / "GEMINI.md"

    def command_path(self, name: str) -> Path:
        return self.home() / "commands" / f"{name}.toml"

    def _merge(self, settings: dict[str, Any]) -> bool:
        hooks = settings.setdefault("hooks", {})
        if not isinstance(hooks, dict):
            raise InstallError(f"`hooks` in {self.hooks_path()} is not an object. Nothing changed.")
        return jsonhooks.merge(
            hooks,
            SPECS,
            command_for=_command,
            parse=install.parse_hook,
            matcher_events=frozenset(),
            where=str(self.hooks_path()),
        )

    def hook_fragment(self) -> dict[str, Any]:
        data: dict[str, Any] = {}
        self._merge(data)
        return data

    # --- context.fileName: make Gemini read AGENTS.md too ---

    def _add_context_file(self, settings: dict[str, Any]) -> bool:
        context = settings.get("context")
        if context is not None and not isinstance(context, dict):
            return False  # not ours to fix
        names = (context or {}).get("fileName")
        listed = [names] if isinstance(names, str) else names
        if isinstance(listed, list) and CONTEXT_FILE in listed:
            return False
        rec = files.record("gemini")
        if rec.get("context_added"):
            # We added it before and the user took it out: respect that, do not add it again.
            return False
        if isinstance(listed, list):
            new = [*listed, CONTEXT_FILE]
        elif names is None:
            new = ["GEMINI.md", CONTEXT_FILE]  # the default is GEMINI.md alone
        else:
            return False
        if context is None:
            context = settings["context"] = {}
        context["fileName"] = new
        files.set_record(
            "gemini",
            {**rec, "context_added": True, "context_before": names, "context_after": new},
        )
        return True

    def _remove_context_file(self, settings: dict[str, Any]) -> bool:
        rec = files.record("gemini")
        if not rec.get("context_added"):
            return False
        context = settings.get("context")
        names = context.get("fileName") if isinstance(context, dict) else None
        if (
            not isinstance(context, dict)
            or not isinstance(names, list)
            or CONTEXT_FILE not in names
        ):
            return False
        before = rec.get("context_before")
        if names == rec.get("context_after"):
            if before is None:
                del context["fileName"]
            else:
                context["fileName"] = before
        else:
            context["fileName"] = [n for n in names if n != CONTEXT_FILE]
        if not context:
            del settings["context"]
        return True

    # --- state ---

    def is_installed(self) -> bool:
        try:
            data = files.load_json_object(self.hooks_path()) or {}
        except InstallError:
            data = {}
        if any(
            install.parse_hook(h.get("command")) for _, _, h in jsonhooks.items(data.get("hooks"))
        ):
            return True
        if files.has_block(self.rules_path()):
            return True
        return any(
            self.command_path(n).exists() and _is_ours_file(self.command_path(n))
            for n in texts.COMMAND_NAMES
        )

    def is_outdated(self) -> bool:
        try:
            if not self.is_installed():
                return False
            data = files.load_json_object(self.hooks_path()) or {}
            probe = json.loads(json.dumps(data))
            if self._merge(probe) or probe != data:
                return True
            if not files.block_is_current(self.rules_path(), texts.global_block("gemini")):
                return True
            for name in texts.COMMAND_NAMES:
                target = self.command_path(name)
                if not target.exists():
                    return True
                if _is_ours_file(target) and files.read_text(target) != texts.gemini_command_text(
                    name
                ):
                    return True
            return False
        except Exception:  # noqa: BLE001 - the hooks call this: never raise
            return False

    def install(self) -> Result:
        result = Result()
        data = files.load_json_object(self.hooks_path())
        existed = data is not None
        data = data if data is not None else {}
        changed = self._merge(data)
        changed = self._add_context_file(data) or changed
        if changed:
            files.save_json(self.hooks_path(), data, existed, result)
        if files.apply_block(self.rules_path(), texts.global_block("gemini")):
            result.rules.append(self.rules_path())
        for name in texts.COMMAND_NAMES:
            target = self.command_path(name)
            if target.exists() and not _is_ours_file(target):
                result.skipped.append(target)
                continue
            text = texts.gemini_command_text(name)
            if target.exists() and files.read_text(target) == text:
                continue
            files.write_text(target, text)
            result.written.append(target)
        return result

    def uninstall(self) -> Result:
        result = Result()
        data = files.load_json_object(self.hooks_path())
        if data is not None:
            changed = jsonhooks.strip(data, install.parse_hook)
            changed = self._remove_context_file(data) or changed
            if changed and data:
                files.save_json(self.hooks_path(), data, True, result)
            elif changed:  # the file held only our settings
                result.backup = files.backup(self.hooks_path())
                self.hooks_path().unlink()
                result.changed = True
            if changed:
                files.set_record("gemini", None)
        if files.remove_block(self.rules_path()):
            result.rules_removed.append(self.rules_path())
        for name in texts.COMMAND_NAMES:
            target = self.command_path(name)
            if not (target.exists() and _is_ours_file(target)):
                continue
            if files.read_text(target) != texts.gemini_command_text(name):
                result.skipped.append(target)
                continue
            target.unlink()
            result.removed.append(target)
        with contextlib.suppress(OSError):
            self.command_path("checkin").parent.rmdir()  # only when empty
        return result

    def trust_notes(self, result: Result | None = None) -> list[str]:
        if result is not None and not result.anything:
            return []
        return ["Restart Gemini CLI so it loads the hooks.", TRUST_NOTE]

    def hook_output(self, event: str, text: str, title: str | None = None) -> str:
        doc = {"hookSpecificOutput": {"hookEventName": event, "additionalContext": text}}
        return json.dumps(doc, ensure_ascii=False) + "\n"


ADAPTER = GeminiAdapter()
