"""Which agent is calling sqr: `claude`, `codex`, `gemini`, `copilot` or `unknown`.

Cheap and never raises: every request sends it as `X-Sqr-Agent`. The hooks do not use it; they
know their agent from `--agent`.
"""

import os
from datetime import UTC, datetime, timedelta
from pathlib import Path

from sqr import paths

REAL_KINDS = ("claude", "codex", "gemini", "copilot")
RECENT = timedelta(hours=12)


def _flag(name: str) -> bool:
    return os.environ.get(name, "").strip() == "1"


def _set(name: str) -> bool:
    return bool(os.environ.get(name, "").strip())


def _recent_start(
    cwd: Path | None = None, agent: str | None = None
) -> tuple[str, str | None] | None:
    """(agent, session id) of the newest session start a hook recorded for this folder or a
    parent, in the last 12 hours (of `agent` only, when given)."""
    try:
        here = (cwd or Path.cwd()).resolve()
        state = paths.read_json(paths.state_path())
        now = datetime.now(UTC)
        best: tuple[datetime, str, str | None] | None = None
        for folder in (here, *here.parents):
            entry = state.get(str(folder))
            if not isinstance(entry, dict) or entry.get("agent") not in REAL_KINDS:
                continue
            if agent is not None:
                mine = (entry.get("by_agent") or {}).get(agent)
                if isinstance(mine, dict):
                    entry = {**mine, "agent": agent}  # this agent's own record
                elif entry.get("agent") != agent:
                    continue
            raw = entry.get("started_at")
            when = datetime.fromisoformat(raw) if isinstance(raw, str) else None
            if when is None or now - when > RECENT:
                continue
            sid = entry.get("session_id")
            if best is None or when > best[0]:
                best = (when, str(entry["agent"]), sid if isinstance(sid, str) else None)
        return (best[1], best[2]) if best else None
    except Exception:  # noqa: BLE001
        return None


def detect(cwd: Path | None = None) -> str:
    """SQR_AGENT (a known kind) > the agent's own shell variables > the agent of the newest
    session a hook started here in the last 12 hours > `unknown`."""
    forced = os.environ.get("SQR_AGENT", "").strip().lower()
    if forced in (*REAL_KINDS, "unknown"):
        return forced
    if _flag("COPILOT_CLI"):
        return "copilot"
    if _flag("GEMINI_CLI"):
        return "gemini"
    if _set("CODEX_THREAD_ID") or _set("CODEX_SANDBOX") or _flag("CODEX_SANDBOX_NETWORK_DISABLED"):
        return "codex"
    if _flag("CLAUDECODE"):
        return "claude"
    recent = _recent_start(cwd)
    return recent[0] if recent else "unknown"


def command(name: str) -> str:
    """`/checkin` or, in Codex, `$checkin`: how the calling agent's user types it."""
    from sqr.agents.base import command_name

    try:
        return command_name(detect(), name)
    except Exception:  # noqa: BLE001
        return f"/{name}"


_CODEX_STEPS = (
    "run `sqr install` in a normal terminal and answer yes to the Codex network question "
    "(it adds a permissions profile to ~/.codex/config.toml), "
    "or approve each sqr command when Codex asks."
)
CODEX_NETWORK_HINT = "Codex blocks network access for this command. To fix it, " + _CODEX_STEPS
CODEX_MAYBE_HINT = "If Codex blocks network access for this command: " + _CODEX_STEPS


def unreachable(base_url: str, hint: str) -> tuple[str, str]:
    """(message, hint) for a connection error. The "Can't reach" line always stays; inside Codex
    the hint adds what to do about its sandbox (firm when the network is known to be off)."""
    message = f"Can't reach the server at {base_url}."
    try:
        if _flag("CODEX_SANDBOX_NETWORK_DISABLED"):
            return message, f"{CODEX_NETWORK_HINT} {hint}".strip()
        if _set("CODEX_SANDBOX"):
            return message, f"{CODEX_MAYBE_HINT} {hint}".strip()
    except Exception:  # noqa: BLE001
        pass
    return message, hint


def header_kind() -> str:
    """The value of X-Sqr-Agent."""
    try:
        return detect()
    except Exception:  # noqa: BLE001
        return "unknown"


def login_kind() -> str:
    """What `sqr login` and `sqr init` send: the real agent that runs them, or `unknown` from a
    plain terminal, which means "the device itself" (it pairs the device, not an agent)."""
    return header_kind()


def env_session_id() -> str | None:
    """The session id the detected agent puts in its shell, if it does."""
    kind = detect()
    if kind == "codex":
        return os.environ.get("CODEX_THREAD_ID")
    if kind == "copilot":
        return os.environ.get("COPILOT_AGENT_SESSION_ID")
    return None


def recorded_session_id(agent: str, cwd: Path | None = None) -> str | None:
    """The session id of the newest hook session start of `agent` for this folder (12 hours)."""
    recent = _recent_start(cwd, agent)
    return recent[1] if recent else None


__all__ = ["detect", "header_kind", "login_kind", "env_session_id", "recorded_session_id"]
