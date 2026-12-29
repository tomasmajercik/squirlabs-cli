"""`sqr propose`, `sqr review`, `sqr web`."""

import sys
import webbrowser
from pathlib import Path
from typing import Annotated, Any

import typer
from rich.text import Text

from sqr import api, checkin_view, config, numbers
from sqr.commands import _collab, _fmt
from sqr.project import InvalidLink, linked_slug, resolve_slug
from sqr.ui import console, fail, ok

ProjectOpt = Annotated[
    str | None, typer.Option("--project", "-p", help="Project slug (default: from .sqr).")
]
SubArg = Annotated[str, typer.Argument(metavar="SUB", help="Goal number or title.")]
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

CONSOLE_URL_ENV = config.CONSOLE_URL_ENV
DEFAULT_CONSOLE_URL = config.DEFAULT_CONSOLE_URL


def _reviewer(client: api.Api, slug: str) -> str:
    """ "the user's" or, in a shared project when you are not the owner, "<owner>'s"."""
    try:
        data = _collab.members(client, slug)
        if _collab.is_shared(data) and data.get("my_role") != "owner":
            return f"{data['owner']['name']}'s"
    except Exception:  # best effort: the wording only
        pass
    return "the user's"


def _post(
    project: str | None,
    kind: str,
    payload: dict[str, Any],
    why: str,
    session: int | None,
    sub_ref: str | None = None,
) -> dict[str, Any]:
    if not why.strip():
        fail("--why is required.", "Say in one sentence why you propose this.")
    slug = resolve_slug(project)
    client = api.client()
    if sub_ref is not None:
        payload = {"subgoal_id": numbers.subgoal(client, slug, sub_ref)["id"], **payload}
    body = {"kind": kind, "payload": payload, "why": why.strip(), "session_id": session}
    p = client.post(f"/projects/{slug}/proposals", body)
    ok(f"Proposal {p['id']} stashed for {_reviewer(client, slug)} review.")
    return p


def _post_sub(
    project: str | None,
    kind: str,
    sub_ref: str,
    payload: dict[str, Any],
    why: str,
    session: int | None,
) -> None:
    _post(project, kind, payload, why, session, sub_ref)


@propose_app.command("setup")
def setup_proposal(
    top_goal: Annotated[
        str | None, typer.Option("--top-goal", help="The top goal (one or two lines).")
    ] = None,
    first_goal: Annotated[
        str | None, typer.Option("--first-goal", help="Title of the first goal.")
    ] = None,
    goal: Annotated[str | None, typer.Option("--goal", hidden=True)] = None,  # old: top goal
    subgoal: Annotated[str | None, typer.Option("--subgoal", hidden=True)] = None,  # old
    task: Annotated[
        list[str] | None,
        typer.Option("--task", help="A task for the goal. Repeat it (max 15)."),
    ] = None,
    why: Annotated[str, typer.Option("--why", help="Why you propose this.")] = "",
    project: ProjectOpt = None,
    session: SessionOpt = None,
) -> None:
    """Propose a first setup in one go: the top goal, a first goal and its tasks."""
    goal = top_goal if top_goal is not None else goal
    subgoal = first_goal if first_goal is not None else subgoal
    payload: dict[str, Any] = {}
    if goal is not None:
        if not goal.strip():
            fail("The goal is empty.")
        payload["top_goal_md"] = goal.strip()
    if subgoal is not None:
        if not 1 <= len(subgoal.strip()) <= 200:
            fail("The goal title must be 1 to 200 characters.")
        payload["subgoal"] = {"title": subgoal.strip()}
    titles = [t.strip() for t in task or []]
    if any(not 1 <= len(t) <= 200 for t in titles):
        fail("Each task title must be 1 to 200 characters.")
    if len(titles) > 15:
        fail(f"Give at most 15 tasks, not {len(titles)}.")
    if titles:
        payload["tasks"] = [{"title": t} for t in titles]
    if not payload:
        fail(
            "Nothing to propose.",
            "Give --top-goal, --first-goal or --task (repeat --task for more).",
        )
    reason = why.strip() or "Proposed first setup for this project."
    p = _post(project, "setup", payload, reason, session)
    console.print(
        f"Accept it in the chat after the user's yes: sqr --as-me review accept {p['id']}",
        markup=False,
        soft_wrap=True,
    )
    console.print(
        f"Or the user accepts it in the Console: {config.console_url()}",
        markup=False,
        soft_wrap=True,
    )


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


@propose_app.command("add-subgoal", hidden=True)
@propose_app.command("add-goal")
def add_subgoal(
    title: Annotated[str, typer.Argument(help="Title of the goal.")],
    why: WhyOpt,
    done_when: Annotated[
        str | None, typer.Option("--done-when", help="What done looks like.")
    ] = None,
    due: Annotated[str | None, typer.Option("--due", help="Deadline, YYYY-MM-DD.")] = None,
    project: ProjectOpt = None,
    session: SessionOpt = None,
) -> None:
    """Propose a new goal."""
    payload: dict[str, Any] = {"title": title}
    if done_when:
        payload["done_when_md"] = done_when
    if due is not None:
        payload["due_on"] = _fmt.parse_date(due)
    _post(project, "add_subgoal", payload, why, session)


@propose_app.command("activate-subgoal", hidden=True)
@propose_app.command("activate-goal")
def activate_subgoal(
    sub: SubArg,
    why: WhyOpt,
    project: ProjectOpt = None,
    session: SessionOpt = None,
) -> None:
    """Propose making a goal the active one."""
    _post_sub(project, "activate_subgoal", sub, {}, why, session)


