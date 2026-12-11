"""`sqr task add | mv | edit | show`."""

from typing import Annotated, Any

import typer

from sqr import api
from sqr.commands import _fmt
from sqr.project import resolve_slug
from sqr.ui import console, fail, ok

task_app = typer.Typer(help="Add, move, edit and inspect tasks.", no_args_is_help=True)


@task_app.command("add")
def add(
    title: Annotated[str, typer.Argument(help="Task title.")],
    column: Annotated[str, typer.Option("--column", "-c", help="Column to put it in.")] = "todo",
    sub: Annotated[
        int | None, typer.Option("--sub", help="Sub-goal id (default: the active one).")
    ] = None,
    no_sub: Annotated[bool, typer.Option("--no-sub", help="Don't attach to a sub-goal.")] = False,
    notes: Annotated[str | None, typer.Option("--notes", help="Notes (markdown).")] = None,
    project: Annotated[str | None, typer.Option("--project", "-p", help="Project slug.")] = None,
) -> None:
    """Stash a new task on the board."""
    col = _fmt.parse_column(column)
    if col == "decision":
        fail("A decision task needs a question.", 'Use `sqr ask <task> "question"` instead.')
    if not title.strip():
        fail("The title is empty.")
    body: dict[str, Any] = {"title": title.strip(), "column": col}
    if notes is not None:
        body["notes_md"] = notes
    slug = resolve_slug(project)
    client = api.client()
    if sub is None and not no_sub:
        # DECISION: a task added without --sub goes under the active sub-goal (if any), so the
        # sub-goal's progress counts it. --no-sub opts out.
        subgoals = client.get(f"/projects/{slug}/subgoals")
        sub = next((s["id"] for s in subgoals if s.get("status") == "active"), None)
    if sub is not None and not no_sub:
        body["subgoal_id"] = sub
    task = client.post(f"/projects/{slug}/tasks", body)
    ok(f"#{task['id']} added to {task['column']}")


@task_app.command("mv")
def mv(
    task_id: Annotated[str, typer.Argument(metavar="TASK", help="Task id, e.g. 12 or #12.")],
    column: Annotated[str, typer.Argument(help="Target column.")],
    position: Annotated[
        int | None, typer.Option("--position", help="Place at this position (0 = top).")
    ] = None,
) -> None:
    """Move a task to another column."""
    tid = _fmt.parse_task_id(task_id)
    col = _fmt.parse_column(column)
    if col == "decision":
        fail(
            "A task can only enter decision with a question.",
            f'Use `sqr ask {tid} "question"` instead.',
        )
    body: dict[str, Any] = {"column": col}
    if position is not None:
        body["position"] = position
    task = api.client().patch(f"/tasks/{tid}", body)
    ok(f"#{task['id']} → {task['column']}")


@task_app.command("edit")
def edit(
    task_id: Annotated[str, typer.Argument(metavar="TASK", help="Task id, e.g. 12 or #12.")],
    title: Annotated[str | None, typer.Option("--title", help="New title.")] = None,
    notes: Annotated[str | None, typer.Option("--notes", help="Replace the notes.")] = None,
    sub: Annotated[int | None, typer.Option("--sub", help="Sub-goal id.")] = None,
    blocker: Annotated[
        str | None, typer.Option("--blocker", help="What blocks it (empty string clears).")
    ] = None,
) -> None:
    """Change a task's title, notes, sub-goal or blocker."""
    tid = _fmt.parse_task_id(task_id)
    body: dict[str, Any] = {}
    if title is not None:
        if not title.strip():
            fail("The title is empty.")
        body["title"] = title.strip()
    if notes is not None:
        body["notes_md"] = notes
    if sub is not None:
        body["subgoal_id"] = sub
    if blocker is not None:
        body["blocker_md"] = blocker.strip() or None
    if not body:
        fail("Nothing to change.", "Pass --title, --notes, --sub or --blocker.")
    task = api.client().patch(f"/tasks/{tid}", body)
    ok(f"#{task['id']} updated")


@task_app.command("show")
def show(
    task_id: Annotated[str, typer.Argument(metavar="TASK", help="Task id, e.g. 12 or #12.")],
) -> None:
    """Show a task and its event history (use an event id with `sqr undo`)."""
    tid = _fmt.parse_task_id(task_id)
    t = api.client().get(f"/tasks/{tid}")
    console.print(f"[bold]#{t['id']}  {t['title']}[/bold]")
    console.print(f"  column     {_fmt.label(t['column']).lower()}")
    if t["column"] == "done" and t.get("verified_at"):
        console.print("  [dim]✓ verified[/dim]")
    console.print(f"  sub-goal   {t['subgoal_id'] if t.get('subgoal_id') is not None else '-'}")
    if t.get("question_md"):
        console.print(f"  question   {t['question_md']}")
    if t.get("blocker_md"):
        console.print(f"  blocker    {t['blocker_md']}")
    if t.get("notes_md"):
        console.print("  notes")
        for line in t["notes_md"].splitlines():
            console.print(f"    {line}", markup=False)
    events = t.get("events") or []
    console.print()
    console.print("[bold]History[/bold]  [dim](undo with `sqr undo <event>`)[/dim]")
    if not events:
        console.print("  [dim]no events[/dim]")
    for e in events:
        line = (
            f"  [cyan]{e['id']:>4}[/cyan]  {e['kind']:<7} {_fmt.who(e):<12} "
            f"[dim]{_fmt.when(e.get('created_at'))}[/dim]  "
        )
        console.print(line, end="")
        console.print(_fmt.describe_event(e), markup=False, end="")
        console.print("  [dim](undone)[/dim]" if e.get("undone_at") else "")


@task_app.command("verify")
def verify(
    task_id: Annotated[str, typer.Argument(metavar="TASK", help="Task id, e.g. 12 or #12.")],
    undo: Annotated[bool, typer.Option("--undo", help="Remove the verified mark.")] = False,
) -> None:
    """Mark a done task as verified (your action: always uses your user token)."""
    tid = _fmt.parse_task_id(task_id)
    api.client(as_me_override=True).patch(f"/tasks/{tid}", {"verified": not undo})
    ok(f"#{tid} is no longer marked verified" if undo else f"#{tid} verified")


def register(app: typer.Typer) -> None:
    app.add_typer(task_app, name="task")
