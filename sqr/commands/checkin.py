"""`sqr checkin [hash | slug] [--md] [--open]` (SPEC 6.2)."""

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Annotated, Any

import typer
from rich.text import Text

from sqr import agent_id, api, checkin_view, claude_session, config, paths, tips
from sqr.commands import _fmt
from sqr.project import project_root, safe_linked_slug
from sqr.state import state
from sqr.ui import console, err_console, fail, header, ok

ProjectOpt = Annotated[
    str | None, typer.Option("--project", "-p", help="Project slug (default: from .sqr).")
]


def launch_claude(folder: Path, prompt: str | None = None) -> None:
    """Replace this process with `claude` running in `folder`, with `prompt` as its first
    message. Tests replace this function."""
    os.chdir(folder)
    exe = shutil.which("claude") or "claude"  # Windows: finds claude.exe / claude.cmd
    cmd = [exe, prompt] if prompt else [exe]
    if os.name == "nt":  # no exec() on Windows: run it and pass its exit code on
        try:
            code = subprocess.run(cmd, check=False).returncode
        except OSError as e:
            fail(f"Can't start claude: {e.strerror or e}.", "Is Claude Code installed?")
        raise typer.Exit(code)
    os.execvp("claude", cmd)


def getchar() -> str:
    """Read one key from the terminal without waiting for Enter (POSIX; falls back to a line)."""
    if sys.platform == "win32":
        return sys.stdin.readline()[:1]
    import termios
    import tty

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


def _mark_seen(owner: api.Api | None, slug: str, data: dict[str, Any], printed_all: bool) -> None:
    """Tell the server the "Agent did" list was shown (#83). Needs your user token; skipped
    without one, when not every event was printed, and on any failure."""
    if owner is None or not printed_all or not data.get("generated_at"):
        return
    try:
        with err_console.capture():
            owner.post(f"/projects/{slug}/checkin/seen", {"until": data["generated_at"]})
    except (typer.Exit, Exception):
        pass


def _add_due_reminders(client: api.Api, slug: str, data: dict[str, Any]) -> None:
    """Put the due and overdue open reminders into `data` for the view. Never fails the check-in."""
    try:
        with err_console.capture():
            items = client.get(f"/projects/{slug}/reminders", include_done="false")
        data["reminders_due"] = [r for r in items if r.get("due") and not r.get("done_at")]
    except (typer.Exit, Exception):
        pass


def _events_complete(data: dict[str, Any]) -> bool:
    return len(data.get("agent_events") or []) >= int(data.get("agent_events_total") or 0)


class _Message(Exception):
    """A readable problem. In --md mode it is printed to stdout (exit 0), else it is an error."""

    def __init__(self, text: str, hint: str | None = None) -> None:
        super().__init__(text)
        self.hint = hint


HEX_REF = re.compile(r"[0-9a-fA-F]{4,7}")


def _resolve(arg: str | None, project_opt: str | None) -> tuple[str, str | None, str | None]:
    """(slug, context ref, slug to try when the ref is no context).

    In a linked folder or with -p, a hex-looking argument is a hash first and a slug second."""
    linked = safe_linked_slug()
    if project_opt:
        return project_opt, arg, None
    if arg:
        if linked and (HEX_REF.fullmatch(arg) or arg.lower() == "latest"):
            return linked, arg, arg
        return arg, None, None
    if linked:
        return linked, None, None
    raise _Message(
        "No project linked to this folder.", "Run `sqr init` here, or pass a project slug."
    )


def _context_error(resp: Any, slug: str, ref: str) -> _Message:
    if resp.status_code == 404:
        if ref == "latest":
            return _Message(
                f"No saved context in {slug} yet.", f"Save one with {agent_id.command('checkout')}."
            )
        return _Message(
            f"No saved context {ref} in {slug}.", "See the ids with `sqr checkin --list`."
        )
    return _Message(api._detail(resp))


def _fetch_context(
    client: api.Api, slug: str, ref: str, fallback: str | None
) -> tuple[str, dict[str, Any] | None]:
    """(slug, context). The context is None when `ref` was no hash and was taken as a slug."""
    resp = client.request("GET", f"/projects/{slug}/contexts/{ref}", allow=(404, 409, 422))
    if resp.status_code == 200:
        return slug, resp.json()
    if resp.status_code == 404 and fallback:
        # Not a hash: is it a project? (the check-in itself is read-only, so asking twice is fine)
        probe = client.request("GET", f"/projects/{fallback}/checkin", allow=(404,))
        if probe.status_code == 404:
            raise _Message(f"No saved context {ref} in {slug}, and no project named {fallback}.")
        return fallback, None
    raise _context_error(resp, slug, ref)


