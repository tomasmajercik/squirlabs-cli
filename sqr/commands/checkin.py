"""`sqr checkin [slug] [--md]` (SPEC 6.2)."""

import os
import sys
from pathlib import Path
from typing import Annotated, Any

import typer
from rich.text import Text

from sqr import api, checkin_view, config
from sqr.project import project_root, resolve_slug
from sqr.state import state
from sqr.ui import console, err_console, header, ok

ProjectOpt = Annotated[
    str | None, typer.Option("--project", "-p", help="Project slug (default: from .sqr).")
]


def launch_claude(folder: Path) -> None:
    """Replace this process with `claude` running in `folder`. Tests replace this function."""
    os.chdir(folder)
    os.execvp("claude", ["claude"])


def getchar() -> str:
    """Read one key from the terminal without waiting for Enter (POSIX; falls back to a line)."""
    try:
        import termios
        import tty
    except ImportError:  # Windows
        return sys.stdin.readline()[:1]
    fd = sys.stdin.fileno()
    old = termios.tcgetattr(fd)
    try:
        tty.setraw(fd)
        return sys.stdin.read(1)
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, old)


def has_terminal() -> bool:
    """True when stdin is a terminal (tests replace this to drive the prompts from a pipe)."""
    return sys.stdin.isatty()


def read_key(prompt: str) -> str:
    """One key on a terminal, one line otherwise. Returns lower-case; Enter gives "enter"."""
    console.print(prompt, end=" ", markup=False)
    if sys.stdin.isatty():
        key = getchar()
        console.print()
    else:
        line = sys.stdin.readline()
        if line == "":
            return "q"  # EOF: stop asking
        key = line.strip()[:1] or "\r"
    if key in ("\r", "\n"):
        return "enter"
    if key == "\x03":
        raise typer.Abort()
    return key.lower()


def _owner_client() -> api.Api | None:
    """The as-me client, or None when no user/owner token is stored for this env."""
    try:
        prof = config.get_profile(state.env)
    except KeyError:
        return None
    return api.client(as_me_override=True) if prof.me_token else None


def _read_client() -> api.Api:
    owner = _owner_client()
    return owner if owner is not None else api.client(as_me_override=False)


def _finish(owner: api.Api | None, slug: str, *, quiet: bool = False) -> None:
    """Mark the check-in as done (decision 12). Needs your user token."""
    if owner is None:
        err_console.print(
            "[dim]Check-in not marked as done: no user token (run `sqr login`).[/dim]"
        )
        return
    owner.post(f"/projects/{slug}/checkin/complete")


def _ask_questions(owner: api.Api, data: dict[str, Any]) -> None:
    for q in list(data.get("questions", [])):
        console.print()
        console.print(Text(f"#{q['id']}  {q['title']}", style="bold"))
        console.print(Text(f"  {(q.get('question_md') or '').strip()}"))
        answer = str(typer.prompt("  Your answer (Enter to skip)", default="", show_default=False))
        if not answer.strip():
            console.print("[dim]  Skipped.[/dim]")
            continue
        owner.post(f"/tasks/{q['id']}/answer", {"answer": answer.strip()})
        ok(f"Answer tucked into #{q['id']}.")
        data["questions"].remove(q)  # answered: no longer blocks the next step


def _review_proposals(owner: api.Api, data: dict[str, Any]) -> None:
    old = data["heading"].get("top_goal_md", "")
    for p in checkin_view.sort_proposals(data.get("proposals", [])):
        console.print()
        console.print(checkin_view.proposal_block(p, old))
        while True:
            key = read_key("  [a] accept  [r] reject  [s] skip (default)")
            if key in ("a", "r"):
                verb = "accept" if key == "a" else "reject"
                owner.post(f"/proposals/{p['id']}/{verb}")
                ok(f"Proposal #{p['id']} {'accepted' if key == 'a' else 'rejected'}.")
                break
            if key in ("s", "enter", "q"):
                break


def _undo(owner: api.Api, data: dict[str, Any]) -> None:
    events = checkin_view.visible_events(data)[-checkin_view.MAX_EVENTS :]
    if not events:
        console.print("[dim]Nothing to undo.[/dim]")
        return
    raw = str(typer.prompt("  Undo which number", default="", show_default=False)).strip()
    if not raw.isdigit() or not 1 <= int(raw) <= len(events):
        console.print("[dim]  No such number. Nothing undone.[/dim]")
        return
    event = events[int(raw) - 1]
    owner.post(f"/events/{event['id']}/undo")
    event["undone_at"] = "now"  # a second `u` skips it
    ok(f"Undone: {checkin_view.event_line(event)}")