@propose_app.command("complete-subgoal", hidden=True)
@propose_app.command("complete-goal")
def complete_subgoal(
    sub: SubArg,
    why: WhyOpt,
    project: ProjectOpt = None,
    session: SessionOpt = None,
) -> None:
    """Propose marking a goal as done."""
    _post_sub(project, "complete_subgoal", sub, {}, why, session)


@propose_app.command("set-deadline")
def set_deadline(
    sub: SubArg,
    date: Annotated[str, typer.Argument(help="YYYY-MM-DD, or `none` to clear.")],
    why: WhyOpt,
    project: ProjectOpt = None,
    session: SessionOpt = None,
) -> None:
    """Propose a deadline for a goal (or removing it)."""
    due = _fmt.parse_due(date)
    _post_sub(project, "set_deadline", sub, {"due_on": due}, why, session)


@propose_app.command("edit-text")
def edit_text(
    number: Annotated[
        int, typer.Argument(metavar="N", help="Number of the rule or orchestration.")
    ],
    why: Annotated[
        str | None, typer.Option("--why", help="Ignored (kept for old prompts).")
    ] = None,
    title: Annotated[str | None, typer.Option("--title", help="A new title (optional).")] = None,
    file: Annotated[
        Path | None, typer.Option("--file", help="Read the new text from this file, not stdin.")
    ] = None,
    project: ProjectOpt = None,
    session: SessionOpt = None,
) -> None:
    """Alias of `sqr library edit`: edits a rule or orchestration directly (the text on stdin)."""
    from sqr.commands.library import read_text, update_item

    new = read_text(file)
    if not new.strip():
        fail("The new text is empty. Nothing saved.")
    console.print("`propose edit-text` now edits directly, like `sqr library edit`.", markup=False)
    update_item(number, new.rstrip("\n"), title, project=project)


def _rule_text(body: str | None, body_file: Path | None) -> str:
    """The rule text from --body, --body-file or stdin (never waits on a terminal)."""
    from sqr.clean import clean
    from sqr.commands.library import read_text

    if body is not None and body_file is not None:
        fail("Give the text with --body or --body-file, not both.")
    text = clean(body) if body is not None else read_text(body_file)
    if not text.strip():
        fail("The text is empty. Nothing proposed.")
    return text.rstrip("\n")


BodyOpt = Annotated[str | None, typer.Option("--body", help="The rule text.")]
BodyFileOpt = Annotated[
    Path | None, typer.Option("--body-file", help="Read the rule text from this file (or stdin).")
]


@propose_app.command("rule")
def propose_rule(
    title: Annotated[str, typer.Argument(help="A one-line title for the new rule.")],
    why: WhyOpt,
    body: BodyOpt = None,
    body_file: BodyFileOpt = None,
    project: ProjectOpt = None,
    session: SessionOpt = None,
) -> None:
    """Propose a new rule for a shared project. The owner accepts it; then it applies to all."""
    if not title.strip() or "\n" in title.strip():
        fail("The title must be one line.")
    text = _rule_text(body, body_file)
    _post(project, "add_rule", {"title": title.strip(), "body_md": text}, why, session)


@propose_app.command("rule-change")
def propose_rule_change(
    number: Annotated[
        int, typer.Argument(metavar="N", help="Number of the rule (see `sqr library list`).")
    ],
    why: WhyOpt,
    body: BodyOpt = None,
    body_file: BodyFileOpt = None,
    title: Annotated[str | None, typer.Option("--title", help="A new title (optional).")] = None,
    project: ProjectOpt = None,
    session: SessionOpt = None,
) -> None:
    """Propose a change to a rule that applies to the project. The owner accepts it."""
    text = _rule_text(body, body_file)
    slug = resolve_slug(project)
    data = api.client().get(f"/projects/{slug}/library")
    found = next(
        (
            r.get("item", r)
            for r in data.get("rules") or []
            if r.get("item", r).get("number") == number
        ),
        None,
    )
    if found is None:
        fail(f"No rule number {number} applies to {slug}.", "See `sqr library list`.")
    payload: dict[str, Any] = {"item_id": found["id"], "body_md": text}
    if title is not None:
        payload["title"] = title.strip()
    _post(slug, "edit_library_item", payload, why, session)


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
        console.print(Text(f"proposal {p['id']}  {p['kind']}", style="bold"))
        console.print(checkin_view.proposal_block(p, old))
    console.print()
    console.print("[dim]sqr --as-me review accept <id> | reject <id>[/dim]")


@review_app.command("accept")
def review_accept(
    proposal_id: Annotated[int, typer.Argument(metavar="ID", help="Proposal id.")],
) -> None:
    """Accept a proposal (owner only: use `sqr --as-me review accept`)."""
    api.client().post(f"/proposals/{proposal_id}/accept")
    ok(f"Proposal {proposal_id} accepted.")


@review_app.command("reject")
def review_reject(
    proposal_id: Annotated[int, typer.Argument(metavar="ID", help="Proposal id.")],
) -> None:
    """Reject a proposal (owner only: use `sqr --as-me review reject`)."""
    api.client().post(f"/proposals/{proposal_id}/reject")
    ok(f"Proposal {proposal_id} rejected.")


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
    base = config.console_url()
    url = f"{base}/p/{chosen}/board" if chosen else base
    console.print(url, markup=False, soft_wrap=True)
    webbrowser.open(url)


def register(app: typer.Typer) -> None:
    app.add_typer(propose_app, name="propose")
    app.add_typer(review_app, name="review")
    app.command("web")(web)
