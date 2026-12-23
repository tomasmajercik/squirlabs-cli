"""`sqr task add | mv | edit | show | verify`. People type task numbers (#12), never ids."""

from typing import Annotated, Any

import typer
from rich.markup import escape

from sqr import api, numbers, tips
from sqr.clean import clean
from sqr.commands import _collab, _fmt
from sqr.project import resolve_slug
from sqr.ui import console, fail, ok

task_app = typer.Typer(help="Add, move, edit and inspect tasks.", no_args_is_help=True)

ProjectOpt = Annotated[
    str | None, typer.Option("--project", "-p", help="Project slug (default: from .sqr).")
]
TaskArg = Annotated[str, typer.Argument(metavar="TASK", help="Task number, e.g. 12 or #12.")]
ForOpt = Annotated[
    str | None,
    typer.Option(
        "--for",
        help="agent, human or anyone; or a person of a shared project (e-mail, name or me). "
        "On edit, `inherit` goes back to the goal's person.",
    ),
]


def _apply_for(
    body: dict[str, Any], client: api.Api, slug: str, raw: str, *, can_inherit: bool
) -> None:
    """Put `--for <value>` into the request: the assignee or the responsible person."""
    kind = _fmt.for_kind(raw)
    if kind == "assignee":
        body["assignee"] = _fmt.parse_assignee(raw)
    elif kind == "inherit":
        if not can_inherit:
            fail("Nothing to inherit yet.", "`--for inherit` works on `sqr task edit`.")
        body["responsible_user_id"] = None
    else:
        body["responsible_user_id"] = _collab.person(client, slug, raw)["user_id"]


@task_app.command("add")
def add(
    title: Annotated[str, typer.Argument(help="Task title.")],
    column: Annotated[str, typer.Option("--column", "-c", help="Column to put it in.")] = "todo",
    goal: Annotated[
        str | None,
        typer.Option("--goal", help="Goal number or title (default: the active one)."),
    ] = None,
    no_goal: Annotated[bool, typer.Option("--no-goal", help="Don't attach to a goal.")] = False,
    sub: Annotated[str | None, typer.Option("--sub", hidden=True)] = None,  # old name of --goal
    no_sub: Annotated[bool, typer.Option("--no-sub", hidden=True)] = False,  # old --no-goal
    notes: Annotated[str | None, typer.Option("--notes", help="Notes (markdown).")] = None,
    for_: ForOpt = None,
    project: ProjectOpt = None,
) -> None:
    """Stash a new task on the board."""
    sub = goal if goal is not None else sub
    no_sub = no_goal or no_sub
    col = _fmt.parse_column(column)
    if col == "decision":
        fail("A decision task needs a question.", 'Use `sqr ask <task> "question"` instead.')
    if not title.strip():
        fail("The title is empty.")
    body: dict[str, Any] = {"title": title.strip(), "column": col}
    if notes is not None:
        body["notes_md"] = clean(notes)
    slug = resolve_slug(project)
    client = api.client()
    if for_ is not None:
        _apply_for(body, client, slug, for_, can_inherit=False)
    if sub is not None and not no_sub:
        body["subgoal_id"] = numbers.subgoal(client, slug, sub)["id"]
    elif not no_sub:
        # DECISION: a task added without --goal goes under the active goal (if any), so the
        # goal's progress counts it. --no-goal opts out.
        subgoals = client.get(f"/projects/{slug}/subgoals")
        active = next((s["id"] for s in subgoals if s.get("status") == "active"), None)
        if active is not None:
            body["subgoal_id"] = active
    task = client.post(f"/projects/{slug}/tasks", body)
    if _collab.pending(task):
        return
    ok(f"#{task['number']} added to {task['column']}")
    tips.show("task_add", client=client)


def _subgoal_closed_note(client: api.Api, slug: str, task: dict[str, Any]) -> None:
    """After a delete: say so if the task's goal closed itself. Never fails the delete."""
    try:
        if task.get("subgoal_id") is None:
            return
        subs = client.get(f"/projects/{slug}/subgoals")
        sub = next((s for s in subs if s["id"] == task["subgoal_id"]), None)
        if sub and sub.get("auto_closed_at") and sub.get("status") == "done":
            console.print(f"Goal {sub['number']} closed itself.", markup=False)
    except Exception:  # noqa: BLE001 - a note must never fail the delete
        return


def _closed_note(client: api.Api, slug: str, task: dict[str, Any]) -> None:
    """After a move to done: say so if the task's goal closed itself. Never fails the move."""
    try:
        if task.get("column") != "done" or task.get("subgoal_id") is None:
            return
        subs = client.get(f"/projects/{slug}/subgoals")
        sub = next((s for s in subs if s["id"] == task["subgoal_id"]), None)
        if sub and sub.get("auto_closed_at") and sub.get("status") == "done":
            console.print(
                f"Goal {sub['number']} closed itself: all its tasks are done.", markup=False
            )
    except (typer.Exit, KeyError, TypeError, AttributeError):
        return


