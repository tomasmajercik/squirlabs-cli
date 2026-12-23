"""Tips for the agent (#49): after some commands the server may hand out one short tip, printed as
a last line. Never fatal: any problem (old server, timeout, bad JSON) means no tip, no message."""

import os
import sys

import httpx
from rich.markup import escape

from sqr import api, claude_session
from sqr.ui import console

TIMEOUT = 1.5
COMMANDS = ("checkin", "checkout", "task_add", "library_list")


def _session_id(session: str | None) -> str | None:
    sid = claude_session.current_id(session)
    if sid:
        return sid
    env = (os.environ.get("CLAUDE_SESSION_ID") or "").strip()
    return env if claude_session.valid(env) else None


def fetch(command: str, session: str | None = None, client: api.Api | None = None) -> str | None:
    """The tip text for `command`, or None. Never raises."""
    try:
        if os.environ.get("SQR_HEADLESS") == "1" or command not in COMMANDS:
            return None
        client = client or api.client()
        body: dict[str, str] = {"command": command}
        sid = _session_id(session)
        if sid:
            body["session_id"] = sid
        resp = httpx.post(
            f"{client.base_url}/tips/draw",
            json=body,
            headers=client._headers(),  # noqa: SLF001 - same headers as every other call
            timeout=TIMEOUT,
        )
        if resp.status_code != 200:
            return None
        tip = resp.json().get("tip")
        text = tip.get("text") if isinstance(tip, dict) else None
        if not isinstance(text, str):
            return None
        text = " ".join(text.split())
        return text or None
    except Exception:  # noqa: BLE001 - a tip must never break a command
        return None


def show(
    command: str, session: str | None = None, *, md: bool = False, client: api.Api | None = None
) -> None:
    """Print `Tip for the agent: <text>` as the last line (plain with md, dim otherwise)."""
    text = fetch(command, session, client)
    if text is None:
        return
    try:
        if md:
            sys.stdout.write(f"\nTip for the agent: {text}\n")
            sys.stdout.flush()
        else:
            console.print(f"[dim]Tip for the agent: {escape(text)}[/dim]", soft_wrap=True)
    except Exception:  # noqa: BLE001
        return
