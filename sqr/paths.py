"""Local files under $XDG_CONFIG_HOME/sqr (default ~/.config/sqr), next to config.toml.

- state.json: transcripts recorded by the hooks, keyed by cwd.
  `{"<cwd>": {"transcript_path": str, "session_id": str, "ended_at": iso | null,
              "started_at": iso | null}}`
- cache/<slug>.md: last brief fetched for a project (SessionStart fallback).
- logs/: detached check-out worker logs.
- jobs/<session_id>.json: what a check-out worker needs (used again by --retry).

Every function here is cheap and imports nothing heavy, so hooks can use it.
"""

import json
import os
from pathlib import Path
from typing import Any


def sqr_dir() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "sqr"


def state_path() -> Path:
    return sqr_dir() / "state.json"


def cache_dir() -> Path:
    return sqr_dir() / "cache"


def logs_dir() -> Path:
    return sqr_dir() / "logs"


def jobs_dir() -> Path:
    return sqr_dir() / "jobs"


def claude_dir() -> Path:
    """~/.claude (respects HOME, so tests can use a temporary HOME)."""
    return Path.home() / ".claude"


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
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, sort_keys=True)
    os.replace(tmp, path)
