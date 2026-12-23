"""File helpers shared by the adapters: JSON settings with backups, managed Markdown blocks and
the record of what sqr added to each agent."""

import json
import re
import shutil
from datetime import datetime
from pathlib import Path
from typing import Any

from sqr import paths
from sqr.agents.base import InstallError, Result

BLOCK_BEGIN = "<!-- sqr:begin (managed by sqr, edits inside are overwritten) -->"
BLOCK_END = "<!-- sqr:end -->"
_BLOCK_RE = re.compile(re.escape(BLOCK_BEGIN) + r".*?" + re.escape(BLOCK_END) + r"(\r?\n)?", re.S)


def backup(path: Path) -> Path:
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    dest = path.with_name(f"{path.name}.sqr-backup-{stamp}")
    n = 1
    while dest.exists():  # never overwrite an earlier backup made in the same second
        n += 1
        dest = path.with_name(f"{path.name}.sqr-backup-{stamp}-{n}")
    shutil.copy2(path, dest)
    return dest


def detect_indent(text: str) -> int | str:
    """The indent of the user's file (first indented line), 2 spaces when it can't be told."""
    for line in text.splitlines():
        stripped = line.lstrip(" \t")
        if stripped and stripped != line:
            lead = line[: len(line) - len(stripped)]
            return "\t" if lead.startswith("\t") else len(lead)
    return 2


def load_json_object(path: Path) -> dict[str, Any] | None:
    """The parsed JSON object, None if the file is missing. Raises InstallError if unusable."""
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


def save_json(
    path: Path, data: dict[str, Any], existed: bool, result: Result, *, with_backup: bool = True
) -> None:
    indent: int | str = 2
    if existed:
        indent = detect_indent(path.read_text(encoding="utf-8"))
        if with_backup:
            result.backup = backup(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    # No sort_keys: the user's key order stays as it was.
    path.write_text(
        json.dumps(data, indent=indent, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n"
    )
    result.changed = True


def read_text(path: Path) -> str:
    """The file's text without newline translation (CRLF stays CRLF)."""
    try:
        return path.read_bytes().decode("utf-8")
    except (OSError, UnicodeDecodeError) as e:
        raise InstallError(f"Cannot read {path} ({e.__class__.__name__}).") from None


def write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode("utf-8"))


def has_marker(path: Path, marker: str) -> bool:
    try:
        return marker in path.read_text(encoding="utf-8")
    except (OSError, ValueError):
        return False


# --- Managed block in a Markdown rules file ------------------------------------------------------


def _eol(text: str) -> str:
    return "\r\n" if "\r\n" in text else "\n"


def _render(body: str, eol: str) -> str:
    lines = body.strip("\n").splitlines()
    return eol.join([BLOCK_BEGIN, *lines, BLOCK_END])


def has_block(path: Path) -> bool:
    try:
        return _BLOCK_RE.search(read_text(path)) is not None
    except InstallError:
        return False


def block_is_current(path: Path, body: str) -> bool:
    """True when the file has our block and it equals `body`."""
    try:
        text = read_text(path)
    except InstallError:
        return False
    m = _BLOCK_RE.search(text)
    return m is not None and m.group(0).rstrip("\r\n") == _render(body, _eol(text))


def apply_block(path: Path, body: str) -> bool:
    """Put our block at the end of the file (replace it in place when it is there). Text outside
    the block stays as it is. True when the file changed."""
    if not path.exists():
        write_text(path, _render(body, "\n") + "\n")
        return True
    text = read_text(path)
    eol = _eol(text)
    block = _render(body, eol)
    m = _BLOCK_RE.search(text)
    if m is not None:
        new = text[: m.start()] + block + (m.group(1) or "") + text[m.end() :]
    else:
        base = text
        no_final_newline = bool(base) and not base.endswith("\n")
        if no_final_newline:
            base += eol
        if base:
            base += eol  # one blank line before our block
        # A file that had no final newline gets none: removing the block restores it exactly.
        new = base + block + ("" if no_final_newline else eol)
    if new == text:
        return False
    write_text(path, new)
    return True


def remove_block(path: Path) -> bool:
    """Take our block (and the blank line we put before it) out. A file that held nothing else is
    deleted. True when the file changed."""
    if not path.exists():
        return False
    text = read_text(path)
    m = _BLOCK_RE.search(text)
    if m is None:
        return False
    eol = _eol(text)
    before, after = text[: m.start()], text[m.end() :]
    if before.endswith(eol + eol):
        # Our block was last and had no final newline: the file had none before we came.
        no_final_newline = not after and m.group(1) is None
        before = before[: -len(eol) * (2 if no_final_newline else 1)]
    new = before + after
    if not new.strip():
        path.unlink()
    else:
        write_text(path, new)
    return True


# --- What sqr added to each agent (agents.json) --------------------------------------------------


def record(kind: str) -> dict[str, Any]:
    entry = paths.read_json(paths.agents_record_path()).get(kind)
    return entry if isinstance(entry, dict) else {}


def set_record(kind: str, data: dict[str, Any] | None) -> None:
    """Store `data` for `kind` (None or {} removes it; an empty file is deleted)."""
    all_ = paths.read_json(paths.agents_record_path())
    if data:
        all_[kind] = data
    else:
        all_.pop(kind, None)
    target = paths.agents_record_path()
    if all_:
        paths.write_json(target, all_)
    elif target.exists():
        target.unlink()
