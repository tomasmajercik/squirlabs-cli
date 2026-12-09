"""`sqr goal [--edit]` and `sqr sub list | add | start | done`."""

from typing import Annotated, Any

import typer
from rich.markup import escape

from sqr import api
from sqr.project import resolve_slug
from sqr.ui import console, edit_text, ok

sub_app = typer.Typer(help="Sub-goals of a project (changes are owner only).", no_args_is_help=True)

ProjectOpt = Annotated[
    str | None, typer.Option("--project", "-p", help="Project slug (default: from .sqr).")
]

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
    """List sub-goals with progress."""
    slug = resolve_slug(project)
    subs: list[dict[str, Any]] = api.client().get(f"/projects/{slug}/subgoals")
    if not subs:
        console.print('No sub-goals yet. Add one with `sqr --as-me sub add "<title>"`.')
        return
    for s in subs:
        mark = _MARK.get(s["status"], "·")
        progress = f"{s.get('tasks_done', 0)}/{s.get('tasks_total', 0)}"
        console.print(
            f"{mark} [dim]#{s['id']}[/dim] {escape(s['title'])}"
            f"  [dim]{progress} · {s['status']}[/dim]"
        )
        if s.get("done_when_md"):
            console.print(f"    [dim]done when: {escape(s['done_when_md'].strip())}[/dim]")


@sub_app.command("add")
def sub_add(
    title: Annotated[str, typer.Argument(help="Title of the sub-goal.")],
    done_when: Annotated[
        str | None, typer.Option("--done-when", help="What 'done' looks like.")
    ] = None,
    start: Annotated[bool, typer.Option("--start", help="Make it the active sub-goal.")] = False,
    project: ProjectOpt = None,
) -> None:
    """Add a sub-goal (owner only)."""
    slug = resolve_slug(project)
    body: dict[str, Any] = {"title": title}
    if done_when:
        body["done_when_md"] = done_when
    if start:
        body["status"] = "active"
    sub = api.client().post(f"/projects/{slug}/subgoals", body)
    ok(f"Sub-goal #{sub['id']} added{' and active' if start else ''}.")


@sub_app.command("start")
def sub_start(sub_id: Annotated[int, typer.Argument(help="Sub-goal id.", metavar="ID")]) -> None:
    """Make a sub-goal the active one (owner only)."""
    sub = api.client().patch(f"/subgoals/{sub_id}", {"status": "active"})
    ok(f"Sub-goal #{sub['id']} is now active.")


@sub_app.command("done")
def sub_done(sub_id: Annotated[int, typer.Argument(help="Sub-goal id.", metavar="ID")]) -> None:
    """Mark a sub-goal as done (owner only)."""
    sub = api.client().patch(f"/subgoals/{sub_id}", {"status": "done"})
    ok(f"Sub-goal #{sub['id']} is done.")


def register(app: typer.Typer) -> None:
    app.command("goal")(goal)
    app.add_typer(sub_app, name="sub")
