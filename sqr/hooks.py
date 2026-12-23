"""Agent hooks (SPEC 6.6): Claude Code, Codex, Gemini CLI and Copilot CLI. Imported by sqr.entry's
fast path as `sqr hook <name> --agent <kind>`.

Hard rules: never raise, always return 0, print nothing in unlinked folders, do nothing when
SQR_HEADLESS=1. Keep imports light (no typer, rich, sqr.api, sqr.ui). httpx is imported lazily and
only by session-start. session-end makes no network calls.
"""

import contextlib
import json
import os
import re
import shlex
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqr import activity, claude_session, localtime, paths
from sqr.constants import API_LEVEL
from sqr.project import safe_linked_slug

FETCH_TIMEOUT = 1.5  # total seconds for the SessionStart request (whole hook stays near 2 s)

# The agent whose hook is running (set by run_hook; one hook per process).
_AGENT = "claude"
# Hooks the other agents get: they have no split brief, compaction or prompt hooks.
SIMPLE_AGENT_HOOKS = ("session-start", "session-end")


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _read_payload() -> dict[str, Any]:
    try:
        data = json.loads(sys.stdin.read())
    except (ValueError, OSError):
        return {}
    return data if isinstance(data, dict) else {}


def _hook_dir(payload: dict[str, Any]) -> Path:
    cwd = payload.get("cwd")
    return Path(cwd if isinstance(cwd, str) and cwd else os.getcwd())


def _record(cwd: Path, payload: dict[str, Any], **extra: Any) -> None:
    """Merge transcript info for `cwd` into state.json, keeping fields we don't touch."""
    state = paths.read_json(paths.state_path())
    entry = state.get(str(cwd))
    entry = entry if isinstance(entry, dict) else {}
    entry["transcript_path"] = payload.get("transcript_path")
    entry["session_id"] = payload.get("session_id")
    entry["agent"] = _AGENT
    entry.update(extra)
    # Per agent too: another agent starting in the same folder must not overwrite this one's
    # session id. The top-level fields stay (Claude Code, older versions) and hold the latest.
    by_agent = entry.get("by_agent")
    by_agent = by_agent if isinstance(by_agent, dict) else {}
    mine = by_agent.get(_AGENT)
    mine = mine if isinstance(mine, dict) else {}
    mine["session_id"] = payload.get("session_id")
    mine["transcript_path"] = payload.get("transcript_path")
    mine.update(extra)
    by_agent[_AGENT] = mine
    entry["by_agent"] = by_agent
    state[str(cwd)] = entry
    paths.write_json(paths.state_path(), state)


def _cache_file(slug: str) -> Path:
    return paths.cache_dir() / f"{slug}.md"


def _gone_file(slug: str) -> Path:
    """Marker: the server said this project was deleted (so hooks without a network call know)."""
    return paths.cache_dir() / f"{slug}.gone"


def _title_file(slug: str) -> Path:
    return paths.cache_dir() / f"{slug}.title"


def _cached_title(slug: str) -> str | None:
    try:
        text = _title_file(slug).read_text(encoding="utf-8").strip()
    except OSError:
        return None
    return text or None


class ProjectGone(Exception):
    """The server says the linked project was deleted: hooks stay silent (and drop its cache)."""


_GONE: tuple[str, str | None, str | None] = ("", None, None)

SAVED_RE = re.compile(r"^(none|[0-9a-f]{4,7})$")


def _fetch_brief(slug: str) -> tuple[str, str | None, str | None] | None:
    """(brief, session title or None, newest saved context or None). The headers may be absent
    on old servers."""
    from urllib.parse import unquote

    import httpx

    from sqr import config

    prof = config.get_profile()
    if not prof.agent_token:
        return None
    resp = httpx.get(
        f"{prof.api_url}/projects/{slug}/context",
        params=localtime.context_params(),
        headers={
            "Authorization": f"Bearer {prof.agent_token}",
            "X-Sqr-Api": str(API_LEVEL),
            "X-Sqr-Client": activity.client_header(),
            "X-Sqr-Agent": _AGENT,
        },
        timeout=httpx.Timeout(FETCH_TIMEOUT),
    )
    if resp.status_code == 404 and "No project" in resp.text:
        raise ProjectGone
    if resp.status_code != 200:
        return None
    raw = resp.headers.get("X-Sqr-Session-Title")
    title = " ".join(unquote(raw).split()) if raw else ""
    saved = (resp.headers.get("X-Sqr-Saved") or "").strip().lower()
    return resp.text, (title or None), (saved if SAVED_RE.match(saved) else None)


