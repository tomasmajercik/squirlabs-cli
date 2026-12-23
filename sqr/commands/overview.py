"""The bare `sqr` screen (SPEC 6.7 mock-up)."""

from datetime import UTC, datetime
from typing import Any

from rich.markup import escape
from rich.text import Text

from sqr import api
from sqr.commands._s4util import plural
from sqr.constants import APP_NAME
from sqr.ui import console, header


def relative_time(when: str | None, now: datetime | None = None) -> str:
    if not when:
        return "—"
    moment = datetime.fromisoformat(when)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    now = now or datetime.now(UTC)
    days = (now.astimezone(UTC).date() - moment.astimezone(UTC).date()).days
    if days <= 0:
        return "today"
    if days == 1:
        return "yesterday"
    if days < 14:
        return f"{days} days ago"
    return f"{days // 7} weeks ago"


def _row_cells(p: dict[str, Any]) -> list[str]:
    sub = p.get("active_subgoal")
    title = sub["title"] if sub else "—"
    progress = f"{sub['tasks_done']}/{sub['tasks_total']}" if sub else ""
    session = p.get("last_session")
    when = relative_time((session.get("ended_at") or session["created_at"]) if session else None)
    extras = []
    if p.get("decision_count"):
        extras.append(plural(p["decision_count"], "question"))
    if p.get("pending_proposals"):
        extras.append(plural(p["pending_proposals"], "proposal"))
    if session and session.get("status") == "failed":
        extras.append("check-out failed · retry: sqr checkout --retry")
    elif session and session.get("status") == "processing":
        extras.append("checking out…")
    tail = "".join(f" · {e}" for e in extras)
    return [p["slug"], title, progress, f"{when}{tail}"]


def show_overview() -> None:
    data = api.client().get("/overview")
    t = data["totals"]
    header(
        f"{APP_NAME} · {plural(t['spaces'], 'space')} · {plural(t['projects'], 'project')}"
        f" · {plural(t['questions'], 'question')} waiting"
    )
    shared = data.get("shared_projects") or []
    if not data["spaces"] and not shared:
        console.print("No spaces yet. Run `sqr init` in a project folder to start.")
        return
    rows = [_row_cells(p) for s in data["spaces"] for p in s["projects"]]
    rows += [_row_cells(p) for p in shared]
    widths = [max((len(r[i]) for r in rows), default=0) for i in range(3)]
    for space in data["spaces"]:
        console.print(f"[bold]{escape(space['name'].upper())}[/bold]")
        if not space["projects"]:
            console.print("  [dim]no projects yet[/dim]")
        for p in space["projects"]:
            slug, title, progress, tail = _row_cells(p)
            line = Text(f"  {slug:<{widths[0]}}  {title:<{widths[1]}}  {progress:<{widths[2]}}  · ")
            failed = (p.get("last_session") or {}).get("status") == "failed"
            marker = "check-out failed"
            if failed and marker in tail:
                head, _, rest = tail.partition(f" · {marker}")
                line.append(head)
                line.append(f" · {marker}{rest}", style="red")
            else:
                line.append(tail)
            console.print(line)
    if shared:
        console.print("[bold]SHARED WITH YOU[/bold]")
    for p in shared:
        slug, title, progress, tail = _row_cells(p)
        who = f"{p.get('owner_name') or '?'}, {p.get('my_role') or 'editor'}"
        console.print(
            Text(f"  {slug:<{widths[0]}}  {title:<{widths[1]}}  {progress:<{widths[2]}}  · {tail}")
            + Text(f"  ({who})", style="dim")
        )
    console.print()
    console.print("[dim]sqr checkin <project> to dig in[/dim]")
