"""The sqr block in a project's AGENTS.md (read by Codex, Gemini CLI and Copilot CLI)."""

from pathlib import Path

from sqr.agents import files, texts

FILE_NAME = "AGENTS.md"


def add(root: Path) -> bool:
    """Add or refresh the block in `root`/AGENTS.md. True when the file changed."""
    return files.apply_block(root / FILE_NAME, texts.project_block())


def remove(root: Path) -> bool:
    """Take the block out (a file that held only our block is deleted). True when it changed."""
    return files.remove_block(root / FILE_NAME)
