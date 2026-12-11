"""Claude Code integration: merge sqr's hooks into settings.json and write slash commands (6.6)."""

import json
import shutil
from dataclasses import dataclass, field
from datetime import datetime
from importlib import resources
from pathlib import Path
from typing import Any

from sqr import paths

MARKER = "<!-- sqr:managed -->"
COMMAND_NAMES = ("checkin", "checkout", "handoff", "handoff-pull")

# (event, matcher, command, timeout)
HOOK_SPECS: list[tuple[str, str, str, int | None]] = [
    ("SessionStart", "startup|resume|clear", "sqr hook session-start", 10),
    ("PreCompact", "*", "sqr hook pre-compact", None),
    ("SessionEnd", "*", "sqr hook session-end", None),
    ("UserPromptSubmit", "", "sqr hook user-prompt-submit", None),  # no matcher
]


class InstallError(Exception):
    pass


@dataclass
class Result:
    backup: Path | None = None
    changed: bool = False
    written: list[Path] = field(default_factory=list)
    removed: list[Path] = field(default_factory=list)
    skipped: list[Path] = field(default_factory=list)


def settings_path() -> Path:
    return paths.claude_dir() / "settings.json"


def _entry(command: str, timeout: int | None) -> dict[str, Any]:
    entry: dict[str, Any] = {"type": "command", "command": command}
    if timeout is not None:
        entry["timeout"] = timeout
    return entry


def _group(matcher: str, command: str, timeout: int | None) -> dict[str, Any]:
    group: dict[str, Any] = {"hooks": [_entry(command, timeout)]}
    if matcher:  # events like UserPromptSubmit take no matcher
        group = {"matcher": matcher, **group}
    return group


def hook_fragment() -> dict[str, Any]:
    """The `{"hooks": {...}}` object that install merges."""
    hooks: dict[str, Any] = {}
    for event, matcher, command, timeout in HOOK_SPECS:
        hooks.setdefault(event, []).append(_group(matcher, command, timeout))
    return {"hooks": hooks}


def _load_settings() -> dict[str, Any] | None:
    """The parsed settings.json, None if missing. Raises InstallError if unusable."""
    path = settings_path()
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise InstallError(
            f"{path} is not valid JSON ({e}). Fix it first; nothing was changed."
        ) from None
    if not isinstance(data, dict):
        raise InstallError(f"{path} is not a JSON object. Nothing was changed.")
    return data


def _hooks_section(settings: dict[str, Any]) -> dict[str, Any]:
    hooks = settings.setdefault("hooks", {})
    if not isinstance(hooks, dict):
        raise InstallError(f"`hooks` in {settings_path()} is not an object. Nothing was changed.")
    return hooks


def _group_commands(group: Any) -> list[str]:
    inner = group.get("hooks") if isinstance(group, dict) else None
    if not isinstance(inner, list):
        return []
    return [h.get("command", "") for h in inner if isinstance(h, dict)]


def _backup(path: Path) -> Path:
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    dest = path.with_name(f"{path.name}.sqr-backup-{stamp}")
    n = 1
    while dest.exists():  # never overwrite an earlier backup made in the same second
        n += 1
        dest = path.with_name(f"{path.name}.sqr-backup-{stamp}-{n}")
    shutil.copy2(path, dest)
    return dest


def _detect_indent(text: str) -> int | str:
    """The indent of the user's file (first indented line), 2 spaces when it can't be told."""
    for line in text.splitlines():
        stripped = line.lstrip(" \t")
        if stripped and stripped != line:
            lead = line[: len(line) - len(stripped)]
            return "\t" if lead.startswith("\t") else len(lead)
    return 2


