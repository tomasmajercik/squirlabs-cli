"""Adapters for the coding agents sqr works with. Importing this package is cheap: the adapter
modules load on first use (hooks run on every session start)."""

from sqr.agents.base import KINDS, LABELS, Adapter

__all__ = ["KINDS", "LABELS", "Adapter", "all_adapters", "get"]


def all_adapters() -> list[Adapter]:
    """Claude Code, Codex, Gemini CLI, Copilot CLI, in this order."""
    from sqr.agents import claude, codex, copilot, gemini

    return [claude.ADAPTER, codex.ADAPTER, gemini.ADAPTER, copilot.ADAPTER]


def get(kind: str) -> Adapter | None:
    """The adapter for a kind slug (`unknown` has none)."""
    for adapter in all_adapters():
        if adapter.kind == kind:
            return adapter
    return None
