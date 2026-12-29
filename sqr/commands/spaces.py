"""`sqr space add | rules | list | rm`."""

from typing import Annotated, Any

import typer
from rich.markup import escape

from sqr import api
from sqr.commands._s4util import find_space
from sqr.project import safe_linked_slug
from sqr.ui import console, edit_text, fail, ok

space_app = typer.Typer(
    help="Spaces: areas of life, with working-style rules.", no_args_is_help=True
)


@space_app.command("add")
def add(name: Annotated[str, typer.Argument(help="Name of the new space.")]) -> None:
    """Create a space."""
    space = api.client().post("/spaces", {"name": name})
    ok(f"Space '{space['name']}' is ready.")


@space_app.command("rules")
def rules(name: Annotated[str, typer.Argument(help="Name of the space.")]) -> None:
    """Edit a space's own rule in $EDITOR (owner only: use --as-me)."""
    client = api.client()
    space = find_space(client, name)
    new = edit_text(space.get("rules_md") or "")
    if new is None:
        console.print("No changes.")
        return
    client.patch(f"/spaces/{space['id']}", {"rules_md": new})
    ok(f"Rules for '{space['name']}' saved.")
    console.print(
        "[dim]It applies to every project of this space. Each project's rules and "
        "orchestration are on its R&O page in the Console.[/dim]"
    )


@space_app.command("list")
def list_spaces() -> None:
    """List spaces."""
    spaces = api.client().get("/spaces")
    if not spaces:
        console.print("No spaces yet. Create one with `sqr space add <name>`.")
        return
    for space in spaces:
        has_rules = "rules set" if (space.get("rules_md") or "").strip() else "no rules"
        console.print(f"{escape(space['name'])}  [dim]{has_rules}[/dim]")


@space_app.command("rm")
def rm(
    name: Annotated[str, typer.Argument(help="Name of the space.")],
    yes: Annotated[bool, typer.Option("--yes", "-y", help="Don't ask for confirmation.")] = False,
) -> None:
    """Delete a space and every project in it, with everything in them (owner only: --as-me)."""
    client = api.client()
    space = find_space(client, name)
    projects: list[dict[str, Any]] = client.get(
        "/projects", space_id=space["id"], include_archived="true"
    )
    if not yes:
        if projects:
            console.print(
                "These projects will be deleted, with all their tasks, goals and sessions:"
            )
            for p in projects:
                console.print(f"  {p['slug']}  ({p['name']})", markup=False)
        else:
            console.print("This space has no projects.")
        typed = typer.prompt(
            f"Type the space name ({space['name']}) to delete it", default="", show_default=False
        )
        if typed.strip() != space["name"]:
            fail("The name did not match. Nothing was deleted.")
    result = client.delete(f"/spaces/{space['id']}")
    gone = (result or {}).get("deleted_projects", [])
    ok(f"Deleted space '{space['name']}' and {len(gone)} project{'s' if len(gone) != 1 else ''}.")
    _note_if_linked(gone)


def _note_if_linked(slugs: list[str]) -> None:
    linked = safe_linked_slug()
    if linked is not None and linked in slugs:
        console.print(
            f"This folder was linked to '{linked}'. Run `sqr init` to link it to a project again."
        )


def register(app: typer.Typer) -> None:
    app.add_typer(space_app, name="space")
