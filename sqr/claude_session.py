"""What this machine remembers about one agent session (Claude Code, Codex, Gemini CLI or Copilot
CLI; the module and folder keep their old names).

File: $XDG_CONFIG_HOME/sqr/claude-sessions/<session id>.json
`{"agent": str, "start_cwd": str | null, "transcript_path": str | null, "project": str | null,
  "have": [short ids], "team_seen": [short ids], "base": str | null, "pulled": bool,
  "updated_at": iso}`
(records written before 0.2.3 have no `agent`: Claude Code)

`have` lists the saved contexts this session has already loaded or saved, so `/checkin` does not
load them twice. `base` is the newest saved context (a short id, or "none") when the session
started; `pulled` says the session has taken in the saved contexts that existed at its start (by
`/checkin` or by saving one). Records written before 0.2.0 have neither key. Hooks use this module,
so it imports nothing heavy and never raises.
"""

import os
import re
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqr import paths

SESSION_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{7,127}$")
MAX_AGE_DAYS = 60


def valid(sid: object) -> bool:
    return isinstance(sid, str) and SESSION_ID_RE.fullmatch(sid) is not None


def current_id(explicit: str | None = None) -> str | None:
    """The session id: --session, else the one the calling agent puts in its shell
    (CODEX_THREAD_ID, COPILOT_AGENT_SESSION_ID, CLAUDE_CODE_SESSION_ID), else SQR_CLAUDE_SESSION,
    else the id of the newest session start a hook recorded here for Codex, Gemini CLI or Copilot
    CLI (Gemini puts none in its shell)."""
    from sqr import agent_id

    agent = agent_id.detect()
    for candidate in (
        explicit,
        agent_id.env_session_id(),
        os.environ.get("CLAUDE_CODE_SESSION_ID"),
        os.environ.get("SQR_CLAUDE_SESSION"),
    ):
        text = (candidate or "").strip()
        if valid(text):
            return text
    if agent in ("codex", "gemini", "copilot"):
        recorded = agent_id.recorded_session_id(agent)
        if recorded and valid(recorded):
            return recorded
    return None


def _file(sid: str) -> Path | None:
    return paths.claude_sessions_dir() / f"{sid}.json" if valid(sid) else None


def read(sid: str | None) -> dict[str, Any]:
    """The record, or {} when there is none."""
    try:
        f = _file(sid) if sid else None
        return paths.read_json(f) if f else {}
    except Exception:
        return {}


def _write(sid: str, data: dict[str, Any]) -> None:
    f = _file(sid)
    if f is None:
        return
    data["updated_at"] = datetime.now(UTC).isoformat(timespec="seconds")
    paths.write_json(f, data)


def have(sid: str | None) -> list[str]:
    raw = read(sid).get("have")
    return [x for x in raw if isinstance(x, str)] if isinstance(raw, list) else []


def add_have(sid: str | None, short_ids: list[str]) -> None:
    """Remember that this session has these contexts. Creates the record if needed."""
    try:
        if not sid or not valid(sid) or not short_ids:
            return
        data = read(sid)
        current = have(sid)
        for x in short_ids:
            if x and x not in current:
                current.append(x)
        data["have"] = current
        _write(sid, data)
    except Exception:
        pass


def team_seen(sid: str | None) -> list[str]:
    """Short ids of colleagues' summaries already shown to this session (not full loads)."""
    raw = read(sid).get("team_seen")
    return [x for x in raw if isinstance(x, str)] if isinstance(raw, list) else []


def add_team_seen(sid: str | None, short_ids: list[str]) -> None:
    try:
        if not sid or not valid(sid) or not short_ids:
            return
        data = read(sid)
        current = team_seen(sid)
        for x in short_ids:
            if x and x not in current:
                current.append(x)
        data["team_seen"] = current
        _write(sid, data)
    except Exception:
        pass


def base(sid: str | None) -> str | None:
    raw = read(sid).get("base")
    return raw if isinstance(raw, str) and raw else None


def pulled(sid: str | None) -> bool:
    return read(sid).get("pulled") is True


def set_base(sid: str | None, value: str | None) -> None:
    """SessionStart (a fresh start): the newest saved context when the session began."""
    try:
        if not sid or not valid(sid) or not read(sid):
            return
        data = read(sid)
        data["base"] = value
        data["pulled"] = False
        _write(sid, data)
    except Exception:
        pass