def _cached_brief(slug: str) -> str | None:
    f = _cache_file(slug)
    try:
        text = f.read_text(encoding="utf-8")
        day = datetime.fromtimestamp(f.stat().st_mtime).strftime("%Y-%m-%d")
    except OSError:
        return None
    if not text.strip():
        return None
    return f"(sqr: server unreachable, showing the cached brief from {day})\n{text}"


def _fetch_total(slug: str) -> tuple[str, str | None, str | None] | None:
    """_fetch_brief under a hard wall-clock cap (httpx timeouts apply per phase, not in total)."""
    import threading

    box: list[tuple[str, str | None, str | None] | None] = []

    def work() -> None:
        try:
            box.append(_fetch_brief(slug))
        except ProjectGone:
            box.append(_GONE)
        except BaseException:
            box.append(None)

    t = threading.Thread(target=work, daemon=True)
    t.start()
    t.join(FETCH_TIMEOUT)
    return box[0] if box else None


OUTDATED_HINT = "> sqr: hooks or slash commands are outdated \u2014 run `sqr update`.\n"


def _outdated_hint() -> str:
    try:
        from sqr import agents

        adapter = agents.get(_AGENT)
        return OUTDATED_HINT if adapter is not None and adapter.is_outdated() else ""
    except BaseException:
        return ""


def _bash_path(folder: str) -> str:
    """The env file is sourced by bash. On Windows that is Git Bash: C:\\x\\bin -> /c/x/bin."""
    if not paths.is_windows():
        return folder
    folder = folder.replace("\\", "/")
    if len(folder) >= 2 and folder[1] == ":":
        folder = f"/{folder[0].lower()}{folder[2:]}"
    return folder


def _export_path() -> None:
    """Claude Code started from a GUI may not have sqr's folder on PATH: add it to the session's
    environment (CLAUDE_ENV_FILE, set for SessionStart) so `sqr` works in its Bash tool (#106)."""
    env_file = os.environ.get("CLAUDE_ENV_FILE")
    if not env_file:
        return
    from sqr import install

    exe = install.sqr_path()
    if not exe:
        return
    folder = os.path.dirname(exe)
    on_path = [
        os.path.normcase(os.path.normpath(p))
        for p in os.environ.get("PATH", "").split(os.pathsep)
        if p
    ]
    if os.path.normcase(os.path.normpath(folder)) in on_path:
        return
    line = f'export PATH={shlex.quote(_bash_path(folder))}:"$PATH"'
    try:
        with open(env_file, encoding="utf-8") as f:
            existing = f.read()
    except OSError:
        existing = ""
    if line in existing.splitlines():
        return
    with open(env_file, "a", encoding="utf-8", newline="\n") as f:
        f.write(("" if not existing or existing.endswith("\n") else "\n") + line + "\n")


# Claude Code cuts a hook's output at 10 000 characters, each hook on its own. The brief is split
# over up to four SessionStart hooks. Sizes are UTF-16 code units, which is how Claude Code counts.
PART_LIMIT = 9500
PART_COUNT = 4
HEADER_RESERVE = 100  # room for the "(sqr brief, part n of m ...)" line
OVERFLOW_NOTE = (
    "\nThe brief is longer than Claude Code can take in at start. "
    "Run `sqr context` now and read all of it.\n"
)


def _part_header(index: int, total: int) -> str:
    return f"(sqr brief, part {index} of {total}: all parts belong together)\n"


def u16_len(text: str) -> int:
    return len(text.encode("utf-16-le", "surrogatepass")) // 2


def _take(text: str, units: int) -> int:
    """How many characters of `text` fit in `units` UTF-16 code units (never half a pair)."""
    used = 0
    for i, ch in enumerate(text):
        w = 2 if ord(ch) > 0xFFFF else 1
        if used + w > units:
            return i
        used += w
    return len(text)