def show_context(slug: str, ref: str | None) -> None:
    """Print one saved context for a human (no interaction). `ref` None = the newest."""
    client = _read_client()
    try:
        _, ctx = _fetch_context(client, slug, ref or "latest", None)
    except _Message as e:
        fail(str(e), e.hint)
    assert ctx is not None
    sys.stdout.write(checkin_view.render_context(ctx))
    if ctx.get("newer"):
        n = ctx["newer"]
        console.print(f"Note: {n} newer saved context{'s' if n != 1 else ''} exist.")
    sys.stdout.flush()


LIST_LIMIT = 20


def list_contexts(slug: str, limit: int = LIST_LIMIT) -> None:
    """Hash, date, device, status (if not ready) and the first sentence; newest first."""
    found = _read_client().get(f"/projects/{slug}/sessions", limit=200)
    items = [s for s in found if s.get("short_id")]
    if not items:
        console.print(
            f"No saved contexts for this project yet. Save one with {agent_id.command('checkout')}."
        )
        return
    for s in items[:limit]:
        text = str(s.get("summary_md") or s.get("note") or "")
        if not text.strip():
            text = checkout_sections(s)
        first = checkin_view.clip_sentences(text, 1)
        if len(first) > 80:
            first = first[:79].rstrip() + "…"
        status = "" if s.get("status", "ready") == "ready" else f"  [{s['status']}]"
        line = f"{s['short_id']}  {_fmt.when(s.get('created_at'))}  {s.get('agent_name') or 'you'}"
        console.print(f"{line}{status}  {first}".rstrip(), markup=False, soft_wrap=True)
    if len(items) > limit:
        console.print(
            f"... {len(items) - limit} older not shown: see Sessions in the Console.", markup=False
        )


def checkout_sections(s: dict[str, Any]) -> str:
    from sqr import checkout

    return checkout.section_bodies(str(s.get("context_md") or "")).get("context", "")


def _load_new_contexts(
    client: api.Api, slug: str, sid: str | None
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], int, str | None, list[dict[str, Any]]]:
    """(contexts, more, processing, newest, team) for a plain /checkin (#130).

    - Not pulled yet (a fresh session, or a record that has `pulled` = false): ask for the newest
      context without `have` and `base`. A session that has it already stays quiet.
    - Pulled, with a base: `have` + `base`, every ready context newer than base not in have.
    - A record from before 0.2.0 (has contexts, no `base`/`pulled`): `have` only, as before.

    `newest` is set only on that first load: the hash to remember as base (even when quiet),
    or "none" when the project has no saved context yet."""
    rec = claude_session.read(sid)
    have = claude_session.have(sid)
    base = rec.get("base") if isinstance(rec.get("base"), str) else None
    first = False
    if rec.get("pulled") is True and base:
        found = client.get(f"/projects/{slug}/contexts", have=",".join(have) or None, base=base)
    elif "pulled" in rec or not have:
        found = client.get(f"/projects/{slug}/contexts")
        first = True
    else:
        found = client.get(f"/projects/{slug}/contexts", have=",".join(have))
    items = list(found.get("items") or [])
    more = list(found.get("more") or [])
    processing = int(found.get("processing") or 0)
    # Colleagues' contexts are summaries: never put into `have` (only a full load is).
    team = list(found.get("team") or [])
    newest: str | None = None
    if first:
        raw = [c.get("short_id") for c in [*more, *items] if c.get("short_id")]
        # "none": nothing was saved yet, so every context saved from now on is new to it.
        newest = str(raw[-1]) if raw else "none"
        items = [c for c in items if str(c.get("short_id")) not in have]
        more = [c for c in more if str(c.get("short_id")) not in have]
    return items, more, processing, newest, team