@task_app.command("mv")
def mv(
    task_ref: TaskArg,
    column: Annotated[str, typer.Argument(help="Target column.")],
    position: Annotated[
        int | None, typer.Option("--position", help="Place at this position (0 = top).")
    ] = None,
    project: ProjectOpt = None,
) -> None:
    """Move a task to another column."""
    n = numbers.parse(task_ref)
    col = _fmt.parse_column(column)
    if col == "decision":
        fail(
            "A task can only enter decision with a question.",
            f'Use `sqr ask {n} "question"` instead.',
        )
    slug = resolve_slug(project)
    client = api.client()
    found = numbers.task(client, slug, task_ref)
    body: dict[str, Any] = {"column": col}
    if position is not None:
        body["position"] = position
    task = client.patch(f"/tasks/{found['id']}", body)
    if _collab.pending(task):
        return
    ok(f"#{task.get('number', n)} → {task['column']}")
    _closed_note(client, slug, task)


@task_app.command("edit")
def edit(
    task_ref: TaskArg,
    title: Annotated[str | None, typer.Option("--title", help="New title.")] = None,
    notes: Annotated[str | None, typer.Option("--notes", help="Replace the notes.")] = None,
    goal: Annotated[str | None, typer.Option("--goal", help="Goal number or title.")] = None,
    sub: Annotated[str | None, typer.Option("--sub", hidden=True)] = None,  # old name of --goal
    blocker: Annotated[
        str | None, typer.Option("--blocker", help="What blocks it (empty string clears).")
    ] = None,
    for_: ForOpt = None,
    project: ProjectOpt = None,
) -> None:
    """Change a task's title, notes, goal, blocker or who it is for."""
    numbers.parse(task_ref)
    sub = goal if goal is not None else sub
    body: dict[str, Any] = {}
    if title is not None:
        if not title.strip():
            fail("The title is empty.")
        body["title"] = title.strip()
    if notes is not None:
        body["notes_md"] = clean(notes)
    if blocker is not None:
        body["blocker_md"] = blocker.strip() or None
    if not body and sub is None and for_ is None:
        fail("Nothing to change.", "Pass --title, --notes, --goal, --blocker or --for.")
    slug = resolve_slug(project)
    client = api.client()
    found = numbers.task(client, slug, task_ref)
    if for_ is not None:
        _apply_for(body, client, slug, for_, can_inherit=True)
    if sub is not None:
        body["subgoal_id"] = numbers.subgoal(client, slug, sub)["id"]
    task = client.patch(f"/tasks/{found['id']}", body)
    if _collab.pending(task):
        return
    ok(f"#{task.get('number', found['number'])} updated")


