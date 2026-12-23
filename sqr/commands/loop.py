"""`sqr checkout`, `sqr _checkout-worker` and the hidden `sqr handoff` alias."""

import os
import shlex
import sys
from datetime import datetime
from pathlib import Path
from typing import Annotated, Any

import typer
from rich.markup import escape

from sqr import agent_id, api, claude_session, paths, project, tips
from sqr.agents.base import LABELS
from sqr.clean import clean
from sqr.ui import console, err_console, fail, ok

PICK_UP = "Pick it up in a new session with {cmd}, or run `sqr checkin {h} --open`."


def _root_and_cwd() -> tuple[Path, Path]:
    cwd = Path.cwd().resolve()
    return (project.project_root(cwd) or cwd).resolve(), cwd


def _job(
    slug: str, note: str, sid: str | None, cwd: Path, root: Path, tp: Any, short_id: str | None
) -> dict[str, Any]:
    from sqr import checkout

    return {
        "slug": slug,
        "env": checkout.active_env(),
        "cwd": str(cwd),
        "project_root": str(root),
        "transcript_path": str(tp) if tp else None,
        "claude_session_id": sid,
        "short_id": short_id,
        "note": note,
    }


def _start(session_id: int, root: Path, short_id: str | None) -> None:
    from sqr import checkout

    log = checkout.spawn_worker(session_id, checkout.active_env(), root)
    ok("Stashed. Squirreling it away in the background.")
    if short_id:
        console.print(
            f"  Saved as {short_id}. "
            + escape(PICK_UP.format(cmd=agent_id.command("checkin"), h=short_id))
        )
    console.print(f"  [dim]session #{session_id} · log: {escape(str(log))}[/dim]", soft_wrap=True)


def _keep_unsaved(slug: str, note: str, text: str) -> None:
    """The context could not be saved: keep the text in a file (mode 600) so nothing is lost,
    and say how to save it later."""
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    folder = paths.unsaved_dir()
    try:
        folder.mkdir(parents=True, exist_ok=True)
        target = folder / f"{slug}-{stamp}.md"
        n = 1
        while target.exists():
            n += 1
            target = folder / f"{slug}-{stamp}-{n}.md"
        fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | paths.O_BINARY, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
    except OSError as e:
        err_console.print(
            f"[red]✗[/red] The text could not be kept either ({e.strerror}). "
            "Copy it from this conversation before you close it."
        )
        return
    if api.gone_seen:
        err_console.print("[red]✗[/red] Nothing was saved: the project was deleted.")
        err_console.print(f"  Your text is kept in {escape(str(target))}", soft_wrap=True)
        err_console.print(
            "  Run `sqr init` to link this folder to a project, then save it with "
            "`sqr checkout --stdin < <that file>`.",
            soft_wrap=True,
        )
        return
    cmd = "sqr checkout "
    if note.strip():
        cmd += shlex.quote(note.strip()) + " "
    cmd += f"--stdin -p {shlex.quote(slug)} < {shlex.quote(str(target))}"
    err_console.print("[red]✗[/red] Nothing was saved to the server.")
    err_console.print(f"  Your text is kept in {escape(str(target))}", soft_wrap=True)
    err_console.print(f"  Save it later with: {escape(cmd)}", soft_wrap=True)


def save_context(slug: str, note: str, text: str, *, strict: bool) -> None:
    """Save a full context from stdin, byte for byte. `strict` requires Context and Next."""
    from sqr import checkout

    text = clean(text)
    note = clean(note)
    if not text.strip():
        fail("The context is empty. Nothing saved.")
    missing, other = checkout.check_context(text)
    if strict and missing:
        names = " and ".join(f"`## {h}`" for h in missing)
        fail(
            f"Nothing saved: the context has no text under {names}.",
            "Add it and run the command again. `## Context` = what we work on and what happened; "
            "`## Next` = one first action that starts with a task number, like `#12: ...`.",
        )
    root, cwd = _root_and_cwd()
    sid = claude_session.current_id()
    rec = claude_session.ensure(sid, cwd, slug)
    start_cwd = rec.get("start_cwd")
    try:
        # fresh: an older server (after a rollback) would drop fields it does not know.
        created = api.client().post(
            f"/projects/{slug}/sessions",
            {
                "kind": "checkout",
                "note": note.strip(),
                "claude_session_id": sid,
                "cwd": str(cwd),
                "start_cwd": start_cwd if isinstance(start_cwd, str) else None,
                "context_md": text,
            },
            fresh=True,
        )
    except (typer.Exit, SystemExit):
        _keep_unsaved(slug, note, text)  # the reason is already on stderr
        raise
    short_id = str(created.get("short_id") or "") if isinstance(created, dict) else ""
    claude_session.note_saved(sid, short_id)
    claude_session.prune()
    if short_id:
        ok(
            f"Saved {short_id}. "
            + escape(PICK_UP.format(cmd=agent_id.command("checkin"), h=short_id)),
            soft_wrap=True,
        )
    else:
        ok("Saved.")
    if strict and other:
        names = ", ".join(f"## {h}" for h in other)
        console.print(f"  Note: no {escape(names)} in it.", soft_wrap=True)
    tips.show("checkout")


