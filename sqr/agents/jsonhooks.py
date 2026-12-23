"""Merge sqr's hooks into a Claude-shaped hooks JSON (Claude Code, Codex, Gemini CLI):
`{"<event>": [{"matcher"?, "hooks": [{"type", "command", ...}]}]}`. The user's hooks stay."""

from collections.abc import Callable
from typing import Any

from sqr.agents.base import InstallError

# (event, matcher or "" for none, sqr hook name, keys to keep on the entry besides the command)
Spec = tuple[str, str, str, dict[str, Any]]
Parse = Callable[[object], tuple[str, str] | None]


def group(matcher: str, entry: dict[str, Any]) -> dict[str, Any]:
    g: dict[str, Any] = {"hooks": [entry]}
    if matcher:  # events like UserPromptSubmit or SessionEnd take no matcher
        g = {"matcher": matcher, **g}
    return g


def entry_for(command: str, extra: dict[str, Any]) -> dict[str, Any]:
    return {"type": "command", "command": command, **extra}


def items(hooks: Any) -> list[tuple[str, Any, dict[str, Any]]]:
    """(event, group, hook entry) for every hook entry under `hooks`."""
    out: list[tuple[str, Any, dict[str, Any]]] = []
    if not isinstance(hooks, dict):
        return out
    for event, groups in hooks.items():
        if not isinstance(groups, list):
            continue
        for g in groups:
            inner = g.get("hooks") if isinstance(g, dict) else None
            for h in inner if isinstance(inner, list) else []:
                if isinstance(h, dict):
                    out.append((event, g, h))
    return out


def merge(
    hooks: dict[str, Any],
    specs: list[Spec],
    *,
    command_for: Callable[[str], str],
    parse: Parse,
    matcher_events: frozenset[str],
    where: str,
) -> bool:
    """Make every spec hook present once, in the current form. The first of our entries for a
    hook is rewritten in place, other forms of it are removed. True when something changed."""
    changed = False
    for event, matcher, name, extra in specs:
        groups = hooks.setdefault(event, [])
        if not isinstance(groups, list):
            raise InstallError(f"`hooks.{event}` in {where} is not a list. Nothing was changed.")
        wanted = command_for(name)
        seen = False
        for g in list(groups):
            inner = g.get("hooks") if isinstance(g, dict) else None
            if not isinstance(inner, list):
                continue
            emptied = False
            for h in list(inner):
                parsed = parse(h.get("command")) if isinstance(h, dict) else None
                if parsed is None or parsed[0] != name:
                    continue
                if not seen:
                    wrong = event in matcher_events and (g.get("matcher") or "") != matcher
                    if wrong and len(inner) > 1:
                        # Shared with the user's own hooks: leave their group alone and put
                        # ours in a group of its own (below).
                        inner.remove(h)
                        changed = True
                        continue
                    seen = True
                    if wrong:
                        g["matcher"] = matcher
                        changed = True
                    if h["command"] != wanted:
                        h["command"] = wanted
                        changed = True
                    for key, value in extra.items():
                        if h.get(key) != value:
                            h[key] = value
                            changed = True
                else:
                    inner.remove(h)
                    emptied = changed = True
            if emptied and not inner:
                groups.remove(g)
        if not seen:
            groups.append(group(matcher, entry_for(wanted, extra)))
            changed = True
    return changed


def strip(settings: dict[str, Any], parse: Parse) -> bool:
    """Remove every form of our hooks, from any event; drop `hooks` when nothing is left."""
    hooks = settings.get("hooks")
    if not isinstance(hooks, dict):
        return False
    changed = False
    for event in list(hooks):
        groups = hooks[event]
        if not isinstance(groups, list):
            continue
        kept: list[Any] = []
        for g in groups:
            inner = g.get("hooks") if isinstance(g, dict) else None
            if not isinstance(inner, list) or not any(
                isinstance(h, dict) and parse(h.get("command")) for h in inner
            ):
                kept.append(g)
                continue
            changed = True
            g["hooks"] = [h for h in inner if not (isinstance(h, dict) and parse(h.get("command")))]
            if g["hooks"]:
                kept.append(g)
        if kept:
            hooks[event] = kept
        else:
            del hooks[event]
    if changed and not hooks:
        del settings["hooks"]
    return changed