def split_brief(text: str) -> tuple[list[str], bool]:
    """(parts, cut). The parts joined are `text`; `cut` is True when text past the fourth part
    was left out. One part when `text` plus the outdated hint fits. Every hook calls this with
    the same text, so each one prints its own part without talking to the others."""
    hint = u16_len(OUTDATED_HINT)
    if u16_len(text) + hint <= PART_LIMIT:
        return [text], False

    def budget(i: int) -> int:
        room = PART_LIMIT - HEADER_RESERVE
        if i == 0:
            room -= hint
        if i == PART_COUNT - 1:
            room -= u16_len(OVERFLOW_NOTE)
        return room

    parts: list[str] = []
    cur = ""
    size = 0
    for line in text.splitlines(keepends=True):
        while line:
            i = len(parts)
            room = budget(i) - size
            n = u16_len(line)
            if n <= room:
                cur += line
                size += n
                line = ""
                continue
            if cur and n <= budget(i):
                # The line fits in a part of its own: it starts the next one.
                parts.append(cur)
                cur, size = "", 0
            else:
                # A single line longer than a part: split it hard.
                k = _take(line, room)
                cur += line[:k]
                line = line[k:]
                parts.append(cur)
                cur, size = "", 0
            if len(parts) == PART_COUNT:
                return parts, True
    if cur:
        parts.append(cur)
    return parts, False


def _fetch_or_cache(slug: str) -> tuple[str | None, str | None, str | None, bool]:
    """(brief, title, saved header, fetched). From the server, else the cache."""
    fetched = _fetch_total(slug)
    if fetched is _GONE:
        for f in (_cache_file(slug), _title_file(slug)):
            with contextlib.suppress(OSError):
                f.unlink()
        with contextlib.suppress(OSError):
            _gone_file(slug).parent.mkdir(parents=True, exist_ok=True)
            _gone_file(slug).write_text("", encoding="utf-8")
        return None, None, None, False
    if fetched is None:
        return _cached_brief(slug), _cached_title(slug), None, False
    with contextlib.suppress(OSError):
        _gone_file(slug).unlink(missing_ok=True)
    return fetched[0], fetched[1], fetched[2], True


def _emit_part(text: str, part: int, *, hint: str, title: str | None) -> None:
    """Print part `part` (1-based) of `text`. `hint` goes to part 1 only."""
    if _AGENT != "claude":
        _emit_whole(text, hint)
        return
    parts, cut = split_brief(text)
    if part > len(parts):
        return
    if len(parts) == 1:
        out = parts[0] + hint
    else:
        out = _part_header(part, len(parts)) + parts[part - 1]
        if part == 1:
            out += hint
        if part == PART_COUNT and cut:
            out += OVERFLOW_NOTE
    if title:
        doc = {
            "hookSpecificOutput": {
                "hookEventName": "SessionStart",
                "additionalContext": out,
                "sessionTitle": title,
            }
        }
        sys.stdout.write(json.dumps(doc, ensure_ascii=False) + "\n")
        return
    sys.stdout.write(out)


def _emit_whole(text: str, hint: str) -> None:
    """Codex, Gemini CLI and Copilot CLI get the whole brief in one output: exactly one JSON
    object in their own shape."""
    from sqr import agents

    adapter = agents.get(_AGENT)
    if adapter is None:
        return
    sys.stdout.write(adapter.hook_output("SessionStart", text + hint, None))


def _session_start(payload: dict[str, Any]) -> None:
    cwd = _hook_dir(payload).resolve()
    slug = safe_linked_slug(cwd)
    if slug is None:
        return
    # startup and clear are a fresh start: the session has no saved contexts yet. resume,
    # compact and fork keep what it already has. (compact: the brief is printed again, because
    # the compaction may have dropped the rules.)
    source = payload.get("source")
    keep = source in ("resume", "compact", "fork")
    sid = payload.get("session_id")
    sid = sid if isinstance(sid, str) else None
    claude_session.record_start(
        sid,
        _hook_dir(payload),
        payload.get("transcript_path"),
        slug,
        reset=not keep,
        agent=_AGENT,
    )
    with contextlib.suppress(Exception):
        if _AGENT == "claude":
            _export_path()
    # DECISION: also record the transcript at start, because /checkout runs inside a live session,
    # before SessionEnd fires. ended_at and other fields are kept.
    with contextlib.suppress(Exception):
        _record(cwd, payload, started_at=_now())
    brief, title, saved, fetched = _fetch_or_cache(slug)
    activity.record("hook", "hook:session-start", fetched, None if fetched else "fetch_failed")
    if fetched and brief is not None:
        if not keep:
            claude_session.set_base(sid, saved)
        try:
            cache = _cache_file(slug)
            cache.parent.mkdir(parents=True, exist_ok=True)
            cache.write_text(brief, encoding="utf-8")
            if title:
                _title_file(slug).write_text(title, encoding="utf-8")
        except OSError:
            pass
    if not brief:
        return
    text = brief if brief.endswith("\n") else brief + "\n"
    # Decision 27: name the chat (same effect as /rename) unless the user already did.
    name = (
        title
        if _AGENT == "claude" and source == "startup" and title and not payload.get("session_title")
        else None
    )
    _emit_part(text, 1, hint=_outdated_hint(), title=name)


