import hashlib
import os
import re
import shutil
import sys
from importlib import resources
from pathlib import Path
from typing import Any

from sqr import paths
from sqr.agents import files, jsonhooks
from sqr.agents.base import KINDS, InstallError, Result

__all__ = ["InstallError", "Result"]  # re-exported: they used to live here

MARKER = "<!-- sqr:managed -->"
COMMAND_NAMES = ("checkin", "checkout")
# Command files of the old hand-off loop. Install, refresh and uninstall remove them.
OLD_COMMAND_NAMES = ("handoff", "handoff-pull")
# SHA-256 of every version of those files that sqr shipped (`git log -- sqr/templates/commands/`).
SHIPPED_OLD_HASHES: dict[str, frozenset[str]] = {
    "handoff": frozenset(
        {
            "1ad9f015db7365c47fa980316ac71980debf64fc3acbd93c3a97a99bbcc1f73f",
            "e746a9f926ba1a9934ea5b113d8f840775afdc90fc0585fc6268ba91f9371f2b",
        }
    ),
    "handoff-pull": frozenset({"321add3e61b0380e1f3a43d2dcb631da44eacfd903a38de131e3bfc04170a774"}),
}

# (event, matcher, hook name, timeout)
# The SessionStart brief is split over four hooks (Claude Code cuts one hook's output at 10 000
# characters); the last three print nothing when the brief is short. `compact` prints it again.
SESSION_START_MATCHER = "startup|resume|clear|compact"
HOOK_SPECS: list[tuple[str, str, str, int | None]] = [
    ("SessionStart", SESSION_START_MATCHER, "session-start", 10),
    ("SessionStart", SESSION_START_MATCHER, "session-start-2", 10),
    ("SessionStart", SESSION_START_MATCHER, "session-start-3", 10),
    ("SessionStart", SESSION_START_MATCHER, "session-start-4", 10),
    ("PreCompact", "*", "pre-compact", None),
    ("SessionEnd", "*", "session-end", None),
    ("UserPromptSubmit", "", "user-prompt-submit", None),  # no matcher
]
HOOK_NAMES = tuple(name for _, _, name, _ in HOOK_SPECS)


def settings_path() -> Path:
    return paths.claude_dir() / "settings.json"


# --- How hooks call sqr (#106) -------------------------------------------------------------------


def _quote(path: str) -> str:
    """Windows: forward slashes, so Git Bash (which Claude Code uses for hooks), cmd and
    PowerShell all read the path the same way. Quotes only when there is a space."""
    if paths.is_windows():
        path = path.replace("\\", "/")
    return f'"{path}"' if any(c.isspace() for c in path) else path


def sqr_path() -> str | None:
    """The absolute path of the sqr script. Symlinks stay as they are (~/.local/bin/sqr)."""
    argv0 = sys.argv[0] if sys.argv else ""
    if paths.is_windows() and argv0 and not Path(argv0).suffix:
        argv0 += ".exe"  # the launcher may be started as `sqr`
    if argv0 and Path(argv0).name.lower() in ("sqr", "sqr.exe") and Path(argv0).is_file():
        return os.path.abspath(argv0)
    found = shutil.which("sqr")
    return os.path.abspath(found) if found else None


def sqr_command(shell: str = "bash") -> str:
    """What a hook runs: the absolute path of sqr, else `<python> -m sqr`. `shell="powershell"`
    puts the call operator before a quoted path (`& "C:/Program Files/x/sqr.exe" ...`)."""
    exe = sqr_path()
    cmd = _quote(exe) if exe else f"{_quote(sys.executable)} -m sqr"
    return f"& {cmd}" if shell == "powershell" and cmd.startswith('"') else cmd


def hook_command(name: str, agent: str = "claude", shell: str = "bash") -> str:
    return f"{sqr_command(shell)} hook {name} --agent {agent}"