@task_app.command("show")
def show(task_ref: TaskArg, project: ProjectOpt = None) -> None:
    """Show a task and its event history (use an event id with `sqr undo`)."""
    slug = resolve_slug(project)
    client = api.client()
    found = numbers.task(client, slug, task_ref)
    t = client.get(f"/tasks/{found['id']}")
    console.print(f"[bold]#{t['number']}  {t['title']}[/bold]")
    if t.get("legacy_number") is not None and t["legacy_number"] != t["number"]:
        console.print(f"  [dim]was #{t['legacy_number']}[/dim]")
    console.print(f"  column     {_fmt.label(t['column']).lower()}")
    note = _fmt.assignee_note(t)
    if note:
        console.print(f"  for        {note.removeprefix('for ')}")
    if t.get("responsible_name"):
        origin = "from the goal" if t.get("responsible_inherited") else "set on the task"
        console.print(f"  responsible {escape(t['responsible_name'])}  [dim]({origin})[/dim]")
    for label_, key in (("waits on", "waits_on"), ("blocking", "blocking")):
        for dep in t.get(key) or []:
            who_ = (
                f" ({dep['responsible_name']}, {dep['column']})"
                if dep.get("responsible_name")
                else f" ({dep['column']})"
            )
            console.print(f"  {label_:<10} #{dep['number']} {escape(dep['title'])}{escape(who_)}")
    if t["column"] == "done" and t.get("verified_at"):
        console.print("  [dim]✓ verified[/dim]")
    sub_no = t.get("subgoal_number")
    console.print(f"  goal       {sub_no if sub_no is not None else '-'}")
    if t.get("question_md"):
        console.print(f"  question   {t['question_md']}")
        for i, o in enumerate(_fmt.option_list(t), 1):
            console.print(f"    {_fmt.option_label(t, i, o)}", markup=False)
            console.print(f"       [dim]{_fmt.answer_command(t, i)}[/dim]")
    if t.get("blocker_md"):
        console.print(f"  blocker    {t['blocker_md']}")
    if t.get("notes_md"):
        console.print("  notes")
        for line in t["notes_md"].splitlines():
            console.print(f"    {line}", markup=False)
    events = t.get("events") or []
    names = any(e.get("user_name") for e in events) and _collab.is_shared(
        _collab.members(client, slug)
    )
    console.print()
    task_numbers: dict[int, int] = {}
    people_names: dict[int, str] = {}
    if any(
        "waits_on" in {**(e.get("before_json") or {}), **(e.get("after_json") or {})}
        or "responsible_user_id" in {**(e.get("before_json") or {}), **(e.get("after_json") or {})}
        for e in events
    ):
        for dep in [*(t.get("waits_on") or []), *(t.get("blocking") or [])]:
            if dep.get("task_id") is not None and dep.get("number") is not None:
                task_numbers[dep["task_id"]] = dep["number"]
        try:
            for other in client.get(f"/projects/{slug}/tasks"):
                if other.get("id") is not None and other.get("number") is not None:
                    task_numbers[other["id"]] = other["number"]
            for p in _collab.people(_collab.members(client, slug)):
                if p.get("user_id") is not None:
                    people_names[p["user_id"]] = str(p["name"])
        except Exception:
            pass
    console.print("[bold]History[/bold]  [dim](undo with `sqr undo <event>`)[/dim]")
    if not events:
        console.print("  [dim]no events[/dim]")
    width = max([12, *(len(_fmt.who(e, names=names)) for e in events)])
    for e in events:
        line = (
            f"  [cyan]{e['id']:>4}[/cyan]  {e['kind']:<7} {_fmt.who(e, names=names):<{width}} "
            f"[dim]{_fmt.when(e.get('created_at'))}[/dim]  "
        )
        console.print(line, end="")
        console.print(_fmt.describe_event(e, task_numbers, people_names), markup=False, end="")
        console.print("  [dim](undone)[/dim]" if e.get("undone_at") else "")


@task_app.command("rm")
def rm(task_ref: TaskArg, project: ProjectOpt = None) -> None:
    """Delete a task (an agent may delete only tasks it created; use --as-me for the rest)."""
    slug = resolve_slug(project)
    client = api.client()
    found = numbers.task(client, slug, task_ref)
    result = client.delete(f"/tasks/{found['id']}")
    if _collab.pending(result):
        return
    event_id = (result or {}).get("event", {}).get("id")
    title = found.get("title", "")
    undo = "sqr --as-me undo" if client.as_me else "sqr undo"
    line = f'Deleted task #{found["number"]} "{title}".'
    if event_id is not None:
        line += f" Undo: {undo} {event_id}"
    ok(line, soft_wrap=True)
    _subgoal_closed_note(client, slug, found)


@task_app.command("verify")
def verify(
    task_ref: TaskArg,
    undo: Annotated[bool, typer.Option("--undo", help="Remove the verified mark.")] = False,
    project: ProjectOpt = None,
) -> None:
    """Mark a done task as verified (your action: always uses your user token)."""
    n = numbers.parse(task_ref)
    slug = resolve_slug(project)
    client = api.client(as_me_override=True)
    found = numbers.task(client, slug, task_ref)
    result = client.patch(f"/tasks/{found['id']}", {"verified": not undo})
    if _collab.pending(result):
        return
    ok(f"#{n} is no longer marked verified" if undo else f"#{n} verified")


@task_app.command("wait-on")
def wait_on(
    task_ref: TaskArg,
    other_ref: Annotated[
        str, typer.Argument(metavar="OTHER", help="The task it waits on, e.g. 15 or #15.")
    ],
    remove: Annotated[
        bool, typer.Option("--remove", help="It no longer waits on that task.")
    ] = False,
    project: ProjectOpt = None,
) -> None:
    """Record that a task waits on another one (same project)."""
    slug = resolve_slug(project)
    client = api.client()
    found = numbers.task(client, slug, task_ref)
    other = numbers.task(client, slug, other_ref)
    if found["id"] == other["id"]:
        fail("A task can't wait on itself.")
    if remove:
        result = client.delete(f"/tasks/{found['id']}/waits-on/{other['id']}")
    else:
        result = client.post(f"/tasks/{found['id']}/waits-on", {"task_id": other["id"]})
    if _collab.pending(result):
        return
    n, m = found["number"], other["number"]
    ok(f"#{n} no longer waits on #{m}" if remove else f"#{n} now waits on #{m}")


def register(app: typer.Typer) -> None:
    app.add_typer(task_app, name="task")
