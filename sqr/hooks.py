"""Claude Code hooks (SPEC 6.6). Imported by sqr.entry's fast path.

Hard rules: never raise, always return 0, print nothing in unlinked folders, do nothing when
SQR_HEADLESS=1. Keep imports light (no typer, rich, sqr.api, sqr.ui). httpx is imported lazily and
only by session-start. session-end makes no network calls.
"""

import contextlib
import json
import os
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqr import paths
from sqr.project import safe_linked_slug

FETCH_TIMEOUT = 1.5  # total seconds for the SessionStart request (whole hook stays near 2 s)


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
    entry.update(extra)
    state[str(cwd)] = entry
    paths.write_json(paths.state_path(), state)


def _cache_file(slug: str) -> Path:
    return paths.cache_dir() / f"{slug}.md"


def _title_file(slug: str) -> Path:
    return paths.cache_dir() / f"{slug}.title"


def _cached_title(slug: str) -> str | None:
    try:
        text = _title_file(slug).read_text(encoding="utf-8").strip()
    except OSError:
        return None
    return text or None


def _fetch_brief(slug: str) -> tuple[str, str | None] | None:
    """(brief, session title or None). The title header may be absent on old servers."""
    from urllib.parse import unquote

    import httpx

    from sqr import config

    prof = config.get_profile()
    if not prof.agent_token:
        return None
    resp = httpx.get(
        f"{prof.api_url}/projects/{slug}/context",
        headers={"Authorization": f"Bearer {prof.agent_token}"},
        timeout=httpx.Timeout(FETCH_TIMEOUT),
    )
    if resp.status_code != 200:
        return None
    raw = resp.headers.get("X-Sqr-Session-Title")
    title = " ".join(unquote(raw).split()) if raw else ""
    return resp.text, (title or None)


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


def _fetch_total(slug: str) -> tuple[str, str | None] | None:
    """_fetch_brief under a hard wall-clock cap (httpx timeouts apply per phase, not in total)."""
    import threading

    box: list[tuple[str, str | None] | None] = []

    def work() -> None:
        try:
            box.append(_fetch_brief(slug))
        except BaseException:
            box.append(None)

    t = threading.Thread(target=work, daemon=True)
    t.start()
    t.join(FETCH_TIMEOUT)
    return box[0] if box else None


OUTDATED_HINT = "> sqr: hooks or slash commands are outdated \u2014 run `sqr update`.\n"


def _outdated_hint() -> str:
    try:
        from sqr import install

        return OUTDATED_HINT if install.is_outdated() else ""
    except BaseException:
        return ""


def _session_start(payload: dict[str, Any]) -> None:
    cwd = _hook_dir(payload).resolve()
    slug = safe_linked_slug(cwd)
    if slug is None:
        return
    # DECISION: also record the transcript at start, because /checkout runs inside a live session,
    # before SessionEnd fires. ended_at and other fields are kept.
    with contextlib.suppress(Exception):
        _record(cwd, payload, started_at=_now())
    fetched = _fetch_total(slug)
    title: str | None
    if fetched is None:
        brief = _cached_brief(slug)
        title = _cached_title(slug)
    else:
        brief, title = fetched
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
    text += _outdated_hint()
    if payload.get("source") == "startup" and title and not payload.get("session_title"):
        # Decision 27: name the chat (same effect as /rename) unless the user already did.
        out = {
            "hookSpecificOutput": {
                "hookEventName": "SessionStart",
                "additionalContext": text,
                "sessionTitle": title,
            }
        }
        sys.stdout.write(json.dumps(out, ensure_ascii=False) + "\n")
        return
    sys.stdout.write(text)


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
        for i, ln in enumerate(lines):
            if ln.startswith("#") and ln.lstrip("#").strip().lower() == marker:
                body = next((b for b in lines[i + 1 :] if b), "")
                if body and not body.startswith("#"):
                    found.append(f"{ln.lstrip('#').strip()}: {body}")
                break
    return found


def _pre_compact(payload: dict[str, Any]) -> None:
    cwd = _hook_dir(payload).resolve()
    slug = safe_linked_slug(cwd)
    if slug is None:
        return
    out = [
        "sqr: when you write the compaction summary, keep these verbatim: the project's top goal,",
        "the active sub-goal and the task you are working on right now.",
    ]
    quoted = _brief_lines(slug, "top goal", "active sub-goal")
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
    "pre-compact": _pre_compact,
    "session-end": _session_end,
    "user-prompt-submit": _user_prompt_submit,
}


def run_hook(name: str) -> int:
    """Run hook `name` with the hook JSON on stdin. Never raises; returns the exit code (0)."""
    try:
        if os.environ.get("SQR_HEADLESS") == "1":
            return 0
        handler = _HOOKS.get(name)
        if handler is not None:
            handler(_read_payload())
            sys.stdout.flush()
    except BaseException:
        pass
    return 0
