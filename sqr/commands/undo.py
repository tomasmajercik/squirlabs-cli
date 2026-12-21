"""`sqr undo <event>`."""

from typing import Annotated

import typer

from sqr import api
from sqr.ui import fail, ok


def undo(event_id: Annotated[int, typer.Argument(help="Event id (see `sqr task show`).")]) -> None:
    """Undo one task event."""
    if event_id < 1:
        fail(f"'{event_id}' is not an event id.")
    result = api.client().post(f"/events/{event_id}/undo")
    task = result.get("task") if isinstance(result, dict) else None
    if task is None:
        ok("Undone. The task was removed.")
    else:
        ok(f"Undone. #{task.get('number', task['id'])} is back the way it was.")


def register(app: typer.Typer) -> None:
    app.command("undo")(undo)
