"""`sqr goal [--edit]` and `sqr goal list | add | start | done`. `sqr sub ...` is a hidden alias."""

from typing import Annotated, Any

import typer
from rich.markup import escape
from typer.core import TyperGroup

from sqr import api, numbers
from sqr.commands import _collab, _fmt
from sqr.project import resolve_slug
from sqr.ui import console, edit_text, ok


class GoalGroup(TyperGroup):
    """`sqr goal` alone (or `sqr goal <slug> --edit`) shows or edits the top goal; the named
    subcommands (list, add, ...) work on the goals of a project."""

    def parse_args(self, ctx: Any, args: list[str]) -> list[str]:
        if not args or (args[0] not in self.commands and args[0] not in ctx.help_option_names):
            args = ["top", *args]
        return super().parse_args(ctx, args)


sub_app = typer.Typer(
    cls=GoalGroup, help="Goals of a project (changes are owner only).", no_args_is_help=False
)

ProjectOpt = Annotated[
    str | None, typer.Option("--project", "-p", help="Project slug (default: from .sqr).")
]

SubArg = Annotated[str, typer.Argument(metavar="GOAL", help="Goal number or title.")]

_MARK = {"active": "▶", "planned": "·", "done": "✓"}


def goal(
    slug: Annotated[str | None, typer.Argument(help="Project slug (default: from .sqr).")] = None,
    edit: Annotated[bool, typer.Option("--edit", help="Edit the top goal (owner only).")] = False,
    project: ProjectOpt = None,
) -> None:
    """Show the top goal, or edit it in $EDITOR."""
    slug = resolve_slug(project or slug)
    client = api.client()
    proj = client.get(f"/projects/{slug}")
    if not edit:
        console.print(f"[bold]{escape(proj['name'])}[/bold]  [dim]{escape(slug)}[/dim]")
        console.print()
        text = (proj.get("top_goal_md") or "").strip()
        if text:
            console.print(text, markup=False)
        else:
            console.print("[dim]No top goal yet. Set one with `sqr --as-me goal --edit`.[/dim]")
        return
    new = edit_text(proj.get("top_goal_md") or "")
    if new is None:
        console.print("No changes.")
        return
    clearing = not new.strip() and (proj.get("top_goal_md") or "").strip()
    if clearing and not typer.confirm("Clear the top goal?", default=False):
        console.print("Left as it was.")
        return
    client.patch(f"/projects/{slug}", {"top_goal_md": new})
    ok(f"Top goal of '{slug}' saved.")


@sub_app.command("list")
def sub_list(project: ProjectOpt = None) -> None:
    """List goals with progress."""
    slug = resolve_slug(project)
    subs: list[dict[str, Any]] = api.client().get(f"/projects/{slug}/subgoals")
    if not subs:
        console.print('No goals yet. Add one with `sqr --as-me goal add "<title>"`.')
        return
    for s in subs:
        mark = _MARK.get(s["status"], "·")
        progress = f"{s.get('tasks_done', 0)}/{s.get('tasks_total', 0)}"
        bits = [progress, s["status"]]
        if s.get("auto_closed_at") and s["status"] == "done":
            bits.append("closed by itself")
        text = " · ".join(bits)
        console.print(
            f"{mark} [dim]goal {s.get('number', '?')}[/dim] {escape(s['title'])}"
            f"  [dim]{text}[/dim]",
            end="",
        )
        if s.get("due_on"):
            console.print(f"  [dim]due {s['due_on']}[/dim]", end="")
            if _fmt.is_overdue(s):
                console.print("  [red]overdue[/red]", end="")
        console.print()
        if s.get("done_when_md"):
            console.print(f"    [dim]done when: {escape(s['done_when_md'].strip())}[/dim]")


@sub_app.command("add")
def sub_add(
    title: Annotated[str, typer.Argument(help="Title of the goal.")],
    done_when: Annotated[
        str | None, typer.Option("--done-when", help="What 'done' looks like.")
    ] = None,
    start: Annotated[bool, typer.Option("--start", help="Make it the active goal.")] = False,
    due: Annotated[str | None, typer.Option("--due", help="Deadline, YYYY-MM-DD.")] = None,
    for_: Annotated[
        str | None,
        typer.Option("--for", help="Who is responsible (e-mail, name or me; shared projects)."),
    ] = None,
    project: ProjectOpt = None,
) -> None:
    """Add a goal (owner only)."""
    body: dict[str, Any] = {"title": title}
    if done_when:
        body["done_when_md"] = done_when
    if start:
        body["status"] = "active"
    if due is not None:
        body["due_on"] = _fmt.parse_date(due)
    slug = resolve_slug(project)
    client = api.client()
    if for_ is not None:
        body["responsible_user_id"] = _collab.person(client, slug, for_)["user_id"]
    sub = client.post(f"/projects/{slug}/subgoals", body)
    if _collab.pending(sub):
        return
    ok(f"Goal {sub['number']} added{' and active' if start else ''}.")