def codex_windows_command(name: str) -> str:
    """Codex's `commandWindows`. Without a space in the path the plain form works in cmd and
    PowerShell alike; with one, a double-quoted path would need `&` in PowerShell and fails in
    cmd, so it goes through `powershell -NoProfile -Command "& '<path>' ..."` (a `'` in the path
    is doubled)."""
    plain = hook_command(name, "codex")
    exe = sqr_path()
    tail = ""
    if exe is None:
        exe, tail = sys.executable, " -m sqr"
    if not any(c.isspace() for c in exe):
        return plain
    quoted = exe.replace("\\", "/").replace("'", "''")
    return f"powershell -NoProfile -Command \"& '{quoted}'{tail} hook {name} --agent codex\""


_HOOK_RE = re.compile(
    r"""^\s*(?:&\s+)?(?P<exe>"[^"]*"|'[^']*'|\S+)(?P<mod>\s+-m\s+sqr)?\s+hook\s+(?P<name>[a-z0-9-]+)"""
    r"""(?:\s+--agent\s+(?P<agent>[a-z]+))?\s*$"""
)


def parse_hook_agent(command: object) -> tuple[str, str, str | None] | None:
    """(hook name, program, agent kind or None for the old form without `--agent`) when `command`
    is one of sqr's hooks in any form: `sqr hook x`, `/abs/sqr hook x --agent codex`,
    `"/with space/sqr" hook x`, `& "C:/a b/sqr.exe" hook x` or `python -m sqr hook x`."""
    if not isinstance(command, str):
        return None
    m = _HOOK_RE.match(command)
    if m is None or m.group("name") not in HOOK_NAMES:
        return None
    agent = m.group("agent")
    if agent is not None and (agent not in KINDS or agent == "unknown"):
        return None
    exe = m.group("exe").strip("\"'")
    if not m.group("mod") and Path(exe.replace("\\", "/")).name.lower() not in ("sqr", "sqr.exe"):
        return None
    return m.group("name"), exe, agent


def parse_hook(command: object) -> tuple[str, str] | None:
    """(hook name, program) for any form of an sqr hook command (see `parse_hook_agent`)."""
    parsed = parse_hook_agent(command)
    return (parsed[0], parsed[1]) if parsed else None


def hook_is_current(command: str, agent: str) -> bool:
    """False for the form without `--agent <agent>` or a program that no longer exists."""
    parsed = parse_hook_agent(command)
    if parsed is None:
        return True
    if parsed[2] != agent:
        return False
    exe = parsed[1]
    if "/" not in exe and "\\" not in exe:
        return False
    return Path(exe).exists()


def _hook_is_current(command: str) -> bool:
    return hook_is_current(command, "claude")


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
    for event, matcher, name, timeout in HOOK_SPECS:
        hooks.setdefault(event, []).append(_group(matcher, hook_command(name), timeout))
    return {"hooks": hooks}


def _load_settings() -> dict[str, Any] | None:
    """The parsed settings.json, None if missing. Raises InstallError if unusable."""
    return files.load_json_object(settings_path())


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


def _save(settings: dict[str, Any], existed: bool, result: Result) -> None:
    files.save_json(settings_path(), settings, existed, result)


def _hook_items(settings: dict[str, Any]) -> list[tuple[str, Any, dict[str, Any]]]:
    """(event, group, hook entry) for every hook entry in settings.json."""
    return jsonhooks.items(settings.get("hooks"))


def _wants_matcher(event: str) -> bool:
    """Only SessionStart's matcher is ours to keep current (it gained `compact`)."""
    return event == "SessionStart"


def _merge_hooks(settings: dict[str, Any]) -> bool:
    """Make every spec hook present once, in the current form. The first of our entries for a
    hook is rewritten in place, the other forms of it are removed, the user's hooks stay."""
    specs: list[jsonhooks.Spec] = [
        (event, matcher, name, {} if timeout is None else {"timeout": timeout})
        for event, matcher, name, timeout in HOOK_SPECS
    ]
    return jsonhooks.merge(
        _hooks_section(settings),
        specs,
        command_for=hook_command,
        parse=parse_hook,
        matcher_events=frozenset({"SessionStart"}),
        where=str(settings_path()),
    )


def _template(name: str) -> str:
    return (resources.files("sqr") / "templates" / "commands" / f"{name}.md").read_text(
        encoding="utf-8"
    )


def _is_ours(path: Path) -> bool:
    try:
        return MARKER in path.read_text(encoding="utf-8")
    except (OSError, ValueError):
        return False


