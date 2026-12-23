"""The shared skills `checkin` and `checkout` in ~/.agents/skills, read by Codex and Copilot CLI.
Whoever sets up either one writes them; they go away only when neither is set up anymore."""

import contextlib
from pathlib import Path

from sqr import paths
from sqr.agents import files, texts
from sqr.agents.base import Result


def skill_file(name: str) -> Path:
    return paths.agents_skills_dir() / name / "SKILL.md"


def _ours(path: Path) -> bool:
    return files.has_marker(path, texts.MARKER)


def write(result: Result) -> None:
    """Create or refresh the skills. A SKILL.md without our marker is left alone (skipped)."""
    for name in texts.COMMAND_NAMES:
        target = skill_file(name)
        if target.exists() and not _ours(target):
            result.skipped.append(target)
            continue
        text = texts.skill_text(name)
        if target.exists() and files.read_text(target) == text:
            continue
        files.write_text(target, text)
        result.written.append(target)


def remove(result: Result) -> None:
    """Delete our skills (an edited one is kept and reported as skipped)."""
    for name in texts.COMMAND_NAMES:
        target = skill_file(name)
        if not (target.exists() and _ours(target)):
            continue
        if files.read_text(target) != texts.skill_text(name):
            result.skipped.append(target)
            continue
        target.unlink()
        result.removed.append(target)
        with contextlib.suppress(OSError):
            target.parent.rmdir()


def present() -> bool:
    return any(skill_file(n).exists() and _ours(skill_file(n)) for n in texts.COMMAND_NAMES)


def is_current() -> bool:
    for name in texts.COMMAND_NAMES:
        target = skill_file(name)
        if not target.exists():
            return False
        if _ours(target) and files.read_text(target) != texts.skill_text(name):
            return False
    return True
