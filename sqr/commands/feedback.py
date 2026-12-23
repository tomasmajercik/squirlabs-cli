"""`sqr feedback "text"`: send a bug report or an idea about sqr to its owner."""

import sys
from typing import Annotated, Literal

import typer

from sqr import __version__, api
from sqr.clean import clean
from sqr.ui import console, fail, ok

Kind = Literal["bug", "idea", "other"]


def feedback(
    text: Annotated[
        str | None,
        typer.Argument(help="What to report. '-' or nothing reads stdin."),
    ] = None,
    kind: Annotated[
        str, typer.Option("--type", help="bug, idea or other.", show_default=True)
    ] = "other",
    contact: Annotated[
        bool,
        typer.Option("--contact/--no-contact", help="OK for the owner to contact the user."),
    ] = False,
) -> None:
    """Send feedback about sqr (a bug, an idea or a note) to its owner.

    Meant for the agent to send on the user's behalf when the user wants to report something.
    """
    if kind not in ("bug", "idea", "other"):
        fail(f"'{kind}' is not a feedback type.", "Use bug, idea or other.")
    if text is None or text == "-":
        if text is None and sys.stdin.isatty():
            fail("Give the feedback text, or pipe it in.", 'Example: sqr feedback "..." --type bug')
        text = sys.stdin.read()
    text = clean(text or "").strip()
    if not text:
        fail("The feedback is empty. Nothing sent.")
    if len(text) > 5000:
        fail(f"The feedback is too long ({len(text)} characters, the limit is 5000).")
    resp = api.client().request(
        "POST",
        "/feedback",
        json={
            "kind": kind,
            "text": text,
            "may_contact": contact,
            "page": "cli",
            "source": "cli",
            "client_version": __version__,
        },
        allow=(429,),
    )
    if resp.status_code == 429:
        fail("Too much feedback sent in the last hour.", "Try again later.")
    ok("Thanks. Feedback sent.")
    console.print("[dim]The sqr owner reads every note.[/dim]")


def register(app: typer.Typer) -> None:
    app.command("feedback")(feedback)