def checkout_cmd(
    note: Annotated[str, typer.Argument(help="One line about where you left off.")] = "",
    stdin: Annotated[
        bool,
        typer.Option("--stdin", help="Save the full context from stdin (the /checkout command)."),
    ] = False,
    retry: Annotated[
        bool, typer.Option("--retry", help="Re-run the latest failed check-out.")
    ] = False,
    p: Annotated[str | None, typer.Option("-p", "--project", help="Project slug.")] = None,
) -> None:
    """Save where you stopped. With --stdin the full context; without, a background summary."""
    from sqr import checkout

    slug = project.resolve_slug(p)
    if stdin:
        save_context(slug, note, sys.stdin.read(), strict=True)
        return
    caller = agent_id.detect()
    if caller in ("codex", "gemini", "copilot"):
        # The background check-out runs `claude -p`: it is for Claude Code only.
        spell = agent_id.command("checkout")
        fail(
            f"The background check-out works only with Claude Code (you are in {LABELS[caller]}).",
            f"Type {spell}: the agent writes the context and saves it with `sqr checkout --stdin`.",
        )
    root, cwd = _root_and_cwd()
    client = api.client()
    claude_session.prune()
    if retry:
        sessions = client.get(f"/projects/{slug}/sessions")
        failed = next(
            (s for s in sessions if s.get("kind") == "checkout" and s.get("status") == "failed"),
            None,
        )
        if failed is None:
            fail("No failed check-out to retry.")
        sid = int(failed["id"])
        client.patch(f"/sessions/{sid}", {"status": "processing", "error": None})
        job = paths.read_json(checkout.job_path(sid))
        tp = job.get("transcript_path")
        if not job or not tp or not Path(tp).is_file():
            found, csid = checkout.resolve_session(cwd, root, slug)
            job = _job(slug, str(failed.get("note") or ""), csid, cwd, root, found, None)
        job["env"] = checkout.active_env()
        job["slug"] = slug
        job["short_id"] = failed.get("short_id") or job.get("short_id")
        checkout.write_job(sid, job)
        _start(sid, Path(job.get("project_root") or root), job.get("short_id"))
        return

    tp, claude_sid = checkout.resolve_session(cwd, root, slug)
    start_cwd = claude_session.read(claude_sid).get("start_cwd")
    created = client.post(
        f"/projects/{slug}/sessions",
        fresh=True,
        json={
            "kind": "checkout",
            "status": "processing",
            "note": clean(note).strip(),
            "claude_session_id": claude_sid,
            "cwd": str(cwd),
            "start_cwd": start_cwd if isinstance(start_cwd, str) else None,
        },
    )
    sid = int(created["id"])
    short_id = created.get("short_id")
    checkout.write_job(sid, _job(slug, note.strip(), claude_sid, cwd, root, tp, short_id))
    claude_session.note_saved(claude_sid, short_id)
    _start(sid, root, short_id)
    tips.show("checkout")


def worker_cmd(session_id: Annotated[int, typer.Argument()]) -> None:
    """Internal: process one check-out (run detached by `sqr checkout`)."""
    from sqr import checkout

    if not checkout.run_worker(session_id):
        raise typer.Exit(1)


# --- `sqr handoff`: the old command, now an alias ------------------------------------------------


def handoff(
    action: Annotated[
        str | None, typer.Argument(help="`push --stdin`, `pull [id]`, `show [id]` or `log`.")
    ] = None,
    ref: Annotated[str | None, typer.Argument(help="With pull/show: a hash.")] = None,
    stdin: Annotated[bool, typer.Option("--stdin", help="Read the context from stdin.")] = False,
    latest: Annotated[bool, typer.Option("--latest", help="With show: the newest.")] = False,
    n: Annotated[int, typer.Option("-n", help="With log: how many to list.")] = 20,
    p: Annotated[str | None, typer.Option("-p", "--project", help="Project slug.")] = None,
) -> None:
    """Old name of check-out and check-in; kept so old habits keep working."""
    err_console.print(
        "[dim]sqr handoff is now `sqr checkout --stdin`, `sqr checkin <hash>` and "
        "`sqr checkout` + `" + agent_id.command("checkin") + "`.[/dim]"
    )
    if action in ("pull", "show"):
        from sqr.commands import checkin

        checkin.show_context(project.resolve_slug(p), None if latest else ref)
        return
    if action == "log":
        from sqr.commands import checkin

        checkin.list_contexts(project.resolve_slug(p), n)
        return
    if action not in (None, "push"):
        fail(
            f"Unknown action '{action}'.",
            "Use `sqr checkout --stdin`, `sqr checkin <hash>` or `sqr checkin --list`.",
        )
    if not stdin:
        fail("Pipe the text in.", 'Use: echo "..." | sqr checkout --stdin')
    save_context(project.resolve_slug(p), "", sys.stdin.read(), strict=False)


def register(app: typer.Typer) -> None:
    """Add this module's commands to the top-level app."""
    app.command("checkout")(checkout_cmd)
    app.command("_checkout-worker", hidden=True)(worker_cmd)
    app.command("handoff", hidden=True)(handoff)