def _save(settings: dict[str, Any], existed: bool, result: Result) -> None:
    path = settings_path()
    indent: int | str = 2
    if existed:
        indent = _detect_indent(path.read_text(encoding="utf-8"))
        result.backup = _backup(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    # No sort_keys: the user's key order stays as it was.
    path.write_text(
        json.dumps(settings, indent=indent, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    result.changed = True


def _merge_hooks(settings: dict[str, Any]) -> bool:
    hooks = _hooks_section(settings)
    changed = False
    for event, matcher, command, timeout in HOOK_SPECS:
        groups = hooks.setdefault(event, [])
        if not isinstance(groups, list):
            raise InstallError(f"`hooks.{event}` is not a list. Nothing was changed.")
        if any(command in _group_commands(g) for g in groups):
            continue
        groups.append(_group(matcher, command, timeout))
        changed = True
    return changed


def _template(name: str) -> str:
    return (resources.files("sqr") / "templates" / "commands" / f"{name}.md").read_text(
        encoding="utf-8"
    )


def _is_ours(path: Path) -> bool:
    try:
        return MARKER in path.read_text(encoding="utf-8")
    except OSError:
        return False


def _write_commands(result: Result) -> None:
    folder = paths.claude_dir() / "commands"
    for name in COMMAND_NAMES:
        target = folder / f"{name}.md"
        # DECISION: never overwrite a command file we did not write; warn and skip it.
        if target.exists() and not _is_ours(target):
            result.skipped.append(target)
            continue
        text = _template(name)
        if target.exists() and target.read_text(encoding="utf-8") == text:
            continue
        folder.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
        result.written.append(target)


def install() -> Result:
    result = Result()
    settings = _load_settings()
    existed = settings is not None
    settings = settings if settings is not None else {}
    if _merge_hooks(settings):
        _save(settings, existed, result)
    _write_commands(result)
    return result


def _hook_commands(settings: dict[str, Any]) -> set[str]:
    hooks = settings.get("hooks")
    if not isinstance(hooks, dict):
        return set()
    found: set[str] = set()
    for groups in hooks.values():
        if isinstance(groups, list):
            for g in groups:
                found.update(_group_commands(g))
    return found


def _managed_command_files() -> list[Path]:
    """Files in ~/.claude/commands that carry the sqr marker."""
    folder = paths.claude_dir() / "commands"
    try:
        files = sorted(folder.glob("*.md"))
    except OSError:
        return []
    return [f for f in files if _is_ours(f)]


def is_installed() -> bool:
    """True when settings.json has an sqr hook or a command file carries the sqr marker."""
    try:
        settings = _load_settings()
    except InstallError:
        settings = None
    ours = {c for _, _, c, _ in HOOK_SPECS}
    if settings is not None and _hook_commands(settings) & ours:
        return True
    return bool(_managed_command_files())


def is_outdated() -> bool:
    """Installed, but a spec hook is missing or a managed command file is missing or differs.

    Cheap (a few small file reads) and never raises.
    """
    try:
        if not is_installed():
            return False
        settings = _load_settings() or {}
        present = _hook_commands(settings)
        if any(c not in present for _, _, c, _ in HOOK_SPECS):
            return True
        folder = paths.claude_dir() / "commands"
        for name in COMMAND_NAMES:
            target = folder / f"{name}.md"
            if not target.exists() or (
                _is_ours(target) and target.read_text(encoding="utf-8") != _template(name)
            ):
                return True
        return False
    except Exception:
        return False


def refresh() -> Result | None:
    """Re-run the install merge, but only when sqr is already installed. None = not installed."""
    if not is_installed():
        return None
    return install()


def _strip_hooks(settings: dict[str, Any]) -> bool:
    hooks = settings.get("hooks")
    if not isinstance(hooks, dict):
        return False
    ours = {c for _, _, c, _ in HOOK_SPECS}
    changed = False
    for event in [e for e, _, _, _ in HOOK_SPECS]:
        groups = hooks.get(event)
        if not isinstance(groups, list):
            continue
        kept: list[Any] = []
        for group in groups:
            if not any(c in ours for c in _group_commands(group)):
                kept.append(group)
                continue
            changed = True
            group["hooks"] = [
                h for h in group["hooks"] if not (isinstance(h, dict) and h.get("command") in ours)
            ]
            if group["hooks"]:
                kept.append(group)
        if kept:
            hooks[event] = kept
        elif event in hooks:
            del hooks[event]
    if changed and not hooks:
        del settings["hooks"]
    return changed


def uninstall() -> Result:
    result = Result()
    settings = _load_settings()
    if settings is not None and _strip_hooks(settings):
        _save(settings, True, result)
    for name in COMMAND_NAMES:
        target = paths.claude_dir() / "commands" / f"{name}.md"
        if not (target.exists() and _is_ours(target)):
            continue
        if target.read_text(encoding="utf-8") != _template(name):
            result.skipped.append(target)  # the user edited it: keep it
            continue
        target.unlink()
        result.removed.append(target)
    return result