def _session_part(part: int) -> Any:
    """Hook `session-start-<part>`: only prints its part. No side effects; the cache is the
    fallback."""

    def run(payload: dict[str, Any]) -> None:
        slug = safe_linked_slug(_hook_dir(payload).resolve())
        if slug is None:
            return
        brief, _, _, _ = _fetch_or_cache(slug)
        if not brief:
            return
        _emit_part(brief if brief.endswith("\n") else brief + "\n", part, hint="", title=None)

    return run


def _user_prompt_submit(payload: dict[str, Any]) -> None:
    prompt = payload.get("prompt")
    if not isinstance(prompt, str) or not prompt.strip().startswith("/checkin"):
        return
    if payload.get("session_title"):
        return
    slug = safe_linked_slug(_hook_dir(payload).resolve())
    if slug is None:
        return
    title = _cached_title(slug)
    if not title:
        return
    out = {"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "sessionTitle": title}}
    sys.stdout.write(json.dumps(out, ensure_ascii=False) + "\n")


def _brief_lines(slug: str, *markers: str) -> list[str]:
    try:
        text = _cache_file(slug).read_text(encoding="utf-8")
    except OSError:
        return []
    # The brief uses "## <Heading>" sections; quote the first non-empty line under each marker.
    lines = [ln.strip() for ln in text.splitlines()]
    found: list[str] = []
    for marker in markers:
        hit = ""
        for i, ln in enumerate(lines):
            if ln.startswith("## ") and ln[3:].strip().lower() == marker:
                body = next((b for b in lines[i + 1 :] if b), "")
                if body and not body.startswith("#"):
                    hit = f"{ln[3:].strip()}: {body}"
                # No break: the LAST match wins. The rules at the top of the brief are the
                # user's text and may contain a heading of the same name.
        if hit:
            found.append(hit)
    return found


def _pre_compact(payload: dict[str, Any]) -> None:
    cwd = _hook_dir(payload).resolve()
    slug = safe_linked_slug(cwd)
    if slug is None or _gone_file(slug).exists():
        return
    out = [
        "sqr: when you write the compaction summary, keep these verbatim: the project's top goal,",
        "the active goal and the task you are working on right now.",
    ]
    quoted = _brief_lines(slug, "top goal", "active goal")
    if quoted:
        out.append("From the last brief: " + " | ".join(quoted))
    print("\n".join(out))


def _session_end(payload: dict[str, Any]) -> None:
    cwd = _hook_dir(payload).resolve()
    if safe_linked_slug(cwd) is None:
        return
    _record(cwd, payload, ended_at=_now())


_HOOKS = {
    "session-start": _session_start,
    "session-start-2": _session_part(2),
    "session-start-3": _session_part(3),
    "session-start-4": _session_part(4),
    "pre-compact": _pre_compact,
    "session-end": _session_end,
    "user-prompt-submit": _user_prompt_submit,
}


def run_hook(name: str, agent: str = "claude") -> int:
    """Run hook `name` of `agent` with the hook JSON on stdin. Never raises; returns the exit
    code (0)."""
    global _AGENT
    try:
        if os.environ.get("SQR_HEADLESS") == "1":
            return 0
        from sqr import agents

        adapter = agents.get(agent)
        if adapter is None or (agent != "claude" and name not in SIMPLE_AGENT_HOOKS):
            return 0
        _AGENT = agent
        handler = _HOOKS.get(name)
        if handler is not None:
            try:
                handler(adapter.normalize(_read_payload()))
                sys.stdout.flush()
            except BaseException as e:
                activity.record("hook", f"hook:{name}", False, type(e).__name__)
    except BaseException:
        pass
    return 0