def mark_pulled(sid: str | None, newest: str | None) -> None:
    """The first plain /checkin took in what existed: base = the newest hash, pulled = true."""
    try:
        if not sid or not valid(sid):
            return
        data = read(sid)
        if newest:
            data["base"] = newest
        data["pulled"] = True
        _write(sid, data)
    except Exception:
        pass


def note_saved(sid: str | None, short_id: str | None) -> None:
    """A context was saved from this session: it is in `have`, pulled = true, and a missing base
    becomes this hash."""
    try:
        if not sid or not valid(sid) or not short_id:
            return
        add_have(sid, [short_id])
        data = read(sid)
        data["pulled"] = True
        if not data.get("base"):
            data["base"] = short_id
        _write(sid, data)
    except Exception:
        pass


def start_folder(cwd: str | Path, transcript_dir_name: str) -> str | None:
    """`cwd`, or the first parent of it, whose encoded name is the transcript's folder name.

    Claude Code names the transcript folder after the folder it was started in, so this tells
    where the session really started. No match means unknown: a guess is never stored.
    """
    try:
        given = Path(cwd)
        if not given.is_absolute():
            return None
        # As given first, then resolved (/tmp vs /private/tmp, symlinked folders). The form
        # that matches is the one stored.
        for here in dict.fromkeys((given, given.resolve())):
            for folder in (here, *here.parents):
                if paths.encode_cwd(folder) == transcript_dir_name:
                    return str(folder)
    except Exception:
        pass
    return None


def locate(sid: str, cwd: str | Path) -> tuple[str | None, str | None]:
    """(start folder, transcript path) of a session that has no record, from
    ~/.claude/projects/*/<id>.jsonl and the folder we are in. (None, None) when not found."""
    try:
        if not valid(sid):
            return None, None
        for t in sorted((paths.claude_dir() / "projects").glob(f"*/{sid}.jsonl")):
            start = start_folder(cwd, t.parent.name)
            if start:
                return start, str(t)
    except Exception:
        pass
    return None, None


def record_start(
    sid: str | None,
    payload_cwd: str | Path,
    transcript_path: object,
    project: str | None,
    *,
    reset: bool,
    agent: str = "claude",
) -> None:
    """SessionStart: write the record. startup/clear (`reset`) empty `have`; others keep it."""
    try:
        if not sid or not valid(sid):
            return
        data = read(sid)
        tp = str(transcript_path) if isinstance(transcript_path, str) and transcript_path else None
        data["agent"] = agent
        if tp:
            data["transcript_path"] = tp
            # Only Claude Code names the transcript folder after the start folder.
            start = start_folder(payload_cwd, Path(tp).parent.name) if agent == "claude" else None
            if start:
                data["start_cwd"] = start
        if agent != "claude" and not data.get("start_cwd") and Path(payload_cwd).is_absolute():
            data["start_cwd"] = str(payload_cwd)  # the hook runs in the session's folder
        data.setdefault("start_cwd", None)
        data.setdefault("transcript_path", None)
        data["project"] = project
        if reset or not isinstance(data.get("have"), list):
            data["have"] = []
        if reset:
            data["team_seen"] = []
            data["base"] = None
            data["pulled"] = False
        _write(sid, data)
    except Exception:
        pass


def ensure(sid: str | None, cwd: str | Path, project: str | None) -> dict[str, Any]:
    """The record for `sid`; a session without one (started before this version) gets it from
    its transcript, when that can be found for sure."""
    data = read(sid)
    if not sid or not valid(sid) or data.get("start_cwd"):
        return data
    try:
        start, tp = locate(sid, cwd)
        if start:
            data["start_cwd"] = start
            data["transcript_path"] = tp
            data["project"] = project
            data.setdefault("have", [])
            _write(sid, data)
    except Exception:
        pass
    return data


def prune(max_age_days: int = MAX_AGE_DAYS) -> None:
    """Delete records not touched for `max_age_days` days (called at check-out, not in hooks)."""
    try:
        limit = time.time() - max_age_days * 86400
        for f in paths.claude_sessions_dir().glob("*.json"):
            try:
                if f.stat().st_mtime < limit:
                    f.unlink()
            except OSError:
                continue
    except Exception:
        pass
