"""`sqr propose`, `sqr review`, `sqr web`."""

import os
import sys
import webbrowser
from pathlib import Path
from typing import Annotated, Any

import typer
from rich.text import Text

from sqr import api, checkin_view
from sqr.project import InvalidLink, linked_slug, resolve_slug
from sqr.ui import console, fail, ok

ProjectOpt = Annotated[
    str | None, typer.Option("--project", "-p", help="Project slug (default: from .sqr).")
]
WhyOpt = Annotated[str, typer.Option("--why", help="Why you propose this (required).")]
SessionOpt = Annotated[
    int | None, typer.Option("--session", help="Session id this proposal came from.")
]

propose_app = typer.Typer(
    help="Propose a goal-level change. The user accepts or rejects it at check-in.",
    no_args_is_help=True,
)
review_app = typer.Typer(
    help="Pending proposals. Accept or reject as yourself: `sqr --as-me review accept <id>`.",
    invoke_without_command=True,
    no_args_is_help=False,
)

CONSOLE_URL_ENV = "SQR_CONSOLE_URL"
DEFAULT_CONSOLE_URL = "http://localhost:5173"


def _post(
    project: str | None, kind: str, payload: dict[str, Any], why: str, session: int | None
) -> None:
    if not why.strip():
        fail("--why is required.", "Say in one sentence why you propose this.")
    slug = resolve_slug(project)
    body = {"kind": kind, "payload": payload, "why": why.strip(), "session_id": session}
    p = api.client().post(f"/projects/{slug}/proposals", body)
    ok(f"Proposal #{p['id']} stashed for the user's review.")


@propose_app.command("rewrite-goal")
def rewrite_goal(
    why: WhyOpt,
    text: Annotated[
        str | None, typer.Option("--text", help="The new top goal ('-' reads stdin).")
    ] = None,
    file: Annotated[
        Path | None, typer.Option("--file", help="Read the new top goal from this file.")
    ] = None,
    project: ProjectOpt = None,
    session: SessionOpt = None,
) -> None:
    """Propose a new top goal."""
    if (text is None) == (file is None):
        fail("Give the new goal with exactly one of --text or --file.")
    if file is not None:
        try:
            new = file.read_text(encoding="utf-8")
        except OSError as e:
            fail(f"Can't read {file}: {e.strerror}.")
    elif text == "-":
        new = sys.stdin.read()
    else:
        new = text or ""
    if not new.strip():
        fail("The new goal is empty.")
    _post(project, "rewrite_goal", {"top_goal_md": new.strip()}, why, session)


@propose_app.command("add-subgoal")
def add_subgoal(
    title: Annotated[str, typer.Argument(help="Title of the sub-goal.")],
    why: WhyOpt,
    done_when: Annotated[
        str | None, typer.Option("--done-when", help="What done looks like.")
    ] = None,
    project: ProjectOpt = None,
    session: SessionOpt = None,
) -> None:
    """Propose a new sub-goal."""
    payload: dict[str, Any] = {"title": title}
    if done_when:
        payload["done_when_md"] = done_when
    _post(project, "add_subgoal", payload, why, session)


@propose_app.command("activate-subgoal")
def activate_subgoal(
    subgoal_id: Annotated[int, typer.Argument(metavar="ID", help="Sub-goal id.")],
    why: WhyOpt,
    project: ProjectOpt = None,
    session: SessionOpt = None,
) -> None:
    """Propose making a sub-goal the active one."""
    _post(project, "activate_subgoal", {"subgoal_id": subgoal_id}, why, session)


@propose_app.command("complete-subgoal")
def complete_subgoal(
    subgoal_id: Annotated[int, typer.Argument(metavar="ID", help="Sub-goal id.")],
    why: WhyOpt,
    project: ProjectOpt = None,
    session: SessionOpt = None,
) -> None:
    """Propose marking a sub-goal as done."""
    _post(project, "complete_subgoal", {"subgoal_id": subgoal_id}, why, session)


@review_app.callback()
def review(ctx: typer.Context, project: ProjectOpt = None) -> None:
    """List pending proposals (rewrites show old vs new)."""
    # DECISION: no positional slug here, because it would swallow the `accept` / `reject`
    # subcommand names. Use -p/--project instead.
    if ctx.invoked_subcommand is not None:
        return
    slug = resolve_slug(project)
    client = api.client()
    proposals: list[dict[str, Any]] = [
        p for p in client.get(f"/projects/{slug}/proposals") if p["status"] == "pending"
    ]
    if not proposals:
        console.print("No pending proposals. Nothing to decide.")
        return
    old = ""
    if any(p["kind"] == "rewrite_goal" for p in proposals):
        old = client.get(f"/projects/{slug}").get("top_goal_md", "")
    for p in checkin_view.sort_proposals(proposals):
        console.print(Text(f"#{p['id']}  {p['kind']}", style="bold"))
        console.print(checkin_view.proposal_block(p, old))
    console.print()
    console.print("[dim]sqr --as-me review accept <id> | reject <id>[/dim]")


@review_app.command("accept")
def review_accept(
    proposal_id: Annotated[int, typer.Argument(metavar="ID", help="Proposal id.")],
) -> None:
    """Accept a proposal (owner only: use `sqr --as-me review accept`)."""
    api.client().post(f"/proposals/{proposal_id}/accept")
    ok(f"Proposal #{proposal_id} accepted.")


@review_app.command("reject")
def review_reject(
    proposal_id: Annotated[int, typer.Argument(metavar="ID", help="Proposal id.")],
) -> None:
    """Reject a proposal (owner only: use `sqr --as-me review reject`)."""
    api.client().post(f"/proposals/{proposal_id}/reject")
    ok(f"Proposal #{proposal_id} rejected.")


def web(
    slug: Annotated[str | None, typer.Argument(help="Project slug (default: from .sqr).")] = None,
    project: ProjectOpt = None,
) -> None:
    """Open the web console on this project's board."""
    chosen = project or slug
    if chosen is None:
        try:
            chosen = linked_slug()
        except InvalidLink:
            resolve_slug(None)  # exits with the "Invalid .sqr" message
    base = (os.environ.get(CONSOLE_URL_ENV) or DEFAULT_CONSOLE_URL).rstrip("/")
    url = f"{base}/p/{chosen}/board" if chosen else base
    console.print(url, markup=False)
    webbrowser.open(url)


def register(app: typer.Typer) -> None:
    app.add_typer(propose_app, name="propose")
    app.add_typer(review_app, name="review")
    app.command("web")(web)