def _patch(sub_ref: str, project: str | None, body: dict[str, Any]) -> dict[str, Any]:
    slug = resolve_slug(project)
    client = api.client()
    found = numbers.subgoal(client, slug, sub_ref)
    return client.patch(f"/subgoals/{found['id']}", body)  # type: ignore[no-any-return]


@sub_app.command("owner")
def sub_owner(
    sub_ref: SubArg,
    who: Annotated[str, typer.Argument(help="E-mail, name or `me`.")],
    project: ProjectOpt = None,
) -> None:
    """Set who is responsible for a goal (shared projects; goal writes may be owner only)."""
    slug = resolve_slug(project)
    client = api.client()
    found = numbers.subgoal(client, slug, sub_ref)
    chosen = _collab.person(client, slug, who)
    sub = client.patch(f"/subgoals/{found['id']}", {"responsible_user_id": chosen["user_id"]})
    if _collab.pending(sub):
        return
    ok(f"Goal {found['number']} is now {chosen['name']}'s.")


@sub_app.command("start")
def sub_start(sub_ref: SubArg, project: ProjectOpt = None) -> None:
    """Make a goal the active one (owner only)."""
    sub = _patch(sub_ref, project, {"status": "active"})
    ok(f"Goal {sub['number']} is now active.")


@sub_app.command("done")
def sub_done(sub_ref: SubArg, project: ProjectOpt = None) -> None:
    """Mark a goal as done (owner only)."""
    sub = _patch(sub_ref, project, {"status": "done"})
    ok(f"Goal {sub['number']} is done.")


@sub_app.command("due")
def sub_due(
    sub_ref: SubArg,
    date: Annotated[str, typer.Argument(help="YYYY-MM-DD, or `none` to clear.")],
    project: ProjectOpt = None,
) -> None:
    """Set or clear a goal's deadline (owner only)."""
    due = _fmt.parse_due(date)
    sub = _patch(sub_ref, project, {"due_on": due})
    if due is None:
        ok(f"Goal {sub['number']} has no deadline.")
    else:
        ok(f"Goal {sub['number']} is due {due}.")


@sub_app.command("reopen")
def sub_reopen(sub_ref: SubArg, project: ProjectOpt = None) -> None:
    """Reopen a goal that is done, e.g. one that closed itself (owner only)."""
    slug = resolve_slug(project)
    client = api.client()
    found = numbers.subgoal(client, slug, sub_ref)
    sub = client.post(f"/subgoals/{found['id']}/reopen")
    ok(f"Goal {sub['number']} is open again ({sub['status']}).")


@sub_app.command("rm")
def sub_rm(
    sub_ref: SubArg,
    yes: Annotated[bool, typer.Option("--yes", "-y", help="Don't ask for confirmation.")] = False,
    project: ProjectOpt = None,
) -> None:
    """Delete a goal; its tasks stay and lose it (owner only: use --as-me)."""
    slug = resolve_slug(project)
    client = api.client()
    found = numbers.subgoal(client, slug, sub_ref)
    tasks: list[dict[str, Any]] = client.get(f"/projects/{slug}/tasks", subgoal_id=found["id"])
    n = len(tasks)
    stay = (
        f"Its {n} task{'s' if n != 1 else ''} stay on the board without a goal."
        if n
        else "It has no tasks."
    )
    if not yes and not typer.confirm(
        f'Delete goal {found["number"]} "{found["title"]}"? {stay}', default=False
    ):
        console.print("Left as it was.")
        raise typer.Exit(1)
    result = client.delete(f"/subgoals/{found['id']}")
    unlinked = (result or {}).get("tasks_unlinked", n)
    ok(
        f"Deleted goal {found['number']}. "
        f"{unlinked} task{'s' if unlinked != 1 else ''} lost the goal."
    )


def register(app: typer.Typer) -> None:
    sub_app.command("top")(goal)
    app.add_typer(sub_app, name="goal")
    app.add_typer(sub_app, name="sub", hidden=True)
