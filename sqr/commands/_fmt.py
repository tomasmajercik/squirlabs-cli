"""Shared helpers for the task, question, board and undo commands."""

from datetime import UTC, date, datetime
from typing import Any

from sqr.ui import fail

COLUMNS = ["ideas", "todo", "decision", "in_progress", "issue", "validation", "done"]
LABELS = {
    "ideas": "IDEAS",
    "todo": "TODO",
    "decision": "DECISION",
    "in_progress": "IN PROGRESS",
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


ASSIGNEES = ["anyone", "agent", "human"]


def parse_assignee(raw: str) -> str:
    key = raw.strip().lower()
    if key == "you":
        key = "human"
    if key not in ASSIGNEES:
        fail(f"'{raw}' is not a valid --for.", "Use agent, human or anyone.")
    return key


def for_kind(raw: str) -> str:
    """What `--for <value>` means: `assignee` (anyone/agent/human/you), `inherit` (clear the
    responsible person of a task) or `person` (someone in the project)."""
    key = raw.strip().lower()
    if key in (*ASSIGNEES, "you"):
        return "assignee"
    return "inherit" if key == "inherit" else "person"


def parse_date(raw: str) -> str:
    """A date as YYYY-MM-DD (nothing else)."""
    text = raw.strip()
    try:
        if len(text) != 10:
            raise ValueError
        return date.fromisoformat(text).isoformat()
    except ValueError:
        fail(f"'{raw}' is not a date.", "Use YYYY-MM-DD, e.g. 2027-01-31.")


def parse_due(raw: str) -> str | None:
    """A date, or None for `none` (clears the deadline)."""
    return None if raw.strip().lower() == "none" else parse_date(raw)


def is_overdue(sub: dict[str, Any]) -> bool:
    due = sub.get("due_on")
    return bool(due) and sub.get("status") != "done" and due < date.today().isoformat()


def assignee_note(task: dict[str, Any]) -> str:
    """`for you` / `for agent` when a task isn't open to anyone."""
    return {"human": "for you", "agent": "for agent"}.get(task.get("assignee") or "anyone", "")


def parse_column(raw: str) -> str:
    """Accept the 7 column names, case-insensitive, with `-` or space for `_`."""
    key = raw.strip().lower().replace("-", "_").replace(" ", "_")
    if key not in COLUMNS:
        fail(f"'{raw}' is not a column.", "Columns: " + ", ".join(COLUMNS) + ".")
    return key


def label(column: str) -> str:
    return LABELS.get(column, column.upper())


def option_list(task: dict[str, Any]) -> list[str]:
    """The answer options of an open question (empty when it has none)."""
    return [str(o) for o in task.get("question_options") or []]


def option_label(task: dict[str, Any], i: int, text: str) -> str:
    """`2) Use Postgres (recommended)`, i is 1-based."""
    mark = " (recommended)" if task.get("question_recommended") == i else ""
    return f"{i}) {text}{mark}"


def options_inline(task: dict[str, Any]) -> str:
    """All options on one line: `1) A (recommended)  2) B`."""
    return "  ".join(option_label(task, i, o) for i, o in enumerate(option_list(task), 1))


def answer_command(task: dict[str, Any], i: int) -> str:
    return f"sqr --as-me answer {task.get('number') or task.get('id')} --option {i}"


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


def who(event: dict[str, Any], *, names: bool = False) -> str:
    """Who made an event: `you` / the agent. With `names` (a shared project) the person comes
    first: `Jana · claude@jana-mbp`."""
    user = event.get("user_name") if names else None
    if event.get("agent_id") is None:
        return str(user) if user else "you"
    agent = event.get("agent_name") or f"agent {event['agent_id']}"
    return f"{user} · {agent}" if user else str(agent)


def _clip(text: str | None, n: int = 50) -> str:
    one = first_line(text)
    return one if len(one) <= n else one[: n - 1] + "…"


def _id_list(value: object) -> list[int]:
    return [x for x in value if isinstance(x, int)] if isinstance(value, list) else []


def describe_event(
    event: dict[str, Any],
    task_numbers: dict[int, int] | None = None,
    people: dict[int, str] | None = None,
) -> str:
    """A short description of what an event changed. `task_numbers` maps task ids to numbers and
    `people` user ids to names (an unknown one is shown by its id)."""
    kind = event.get("kind")
    before = event.get("before_json") or {}
    after = event.get("after_json") or {}
    if kind == "create":
        return f'added "{_clip(after.get("title"))}" in {after.get("column", "?")}'
    if kind == "ask":
        return f"asked: {_clip(after.get('question_md'))}"
    if kind == "answer":
        return "answered the question"
    if kind in ("delete", "undo") and (before.get("deleted_at") is None) != (
        after.get("deleted_at") is None
    ):
        verb = "deleted" if kind == "delete" or after.get("deleted_at") else "restored"
        num = event.get("task_number")
        title = event.get("task_title") or after.get("title") or before.get("title")
        return f'{verb} task #{num} "{_clip(title)}"' if num else f'{verb} task "{_clip(title)}"'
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
        ("subgoal_id", "goal"),
        ("assignee", "who it is for"),
        ("blocker_md", "blocker"),
        ("question_md", "question"),
    ):
        if before.get(key) != after.get(key):
            changes.append(f"changed {name}")
    old_w, new_w = _id_list(before.get("waits_on")), _id_list(after.get("waits_on"))

    def task_ref(i: int) -> str:
        n = (task_numbers or {}).get(i)
        return f"#{n}" if n is not None else f"task id {i}"

    for i in new_w:
        if i not in old_w:
            changes.append(f"waits on {task_ref(i)} added")
    for i in old_w:
        if i not in new_w:
            changes.append(f"waits on {task_ref(i)} removed")
    if before.get("responsible_user_id") != after.get("responsible_user_id"):
        uid = after.get("responsible_user_id")
        if uid is None:
            changes.append("responsible: inherit from goal")
        else:
            changes.append(f"responsible: {(people or {}).get(uid) or f'user {uid}'}")
    return ", ".join(changes) or str(kind)
