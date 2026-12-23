"""`sqr project rm <slug>`: delete a project and everything in it (owner only)."""

from typing import Annotated

import typer
from rich.markup import escape

from sqr import api
from sqr.project import safe_linked_slug
from sqr.ui import console, fail, ok

project_app = typer.Typer(help="Projects.", no_args_is_help=True)


@project_app.command("rm")
def rm(
    slug: Annotated[str, typer.Argument(help="Slug of the project to delete.")],
    yes: Annotated[bool, typer.Option("--yes", "-y", help="Don't ask for confirmation.")] = False,
) -> None:
    """Delete a project with all its tasks, goals, sessions and reminders (owner only: --as-me).

    This cannot be undone.
    """
    client = api.client()
    if not yes:
        proj = client.get(f"/projects/{slug}")
        console.print(
            f"This deletes '{escape(proj['name'])}' with all its tasks, goals, sessions, "
            "saved contexts and reminders. It cannot be undone."
        )
        typed = typer.prompt(
            "Type the project slug to delete it and everything in it",
            default="",
            show_default=False,
        )
        if typed.strip() != slug:
            fail("The slug did not match. Nothing was deleted.")
    client.delete(f"/projects/{slug}")
    ok(f"Deleted project '{slug}'.")
    if safe_linked_slug() == slug:
        console.print(
            "This folder was linked to it. Run `sqr init` to link it to a project again "
            "(the .sqr file is left as it is)."
        )


def register(app: typer.Typer) -> None:
    app.add_typer(project_app, name="project")