def _run_md(arg: str | None, project_opt: str | None, session: str | None) -> None:
    slug, ref, fallback = _resolve(arg, project_opt)
    owner = _owner_client()
    client = _read_client()
    sid = claude_session.current_id(session)
    contexts: list[dict[str, Any]] = []
    more: list[dict[str, Any]] = []
    processing = 0
    team_ctx: list[dict[str, Any]] = []
    if ref:
        slug, ctx = _fetch_context(client, slug, ref, fallback)
        if ctx is not None:
            contexts = [ctx]  # exactly this one, even if the session has it already
    newest: str | None = None
    if not contexts:
        contexts, more, processing, newest, team_ctx = _load_new_contexts(client, slug, sid)
    # Colleagues' summaries are listed once per session (a summary is not a full load).
    seen_team = claude_session.team_seen(sid)
    team_ctx = [c for c in team_ctx if str(c.get("short_id")) not in seen_team]
    data = client.get(f"/projects/{slug}/checkin")
    _add_due_reminders(client, slug, data)
    sys.stdout.write(checkin_view.render_md(data, slug, contexts, more, processing, team_ctx))
    sys.stdout.flush()
    # Items AND `more` go into `have`, so nothing is listed twice.
    claude_session.add_have(
        sid, [str(c["short_id"]) for c in [*contexts, *more] if c.get("short_id")]
    )
    claude_session.add_team_seen(sid, [str(c["short_id"]) for c in team_ctx if c.get("short_id")])
    if newest:
        claude_session.mark_pulled(sid, newest)
    _mark_seen(owner, slug, data, _events_complete(data))


def _open(arg: str | None, project_opt: str | None) -> None:
    slug, ref, fallback = _resolve(arg, project_opt)
    client = _read_client()
    slug, ctx = _fetch_context(client, slug, ref or "latest", fallback)
    if ctx is None:
        slug, ctx = _fetch_context(client, slug, "latest", None)
    assert ctx is not None
    folder: Path | None = None
    if safe_linked_slug() == slug:
        folder = project_root()
    elif isinstance(ctx.get("start_cwd"), str):
        start = Path(ctx["start_cwd"])
        if start.is_dir() and safe_linked_slug(start) == slug:
            folder = start
    if folder is None:
        raise _Message(
            f"Can't tell which folder on this machine holds {slug}.",
            "cd into the project folder and run the command again.",
        )
    if not (paths.claude_dir() / "commands" / "checkin.md").exists():
        raise _Message("The /checkin command is not installed.", "Run `sqr install` first.")
    short_id = str(ctx["short_id"])
    console.print(f"Opening Claude Code in {folder} with /checkin {short_id}", markup=False)
    launch_claude(folder, f"/checkin {short_id}")


def _ask_questions(owner: api.Api, data: dict[str, Any]) -> None:
    for q in list(data.get("questions", [])):
        console.print()
        console.print(Text(f"{checkin_view.task_ref(q)}  {q['title']}", style="bold"))
        console.print(Text(f"  {(q.get('question_md') or '').strip()}"))
        opts = _fmt.option_list(q)
        for i, o in enumerate(opts, 1):
            console.print(Text(f"  {_fmt.option_label(q, i, o)}"))
        hint = f"1-{len(opts)} picks an option, or type" if opts else "type"
        answer = str(
            typer.prompt(f"  Your answer ({hint}; Enter to skip)", default="", show_default=False)
        ).strip()
        if not answer:
            console.print("[dim]  Skipped.[/dim]")
            continue
        if opts and answer.isdigit() and 1 <= int(answer) <= len(opts):
            owner.post(f"/tasks/{q['id']}/answer", {"option": int(answer)})
        else:
            owner.post(f"/tasks/{q['id']}/answer", {"answer": answer})
        ok(f"Answer tucked into {checkin_view.task_ref(q)}.")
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
                ok(f"Proposal {p['id']} {'accepted' if key == 'a' else 'rejected'}.")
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


def _start_task(owner: api.Api, task_id: int, label: str) -> None:
    owner.patch(f"/tasks/{task_id}", {"column": "in_progress"})
    ok(f"{label} is in progress.")


def _pick_alternative(owner: api.Api, data: dict[str, Any]) -> bool:
    alts = data.get("alternatives", [])[:2]
    if not alts:
        console.print("[dim]No other todo tasks.[/dim]")
        return False
    for i, alt in enumerate(alts, 1):
        console.print(f"  [{i}] {checkin_view.task_ref(alt)} {alt['title']}", markup=False)
    raw = str(typer.prompt("  Pick one (Enter to go back)", default="", show_default=False))
    if not raw.strip().isdigit() or not 1 <= int(raw.strip()) <= len(alts):
        return False
    alt = alts[int(raw.strip()) - 1]
    _start_task(owner, alt["id"], checkin_view.task_ref(alt))
    return True


def _type_own(owner: api.Api, slug: str, data: dict[str, Any]) -> bool:
    title = str(typer.prompt("  Your next step (Enter to go back)", default="", show_default=False))
    if not title.strip():
        return False
    # DECISION: "type my own" creates a task in in_progress under the active goal, so the
    # step is tracked on the board like any other.
    body: dict[str, Any] = {"title": title.strip(), "column": "in_progress"}
    sub = data["heading"].get("active_subgoal")
    if sub:
        body["subgoal_id"] = sub["id"]
    task = owner.post(f"/projects/{slug}/tasks", body)
    ok(f"{checkin_view.task_ref(task)} added and in progress.")
    return True


