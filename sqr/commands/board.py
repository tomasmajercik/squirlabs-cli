"""`sqr board`."""

from typing import Annotated, Any

import typer

from sqr import api
from sqr.commands import _fmt
from sqr.project import resolve_slug
from sqr.ui import console, header


def _card(task: dict[str, Any]) -> None:
    console.print(f"  [cyan]#{task.get('number', task['id'])}[/cyan] ", end="")
    console.print(task["title"], markup=False, end="")
    note = _fmt.assignee_note(task)
    if note:
        console.print(f"  {note}", style="magenta", end="")
    if task["column"] == "done" and task.get("verified_at"):
        console.print("  ✓ verified", style="dim", end="")
    console.print()
    if task["column"] == "decision" and task.get("question_md"):
        console.print("      ? ", style="yellow", end="")
        console.print(_fmt.first_line(task["question_md"]), markup=False)
        if _fmt.option_list(task):
            console.print(f"        {_fmt.options_inline(task)}", markup=False, style="dim")
    elif task["column"] == "issue" and task.get("blocker_md"):
        console.print("      ! ", style="red", end="")
        console.print(_fmt.first_line(task["blocker_md"]), markup=False)


def board(
    slug: Annotated[str | None, typer.Argument(help="Project slug (default: linked).")] = None,
    project: Annotated[str | None, typer.Option("--project", "-p", help="Project slug.")] = None,
) -> None:
    """Show the board: one section per non-empty column."""
    resolved = resolve_slug(project or slug)
    client = api.client()
    tasks = client.get(f"/projects/{resolved}/tasks")
    subgoals = client.get(f"/projects/{resolved}/subgoals")
    header(f"{resolved} · board")
    active = next((s for s in subgoals if s.get("status") == "active"), None)
    if active:
        console.print(f"[bold]Heading to[/bold] sub-goal {active.get('number', '?')}: ", end="")
        console.print(active["title"], markup=False, end="")
        console.print(
            f"  [dim]{active.get('tasks_done', 0)}/{active.get('tasks_total', 0)}[/dim]", end=""
        )
        if active.get("due_on"):
            console.print(f"  [dim]due {active['due_on']}[/dim]", end="")
            if _fmt.is_overdue(active):
                console.print("  [red]overdue[/red]", end="")
        console.print()
        console.print()
    by_col: dict[str, list[dict[str, Any]]] = {c: [] for c in _fmt.COLUMNS}
    for t in tasks:
        by_col.setdefault(t["column"], []).append(t)
    empty: list[str] = []
    for col in _fmt.COLUMNS:
        items = by_col.get(col, [])
        if not items:
            empty.append(col)
            continue
        console.print(f"[bold]{_fmt.label(col)}[/bold] [dim]({len(items)})[/dim]")
        for t in items:
            _card(t)
        console.print()
    if empty:
        console.print(f"[dim]empty: {', '.join(empty)}[/dim]")


def register(app: typer.Typer) -> None:
    app.command("board")(board)
