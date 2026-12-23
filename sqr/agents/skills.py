"""The shared skills `checkin` and `checkout` in ~/.agents/skills, read by Codex, Copilot CLI and
Gemini CLI. Whoever sets up Codex or Copilot writes them; they go away only when neither is set
up anymore. With COPILOT_HOME set, Copilot does not read ~/.agents/skills, so its adapter also
keeps a copy in $COPILOT_HOME/skills.

Each skill folder holds SKILL.md (with `disable-model-invocation: true`) and
agents/openai.yaml (Codex: no implicit invocation): the model never starts them on its own."""

import contextlib
from pathlib import Path

from sqr import paths
from sqr.agents import files, texts
from sqr.agents.base import Result

YAML_MARKER = "# sqr:managed"
OPENAI_YAML = f"{YAML_MARKER}\npolicy:\n  allow_implicit_invocation: false\n"


def skill_file(name: str, root: Path | None = None) -> Path:
    return (root or paths.agents_skills_dir()) / name / "SKILL.md"


def yaml_file(name: str, root: Path | None = None) -> Path:
    return skill_file(name, root).parent / "agents" / "openai.yaml"


def _ours(path: Path) -> bool:
    return files.has_marker(path, texts.MARKER)


def _yaml_ours(path: Path) -> bool:
    return files.has_marker(path, YAML_MARKER)


def write(result: Result, root: Path | None = None) -> None:
    """Create or refresh the skills. A SKILL.md without our marker is left alone (skipped)."""
    for name in texts.COMMAND_NAMES:
        target = skill_file(name, root)
        if target.exists() and not _ours(target):
            result.skipped.append(target)
            continue
        text = texts.skill_text(name)
        if not (target.exists() and files.read_text(target) == text):
            files.write_text(target, text)
            result.written.append(target)
        policy = yaml_file(name, root)
        if policy.exists() and not _yaml_ours(policy):
            result.skipped.append(policy)
        elif not (policy.exists() and files.read_text(policy) == OPENAI_YAML):
            files.write_text(policy, OPENAI_YAML)
            if target not in result.written:
                result.written.append(policy)


def remove(result: Result, root: Path | None = None) -> None:
    """Delete our skills (an edited one is kept and reported as skipped)."""
    for name in texts.COMMAND_NAMES:
        target = skill_file(name, root)
        if not (target.exists() and _ours(target)):
            continue
        if files.read_text(target) != texts.skill_text(name):
            result.skipped.append(target)
            continue
        target.unlink()
        result.removed.append(target)
        policy = yaml_file(name, root)
        if policy.exists() and _yaml_ours(policy):
            policy.unlink()
        with contextlib.suppress(OSError):
            policy.parent.rmdir()
        with contextlib.suppress(OSError):
            target.parent.rmdir()
    # The skills folder (and ~/.agents) go too, but only when nothing else is in them.
    folder = root or paths.agents_skills_dir()
    with contextlib.suppress(OSError):
        folder.rmdir()
        if root is None:
            folder.parent.rmdir()


def present() -> bool:
    return any(skill_file(n).exists() and _ours(skill_file(n)) for n in texts.COMMAND_NAMES)


def is_current(root: Path | None = None) -> bool:
    for name in texts.COMMAND_NAMES:
        target = skill_file(name, root)
        if not target.exists():
            return False
        if _ours(target) and files.read_text(target) != texts.skill_text(name):
            return False
        policy = yaml_file(name, root)
        if not policy.exists() or (_yaml_ours(policy) and files.read_text(policy) != OPENAI_YAML):
            return False
    return True