def _actions(owner: api.Api, slug: str, data: dict[str, Any]) -> bool:
    """The action prompt. Returns True when `claude` should be opened."""
    nxt = data.get("next_step")
    blocked = checkin_view.blocked_by_question(data)
    while True:
        console.print()
        if blocked is not None:
            console.print(
                f"[dim]Answer the question on {checkin_view.task_ref(blocked)} first; "
                "it is in Questions above.[/dim]"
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
                num = nxt.get("task_number") or nxt["task_id"]
                _start_task(owner, nxt["task_id"], f"#{num}")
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
    ref: Annotated[
        str | None,
        typer.Argument(help="A saved context's hash (4-7 hex characters) or a project slug."),
    ] = None,
    project: ProjectOpt = None,
    md: Annotated[
        bool, typer.Option("--md", help="Print Markdown, no interaction (used by /checkin).")
    ] = False,
    open_: Annotated[
        bool,
        typer.Option("--open", help="Open Claude Code in the project folder and load the context."),
    ] = False,
    list_: Annotated[
        bool, typer.Option("--list", help="List the saved contexts of the project, newest first.")
    ] = False,
    session: Annotated[
        str | None,
        typer.Option("--session", hidden=True, help="The Claude Code session id (from /checkin)."),
    ] = None,
) -> None:
    """Re-enter a project: last time, goal, what the agent did, questions, next step."""
    if list_:
        try:
            slug, _, _ = _resolve(ref, project)
        except _Message as e:
            fail(str(e), e.hint)
        list_contexts(slug)
        return
    if md:
        # A non-zero exit would hide everything from the user inside /checkin: problems become
        # a readable message on stdout.
        text: str | None = None
        with err_console.capture() as cap:
            try:
                _run_md(ref, project, session)
                tips.show("checkin", session, md=True)
                return
            except _Message as e:
                text = " ".join([str(e), e.hint or ""]).strip()
            except (typer.Exit, SystemExit):
                pass  # `fail` already wrote the reason to stderr; read it below
            except Exception as e:
                text = f"sqr checkin failed ({type(e).__name__})."
        if text is None:
            text = cap.get().replace("✗", "").strip() or "sqr checkin failed."
        sys.stdout.write(f"sqr check-in problem: {' '.join(text.split())}\n")
        return
    try:
        _checkin_human(ref, project, open_)
    except _Message as e:
        fail(str(e), e.hint)
    tips.show("checkin", session)


def _checkin_human(ref: str | None, project: str | None, open_: bool) -> None:
    if open_:
        _open(ref, project)
        return
    slug, hash_ref, fallback = _resolve(ref, project)
    if hash_ref:
        slug, ctx = _fetch_context(_read_client(), slug, hash_ref, fallback)
        if ctx is not None:
            sys.stdout.write(checkin_view.render_context(ctx))
            if ctx.get("newer"):
                n = ctx["newer"]
                console.print(f"Note: {n} newer saved context{'s' if n != 1 else ''} exist.")
            return
    # DECISION: the check-in is the user's own screen, so every write here (answers, proposals,
    # undo, moving the next task, checkin/seen) uses your user token, not the agent's.
    owner = _owner_client()
    reader = _read_client()
    data = reader.get(f"/projects/{slug}/checkin")
    _add_due_reminders(reader, slug, data)
    header(f"{data['project']['name']} · {data['space']['name']}")
    if checkin_view.archived_line(data):
        console.print(checkin_view.archived_line(data), markup=False, soft_wrap=True)
        console.print()
    for item in checkin_view.render_screen(data):
        console.print(item)
    shown_all = _events_complete(data) and (
        len(checkin_view.visible_events(data)) <= checkin_view.MAX_EVENTS
    )
    _mark_seen(owner, slug, data, shown_all)
    if not has_terminal():
        console.print("[dim]Not a terminal: use `sqr checkin --md` for non-interactive use.[/dim]")
        return
    if owner is None:
        console.print(
            "[dim]Read-only: no user token stored. Run `sqr login` to answer and act.[/dim]"
        )
        return
    _ask_questions(owner, data)
    _review_proposals(owner, data)
    if _actions(owner, slug, data):
        launch_claude(project_root() or Path.cwd())


def register(app: typer.Typer) -> None:
    app.command("checkin")(checkin)