def _commands_dir() -> Path:
    return paths.claude_dir() / "commands"


def _write_commands(result: Result) -> None:
    folder = _commands_dir()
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
        target.write_text(text, encoding="utf-8", newline="\n")
        result.written.append(target)


def _remove_old_commands(result: Result) -> None:
    """Delete /handoff and /handoff-pull when they are sqr's own, unedited files. Edited ones are
    renamed to `<name>.md.sqr-old`. Files without our marker are not touched."""
    for name in OLD_COMMAND_NAMES:
        target = _commands_dir() / f"{name}.md"
        if not (target.is_file() and _is_ours(target)):
            continue
        digest = hashlib.sha256(target.read_bytes()).hexdigest()
        if digest in SHIPPED_OLD_HASHES[name]:
            target.unlink()
            result.removed.append(target)
            continue
        dest = target.with_name(f"{target.name}.sqr-old")
        n = 1
        while dest.exists():
            n += 1
            dest = target.with_name(f"{target.name}.sqr-old-{n}")
        target.rename(dest)
        result.renamed.append((target, dest))


def install() -> Result:
    result = Result()
    settings = _load_settings()
    existed = settings is not None
    settings = settings if settings is not None else {}
    if _merge_hooks(settings):
        _save(settings, existed, result)
    _write_commands(result)
    _remove_old_commands(result)
    return result


def _managed_command_files() -> list[Path]:
    """Files in ~/.claude/commands that carry the sqr marker."""
    try:
        files = sorted(_commands_dir().glob("*.md"))
    except OSError:
        return []
    return [f for f in files if _is_ours(f)]


def is_installed() -> bool:
    """True when settings.json has an sqr hook (in any form) or a command file has our marker."""
    try:
        settings = _load_settings()
    except InstallError:
        settings = None
    if settings is not None and any(
        parse_hook(h.get("command")) for _, _, h in _hook_items(settings)
    ):
        return True
    return bool(_managed_command_files())


def is_outdated() -> bool:
    """Installed, but a hook is missing, in the bare form or points at a file that is gone, or a
    managed command file is missing or differs, or an old managed file is still there.

    Cheap (a few small file reads) and never raises.
    """
    try:
        if not is_installed():
            return False
        settings = _load_settings() or {}
        present: dict[str, list[str]] = {}
        stale_matcher = False
        for event, g, h in _hook_items(settings):
            parsed = parse_hook(h.get("command"))
            if parsed:
                present.setdefault(parsed[0], []).append(h["command"])
                if (
                    _wants_matcher(event)
                    and isinstance(g, dict)
                    and (g.get("matcher") or "") != SESSION_START_MATCHER
                ):
                    stale_matcher = True
        if stale_matcher:
            return True
        for name in HOOK_NAMES:
            cmds = present.get(name)
            if not cmds or not all(_hook_is_current(c) for c in cmds) or len(cmds) > 1:
                return True
        for name in COMMAND_NAMES:
            target = _commands_dir() / f"{name}.md"
            if not target.exists() or (
                _is_ours(target) and target.read_text(encoding="utf-8") != _template(name)
            ):
                return True
        return any(
            (_commands_dir() / f"{n}.md").is_file() and _is_ours(_commands_dir() / f"{n}.md")
            for n in OLD_COMMAND_NAMES
        )
    except Exception:
        return False


def refresh() -> Result | None:
    """Re-run the install merge, but only when sqr is already installed. None = not installed."""
    if not is_installed():
        return None
    return install()


def _strip_hooks(settings: dict[str, Any]) -> bool:
    """Remove every form of our hooks, from any event. The user's hooks stay."""
    return jsonhooks.strip(settings, parse_hook)


def uninstall() -> Result:
    result = Result()
    settings = _load_settings()
    if settings is not None and _strip_hooks(settings):
        _save(settings, True, result)
    for name in COMMAND_NAMES:
        target = _commands_dir() / f"{name}.md"
        if not (target.exists() and _is_ours(target)):
            continue
        if target.read_text(encoding="utf-8") != _template(name):
            result.skipped.append(target)  # the user edited it: keep it
            continue
        target.unlink()
        result.removed.append(target)
    _remove_old_commands(result)
    return result
