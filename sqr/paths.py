"""Local files under $XDG_CONFIG_HOME/sqr (default ~/.config/sqr), next to config.toml.

- state.json: transcripts recorded by the hooks, keyed by cwd.
  `{"<cwd>": {"transcript_path": str, "session_id": str, "ended_at": iso | null,
              "started_at": iso | null, "agent": str}}`
- cache/<slug>.md: last brief fetched for a project (SessionStart fallback).
- server-api.json: {api url: {"level": int, "at": epoch seconds}}, servers found new enough for
  this CLI in the last 10 minutes (an older file format, {api url: level}, is read as "unknown").
- unsaved/: texts a check-out could not save (server older or unreachable), mode 600.
- logs/: detached check-out worker logs.
- jobs/<session_id>.json: what a check-out worker needs (used again by --retry).
- claude-sessions/<session id>.json: what this machine knows about one agent session (Claude Code,
  Codex, Gemini CLI or Copilot CLI; see sqr.claude_session).
- agents.json: what sqr added to each agent's own settings (see sqr.agents.files).

Every function here is cheap and imports nothing heavy, so hooks can use it.
"""

import json
import os
import re
import sys
import time
from pathlib import Path
from typing import Any

# os.open() opens files in text mode on Windows unless O_BINARY is given (it would turn "\n" into
# "\r\n" in os.write). Not defined on POSIX, where it is 0.
O_BINARY: int = getattr(os, "O_BINARY", 0)


def is_windows() -> bool:
    return sys.platform.startswith("win")


def config_base() -> Path:
    """The folder that holds `sqr/`: $XDG_CONFIG_HOME when set (also on Windows), else
    ~/.config on macOS and Linux, and %LOCALAPPDATA% on Windows (not %APPDATA%: that one roams
    with the company profile, and the credentials must stay on this machine)."""
    explicit = os.environ.get("XDG_CONFIG_HOME")
    if explicit:
        return Path(explicit)
    if is_windows():
        local = os.environ.get("LOCALAPPDATA")
        if local:
            return Path(local)
    return Path.home() / ".config"


def sqr_dir() -> Path:
    return config_base() / "sqr"


def replace_file(src: Path, dst: Path) -> None:
    """os.replace that tolerates Windows briefly locking `dst` (antivirus, a reader)."""
    for attempt in range(6):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if not is_windows() or attempt == 5:
                raise
            time.sleep(0.05 * (attempt + 1))


def state_path() -> Path:
    return sqr_dir() / "state.json"


def cache_dir() -> Path:
    return sqr_dir() / "cache"


def server_api_path() -> Path:
    return sqr_dir() / "server-api.json"


def logs_dir() -> Path:
    return sqr_dir() / "logs"


def jobs_dir() -> Path:
    return sqr_dir() / "jobs"


def claude_sessions_dir() -> Path:
    return sqr_dir() / "claude-sessions"


def unsaved_dir() -> Path:
    return sqr_dir() / "unsaved"


def encode_cwd(cwd: str | Path) -> str:
    """How Claude Code names a project folder: every non-alphanumeric char becomes '-'."""
    return re.sub(r"[^A-Za-z0-9]", "-", str(cwd))


def claude_dir() -> Path:
    """~/.claude (respects HOME, so tests can use a temporary HOME)."""
    return Path.home() / ".claude"


def codex_home() -> Path:
    """$CODEX_HOME, else ~/.codex."""
    explicit = os.environ.get("CODEX_HOME")
    return Path(explicit) if explicit else Path.home() / ".codex"


def gemini_dir() -> Path:
    """~/.gemini; $GEMINI_CLI_HOME replaces the home folder that holds `.gemini`."""
    explicit = os.environ.get("GEMINI_CLI_HOME")
    return (Path(explicit) if explicit else Path.home()) / ".gemini"


def copilot_home() -> Path:
    """$COPILOT_HOME, else ~/.copilot."""
    explicit = os.environ.get("COPILOT_HOME")
    return Path(explicit) if explicit else Path.home() / ".copilot"


def agents_skills_dir() -> Path:
    """~/.agents/skills: user skills read by Codex and Copilot CLI."""
    return Path.home() / ".agents" / "skills"


def agents_record_path() -> Path:
    """What sqr added to each agent's own files (see sqr.agents.files)."""
    return sqr_dir() / "agents.json"


def read_json(path: Path) -> dict[str, Any]:
    """The JSON object in `path`, or {} if it is missing or unreadable."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def write_json(path: Path, data: dict[str, Any], mode: int = 0o600) -> None:
    """Atomic write (tmp file + rename)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | O_BINARY, mode)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, sort_keys=True)
    replace_file(tmp, path)
