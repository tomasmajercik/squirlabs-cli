"""`sqr space add | rules | list`."""

from typing import Annotated

import typer
from rich.markup import escape

from sqr import api
from sqr.commands._s4util import find_space
from sqr.ui import console, edit_text, ok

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
        "workflow are on its R&W page in the Console.[/dim]"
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


def register(app: typer.Typer) -> None:
    app.add_typer(space_app, name="space")