def _start_task(owner: api.Api, task_id: int) -> None:
    owner.patch(f"/tasks/{task_id}", {"column": "in_progress"})
    ok(f"#{task_id} is in progress.")


def _pick_alternative(owner: api.Api, data: dict[str, Any]) -> bool:
    alts = data.get("alternatives", [])[:2]
    if not alts:
        console.print("[dim]No other todo tasks.[/dim]")
        return False
    for i, alt in enumerate(alts, 1):
        console.print(f"  [{i}] #{alt['id']} {alt['title']}", markup=False)
    raw = str(typer.prompt("  Pick one (Enter to go back)", default="", show_default=False))
    if not raw.strip().isdigit() or not 1 <= int(raw.strip()) <= len(alts):
        return False
    _start_task(owner, alts[int(raw.strip()) - 1]["id"])
    return True


def _type_own(owner: api.Api, slug: str, data: dict[str, Any]) -> bool:
    title = str(typer.prompt("  Your next step (Enter to go back)", default="", show_default=False))
    if not title.strip():
        return False
    # DECISION: "type my own" creates a task in in_progress under the active sub-goal, so the
    # step is tracked on the board like any other.
    body: dict[str, Any] = {"title": title.strip(), "column": "in_progress"}
    sub = data["heading"].get("active_subgoal")
    if sub:
        body["subgoal_id"] = sub["id"]
    task = owner.post(f"/projects/{slug}/tasks", body)
    ok(f"#{task['id']} added and in progress.")
    return True


def _actions(owner: api.Api, slug: str, data: dict[str, Any]) -> bool:
    """The action prompt. Returns True when `claude` should be opened."""
    nxt = data.get("next_step")
    blocked = checkin_view.blocked_by_question(data)
    while True:
        console.print()
        if blocked is not None:
            console.print(
                f"[dim]Answer the question on #{blocked} first; it is in Questions above.[/dim]"
            )
            key = read_key("[o] other options  [t] type my own  [u] undo  [q] quit")
            if key in ("enter", "c"):
                continue
        else:
            key = read_key(
                "[Enter] go  [o] other options  [t] type my own  [u] undo  [c] go + claude"
                "  [q] quit"
            )
        if key in ("enter", "c"):
            if nxt and nxt.get("task_id"):
                _start_task(owner, nxt["task_id"])
            elif nxt:
                console.print("[dim]That step has no task on the board; nothing to move.[/dim]")
            return key == "c"
        if key == "o" and _pick_alternative(owner, data):
            return False
        if key == "t" and _type_own(owner, slug, data):
            return False
        if key == "u":
            _undo(owner, data)
        if key == "q":
            return False


def checkin(
    slug: Annotated[str | None, typer.Argument(help="Project slug (default: from .sqr).")] = None,
    project: ProjectOpt = None,
    md: Annotated[
        bool, typer.Option("--md", help="Print Markdown, no interaction (used by /checkin).")
    ] = False,
) -> None:
    """Re-enter a project: last time, goal, what the agent did, questions, next step."""
    slug = resolve_slug(project or slug)
    # DECISION: the check-in is the user's own screen, so every write here (answers, proposals,
    # undo, moving the next task, checkin/complete) uses your user token, not the agent's.
    owner = _owner_client()
    data = _read_client().get(f"/projects/{slug}/checkin")
    if md:
        sys.stdout.write(checkin_view.render_md(data, slug))
        sys.stdout.flush()
        _finish(owner, slug)
        return
    header(f"{data['project']['name']} · {data['space']['name']}")
    for item in checkin_view.render_screen(data):
        console.print(item)
    if not has_terminal():
        # DECISION: no terminal means no one to answer. Print the view, exit 0, and do NOT mark
        # the check-in done (decision 12: only --md and a finished interactive check-in do).
        console.print("[dim]Not a terminal: use `sqr checkin --md` for non-interactive use.[/dim]")
        return
    if owner is None:
        console.print(
            "[dim]Read-only: no user token stored. Run `sqr login` to answer and act.[/dim]"
        )
        return
    _ask_questions(owner, data)
    _review_proposals(owner, data)
    open_claude = _actions(owner, slug, data)
    _finish(owner, slug)
    if open_claude:
        launch_claude(project_root() or Path.cwd())


def register(app: typer.Typer) -> None:
    app.command("checkin")(checkin)
