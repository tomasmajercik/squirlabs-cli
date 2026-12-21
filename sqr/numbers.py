"""Task and sub-goal numbers: what people type and see. The global `id` stays internal."""

from typing import Any

from sqr.api import Api
from sqr.ui import fail


def parse(raw: str) -> int:
    """Accept `12` or `#12`."""
    text = raw.strip().lstrip("#")
    if not text.isdigit() or int(text) < 1:
        fail(f"'{raw}' is not a number.", "Use a number like 12 or #12.")
    return int(text)


def _need_numbers(items: list[dict[str, Any]]) -> None:
    if items and any("number" not in i for i in items):
        fail("The server is older than this sqr.", "Ask the server's owner to update it.")


def task_ids(tasks: list[dict[str, Any]]) -> dict[int, int]:
    """Map task number -> global id."""
    return {t["number"]: t["id"] for t in tasks if "number" in t}


def task(client: Api, slug: str, raw: str) -> dict[str, Any]:
    """The task with this number in the project."""
    n = parse(raw)
    tasks: list[dict[str, Any]] = client.get(f"/projects/{slug}/tasks")
    _need_numbers(tasks)
    for t in tasks:
        if t.get("number") == n:
            return t
    fail(f"No task #{n} in {slug}.")


def subgoal(client: Api, slug: str, raw: str) -> dict[str, Any]:
    """A sub-goal by number (`3`, `#3`) or by title (exact, else unique substring)."""
    subs: list[dict[str, Any]] = client.get(f"/projects/{slug}/subgoals")
    _need_numbers(subs)
    text = raw.strip()
    digits = text.lstrip("#")
    if digits.isdigit() and int(digits) >= 1:
        for s in subs:
            if s.get("number") == int(digits):
                return s
        fail(f"No sub-goal {int(digits)} in {slug}.")
    if not text:
        fail("Name a sub-goal by number or title.")
    low = text.lower()
    exact = [s for s in subs if s["title"].strip().lower() == low]
    if len(exact) > 1:
        open_ones = [s for s in exact if s.get("status") != "done"]
        if open_ones:
            exact = open_ones
    if len(exact) == 1:
        return exact[0]
    found = exact or [s for s in subs if low in s["title"].lower()]
    if len(found) == 1:
        return found[0]
    if not found:
        fail(f"No sub-goal matches '{raw}' in {slug}.", "See `sqr sub list`.")
    listing = "; ".join(f"sub-goal {s['number']}: {s['title']}" for s in found)
    fail(f"'{raw}' matches more than one sub-goal: {listing}.", "Use the number.")
