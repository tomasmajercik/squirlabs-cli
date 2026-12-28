"""What every adapter has in common. Light on purpose: hooks import this."""

import shutil
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

KINDS = ("claude", "codex", "gemini", "copilot", "unknown")
LABELS = {
    "claude": "Claude Code",
    "codex": "Codex",
    "gemini": "Gemini CLI",
    "copilot": "Copilot CLI",
    "unknown": "Terminal",
}


def command_name(kind: str, name: str) -> str:
    """How the user types a sqr command in this agent: `$checkin` in Codex, `/checkin` elsewhere."""
    return f"{'$' if kind == 'codex' else '/'}{name}"


class InstallError(Exception):
    pass


@dataclass
class Result:
    backup: Path | None = None
    changed: bool = False  # the hooks (or settings) file was written
    written: list[Path] = field(default_factory=list)  # commands and skills
    removed: list[Path] = field(default_factory=list)
    skipped: list[Path] = field(default_factory=list)
    renamed: list[tuple[Path, Path]] = field(default_factory=list)  # (old, new)
    rules: list[Path] = field(default_factory=list)  # rules files whose sqr block was written
    rules_removed: list[Path] = field(
        default_factory=list
    )  # our block removed from these (uninstall)
    config_removed: list[Path] = field(default_factory=list)  # our lines removed from these

    @property
    def anything(self) -> bool:
        return bool(
            self.changed
            or self.written
            or self.removed
            or self.renamed
            or self.rules
            or self.rules_removed
            or self.config_removed
        )


@dataclass
class Detection:
    found: bool
    where: str  # "~/.codex", or "codex on PATH"


def which(binary: str) -> str | None:
    """shutil.which, as a function tests can replace."""
    return shutil.which(binary)


def tilde(path: object) -> str:
    return str(path).replace(str(Path.home()), "~", 1)


class Adapter(ABC):
    kind: str
    label: str
    binary: str
    restart_note: str = "Restart it so it loads the hooks."

    def detect(self) -> Detection:
        home = self.home()
        if home.is_dir():
            return Detection(True, tilde(home))
        if which(self.binary):
            return Detection(True, f"{self.binary} on PATH")
        return Detection(False, "")

    @abstractmethod
    def home(self) -> Path: ...

    @abstractmethod
    def hooks_path(self) -> Path: ...

    @abstractmethod
    def is_installed(self) -> bool: ...

    @abstractmethod
    def is_outdated(self) -> bool: ...

    @abstractmethod
    def install(self) -> Result: ...

    @abstractmethod
    def uninstall(self) -> Result: ...

    @abstractmethod
    def hook_fragment(self) -> dict[str, Any]:
        """What `sqr install --print --agent <kind>` shows."""

    def trust_notes(self, result: Result | None = None) -> list[str]:
        """What the user must still do (shown after install; after a refresh only when the hook
        entries changed)."""
        return []

    def refresh_notes(self, result: Result) -> list[str]:
        """What to repeat to the user after `sqr install --refresh` changed something."""
        return []

    def normalize(self, payload: dict[str, Any]) -> dict[str, Any]:
        """The hook's stdin in sqr's own (snake_case) spelling. Never raises."""
        out = dict(payload)
        for camel, snake in (
            ("sessionId", "session_id"),
            ("transcriptPath", "transcript_path"),
            ("hookEventName", "hook_event_name"),
        ):
            if camel in out and snake not in out:
                out[snake] = out[camel]
        tp = out.get("transcript_path")
        if not isinstance(tp, str) or not tp.strip():
            out["transcript_path"] = None
        if out.get("source") == "new":  # Copilot's name for a fresh start
            out["source"] = "startup"
        return out

    def hook_output(self, event: str, text: str, title: str | None = None) -> str:
        """What the hook prints at `event` (SessionStart) for the brief `text`. One JSON object
        for the agents that read JSON; Claude Code prints plain text unless it names the chat."""
        return text
