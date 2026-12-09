"""Shared helpers for the task, question, board and undo commands."""

from datetime import UTC, datetime
from typing import Any

from sqr.ui import fail

COLUMNS = ["ideas", "todo", "in_progress", "decision", "issue", "validation", "done"]
LABELS = {
    "ideas": "IDEAS",
    "todo": "TODO",
    "in_progress": "IN PROGRESS",
    "decision": "DECISION",
    "issue": "ISSUE",
    "validation": "VALIDATION",
    "done": "DONE",
}


def parse_task_id(raw: str) -> int:
    """Accept `12` or `#12`."""
    text = raw.strip().lstrip("#")
    if not text.isdigit() or int(text) < 1:
        fail(f"'{raw}' is not a task id.", "Use a number like 12 or #12.")
    return int(text)


def parse_column(raw: str) -> str:
    """Accept the 7 column names, case-insensitive, with `-` or space for `_`."""
    key = raw.strip().lower().replace("-", "_").replace(" ", "_")
    if key not in COLUMNS:
        fail(f"'{raw}' is not a column.", "Columns: " + ", ".join(COLUMNS) + ".")
    return key


def label(column: str) -> str:
    return LABELS.get(column, column.upper())


def first_line(text: str | None) -> str:
    if not text:
        return ""
    for line in text.strip().splitlines():
        if line.strip():
            return line.strip()
    return ""


def parse_time(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def when(value: str | None) -> str:
    """A short local timestamp like `2026-03-12 14:05`."""
    dt = parse_time(value)
    return dt.astimezone().strftime("%Y-%m-%d %H:%M") if dt else "?"


def who(event: dict[str, Any]) -> str:
    if event.get("agent_id") is None:
        return "you"
    return event.get("agent_name") or f"agent {event['agent_id']}"


def _clip(text: str | None, n: int = 50) -> str:
    one = first_line(text)
    return one if len(one) <= n else one[: n - 1] + "…"


def describe_event(event: dict[str, Any]) -> str:
    """A short description of what an event changed."""
    kind = event.get("kind")
    before = event.get("before_json") or {}
    after = event.get("after_json") or {}
    if kind == "create":
        return f'added "{_clip(after.get("title"))}" in {after.get("column", "?")}'
    if kind == "ask":
        return f"asked: {_clip(after.get('question_md'))}"
    if kind == "answer":
        return "answered the question"
    if kind == "undo":
        return "undid an earlier change"
    changes: list[str] = []
    if before.get("column") != after.get("column"):
        changes.append(f"moved {before.get('column', '?')} → {after.get('column', '?')}")
    elif before.get("position") != after.get("position") and kind == "move":
        changes.append(f"reordered in {after.get('column', '?')}")
    for key, name in (
        ("title", "title"),
        ("notes_md", "notes"),
        ("subgoal_id", "sub-goal"),
        ("blocker_md", "blocker"),
        ("question_md", "question"),
    ):
        if before.get(key) != after.get(key):
            changes.append(f"changed {name}")
    return ", ".join(changes) or str(kind)
