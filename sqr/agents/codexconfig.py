"""Codex's network access for sqr: a permissions profile in $CODEX_HOME/config.toml.

The file is edited as text, so the user's content, comments and order stay byte-for-byte. What we
add is marked, and `remove` takes out exactly that. After writing we parse the result and check it
says what we meant (and nothing else changed); if not, nothing is written.
"""

import copy
import re
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

PROFILE = "sqr"
LINE_TAG = "# sqr"
BLOCK_START = (
    "# sqr: lets Codex's shell commands reach the sqr server. `sqr uninstall` removes this block."
)
BLOCK_END = "# end sqr"
BLOCK_LINES = [
    BLOCK_START,
    "[permissions.sqr]",
    'description = "Workspace writes, plus network for sqr"',
    'extends = ":workspace"',
    "",
    "[permissions.sqr.network]",
    "enabled = true",
    BLOCK_END,
]
DEFAULT_LINE = f'default_permissions = "{PROFILE}"  {LINE_TAG}'
_DEFAULT_RE = re.compile(r'^default_permissions\s*=\s*"sqr"\s*#\s*sqr\s*$')
_HEADER_RE = re.compile(r"^\s*\[")


@dataclass
class Status:
    kind: str  # ok | missing | other_profile | conflict | unreadable
    profile: str = ""  # the user's default_permissions, for other_profile
    has_line: bool = False  # our default_permissions line is there
    has_block: bool = False  # our marked block is there


def manual_toml() -> str:
    top = "# a top-level line, before the first [table]:"
    return "\n".join([top, DEFAULT_LINE, "", "# at the end of the file:", *BLOCK_LINES])


def other_profile_hint(profile: str) -> str:
    if profile.startswith(":"):
        return (
            f'# "{profile}" is a built-in profile with no network: replace your\n'
            f'# default_permissions = "{profile}" line with the first line below.\n' + manual_toml()
        )
    return f"[permissions.{profile}.network]\nenabled = true"


def _eol(text: str) -> str:
    return "\r\n" if "\r\n" in text else "\n"


def _lines(text: str) -> list[str]:
    return text.splitlines()


def _read(config: Path) -> str | None:
    try:
        return config.read_bytes().decode("utf-8")
    except FileNotFoundError:
        return ""
    except (OSError, UnicodeDecodeError):
        return None


def _network_on(data: dict[str, Any], name: str) -> bool:
    perms = data.get("permissions")
    prof = perms.get(name) if isinstance(perms, dict) else None
    net = prof.get("network") if isinstance(prof, dict) else None
    return isinstance(net, dict) and net.get("enabled") is True


def _ours(lines: list[str]) -> tuple[bool, bool]:
    line = any(_DEFAULT_RE.match(x.strip()) for x in lines)
    block = BLOCK_START in lines and BLOCK_END in lines
    return line, block


def status(config: Path) -> Status:
    text = _read(config)
    if text is None:
        return Status("unreadable")
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError:
        return Status("unreadable")
    has_line, has_block = _ours(_lines(text))
    dp = data.get("default_permissions")
    perms = data.get("permissions")
    sqr_defined = isinstance(perms, dict) and PROFILE in perms

    def make(kind: str, profile: str = "") -> Status:
        return Status(kind, profile, has_line, has_block)

    if isinstance(dp, str) and dp:
        if _network_on(data, dp):
            return make("ok")
        if dp == PROFILE:
            return make("conflict")  # ours is named, but there is no network in it
        return make("other_profile", dp)
    if dp is not None:
        return make("unreadable")
    if sqr_defined and not has_block:
        return make("conflict")
    if has_block and not _network_on(data, PROFILE):
        return make("conflict")
    return make("missing")


def _insert_default(lines: list[str], eol: str) -> list[str]:
    for i, line in enumerate(lines):
        if _HEADER_RE.match(line):
            at = i
            while at > 0 and not lines[at - 1].strip():
                at -= 1  # right after the last top-level line, above the blank gap
            if at == 0 or lines[at - 1].lstrip().startswith("#"):
                at = i  # a comment belongs to the table below it
            return [*lines[:at], DEFAULT_LINE, *lines[at:]]
    return [*lines, DEFAULT_LINE]


def _join(lines: list[str], eol: str) -> str:
    return eol.join(lines) + eol if lines else ""


def apply(config: Path) -> bool:
    """Write the profile. False (nothing written) if it is not safe or does not verify."""
    st = status(config)
    if st.kind != "missing":
        return st.kind == "ok"
    text = _read(config)
    assert text is not None
    eol = _eol(text)
    lines = _lines(text)
    add_line = not st.has_line
    add_block = not st.has_block
    if add_line:
        lines = _insert_default(lines, eol)
    if add_block:
        if lines and lines[-1].strip():
            lines.append("")
        lines.extend(BLOCK_LINES)
    new = _join(lines, eol)
    if not _verifies(text, new, add_line, add_block):
        return False
    try:
        config.parent.mkdir(parents=True, exist_ok=True)
        config.write_bytes(new.encode("utf-8"))
    except OSError:
        return False
    return True


def _verifies(old: str, new: str, add_line: bool, add_block: bool) -> bool:
    try:
        before = tomllib.loads(old)
        after = tomllib.loads(new)
    except tomllib.TOMLDecodeError:
        return False
    want = copy.deepcopy(before)
    if add_line:
        want["default_permissions"] = PROFILE
    if add_block:
        want.setdefault("permissions", {})[PROFILE] = {
            "description": "Workspace writes, plus network for sqr",
            "extends": ":workspace",
            "network": {"enabled": True},
        }
    return (
        after == want
        and _network_on(after, PROFILE)
        and after.get("default_permissions") == PROFILE
    )


def remove(config: Path) -> bool:
    """Take out our line and our block, nothing else. True if the file changed."""
    text = _read(config)
    if not text:
        return False
    eol = _eol(text)
    lines = _lines(text)
    out: list[str] = []
    i = 0
    changed = False
    while i < len(lines):
        line = lines[i]
        if line == BLOCK_START and BLOCK_END in lines[i:]:
            end = lines.index(BLOCK_END, i)
            if out and not out[-1].strip():
                out.pop()  # the blank line we put before the block
            i = end + 1
            changed = True
            continue
        if _DEFAULT_RE.match(line.strip()):
            changed = True
            i += 1
            continue
        out.append(line)
        i += 1
    if not changed:
        return False
    new = _join(out, eol)
    try:
        tomllib.loads(new)
        config.write_bytes(new.encode("utf-8"))
    except (tomllib.TOMLDecodeError, OSError):
        return False
    return True
