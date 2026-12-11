"""`sqr checkout`, `sqr _checkout-worker`, `sqr handoff`. Owned by worker C."""

import sys
from pathlib import Path
from typing import Annotated, Any

import typer
from rich.markup import escape

from sqr import api, paths, project
from sqr.ui import console, fail, ok


def _root_and_cwd() -> tuple[Path, Path]:
    cwd = Path.cwd().resolve()
    return (project.project_root(cwd) or cwd).resolve(), cwd


def _job(slug: str, session_id: int, note: str, sid: str | None, cwd: Path, root: Path, tp: Any):
    from sqr import checkout

    return {
        "slug": slug,
        "env": checkout.active_env(),
        "cwd": str(cwd),
        "project_root": str(root),
        "transcript_path": str(tp) if tp else None,
        "claude_session_id": sid,
        "note": note,
    }


def _start(session_id: int, root: Path) -> None:
    from sqr import checkout

    log = checkout.spawn_worker(session_id, checkout.active_env(), root)
    ok("Stashed. Squirreling it away in the background.")
    console.print(f"  [dim]session #{session_id} · log: {escape(str(log))}[/dim]", soft_wrap=True)


def checkout_cmd(
    note: Annotated[str, typer.Argument(help="One line about where you left off.")] = "",
    retry: Annotated[
        bool, typer.Option("--retry", help="Re-run the latest failed check-out.")
    ] = False,
    p: Annotated[str | None, typer.Option("-p", "--project", help="Project slug.")] = None,
) -> None:
    """Wrap up this session in the background: summary, board changes and a next step."""
    from sqr import checkout

    slug = project.resolve_slug(p)
    root, cwd = _root_and_cwd()
    client = api.client()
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
            found, csid = checkout.find_transcript(cwd, root)
            job = _job(slug, sid, str(failed.get("note") or ""), csid, cwd, root, found)
        job["env"] = checkout.active_env()
        job["slug"] = slug
        checkout.write_job(sid, job)
        _start(sid, Path(job.get("project_root") or root))
        return

    tp, claude_sid = checkout.find_transcript(cwd, root)
    created = client.post(
        f"/projects/{slug}/sessions",
        {
            "kind": "checkout",
            "status": "processing",
            "note": note.strip(),
            "claude_session_id": claude_sid,
            "cwd": str(cwd),
        },
    )
    sid = int(created["id"])
    checkout.write_job(sid, _job(slug, sid, note.strip(), claude_sid, cwd, root, tp))
    _start(sid, root)


def worker_cmd(session_id: Annotated[int, typer.Argument()]) -> None:
    """Internal: process one check-out (run detached by `sqr checkout`)."""
    from sqr import checkout

    if not checkout.run_worker(session_id):
        raise typer.Exit(1)


def _show_handoff(slug: str, session_id: int | None) -> None:
    """Print a hand-off checkpoint, then the current brief (which ends with the rules)."""
    from sqr.checkin_view import session_when

    client = api.client()
    found: dict[str, Any] | None
    if session_id is not None:
        # Look it up among this project's hand-offs: an unknown id (or another project's
        # session) gets the friendly message below instead of a 404 exit.
        listed = client.get(f"/projects/{slug}/sessions", kind="handoff", limit=200)
        found = next((s for s in listed if s.get("id") == session_id), None)
    else:
        listed = client.get(f"/projects/{slug}/sessions", kind="handoff", limit=1)
        found = listed[0] if listed else None
    if found is None:
        what = f"hand-off #{session_id}" if session_id is not None else "hand-off"
        console.print(f"No {what} for this project yet. Start cold, or save one with /handoff.")
        return
    bits = [f"Hand-off #{found['id']}", session_when(found)]
    if found.get("agent_name"):
        bits.append(str(found["agent_name"]))
    console.print(" · ".join(bits), markup=False)
    console.print()
    text = (found.get("summary_md") or found.get("note") or "").strip()
    console.print(text or "(empty checkpoint)", markup=False, highlight=False)
    console.print()
    console.print("---", markup=False)
    console.print()
    console.print(
        client.get_text(f"/projects/{slug}/context").rstrip(), markup=False, highlight=False
    )


def handoff(
    action: Annotated[
        str | None, typer.Argument(help="`show` prints a saved hand-off and the current brief.")
    ] = None,
    stdin: Annotated[bool, typer.Option("--stdin", help="Read the checkpoint from stdin.")] = False,
    latest: Annotated[
        bool, typer.Option("--latest", help="With show: the newest (default).")
    ] = False,
    session_id: Annotated[
        int | None, typer.Option("--id", help="With show: this hand-off's session id.")
    ] = None,
    p: Annotated[str | None, typer.Option("-p", "--project", help="Project slug.")] = None,
) -> None:
    """Save a checkpoint (--stdin) or load one (`show`) for a fresh session."""
    if action == "show":
        _ = latest  # the default; accepted so the command reads naturally
        _show_handoff(project.resolve_slug(p), session_id)
        return
    if action is not None:
        fail(f"Unknown action '{action}'.", "Use `sqr handoff show` or `sqr handoff --stdin`.")
    if not stdin:
        fail("Pipe the checkpoint in.", 'Use: echo "..." | sqr handoff --stdin')
    text = sys.stdin.read().strip()
    if not text:
        fail("The checkpoint is empty.")
    slug = project.resolve_slug(p)
    cwd = Path.cwd().resolve()
    entry = paths.read_json(paths.state_path()).get(str(cwd))
    claude_sid = entry.get("session_id") if isinstance(entry, dict) else None
    api.client().post(
        f"/projects/{slug}/sessions",
        {
            "kind": "handoff",
            "status": "ready",
            "summary_md": text,
            "claude_session_id": claude_sid,
            "cwd": str(cwd),
        },
    )
    ok("Checkpoint stashed. Run /clear to start fresh; the next session gets it in its brief.")


def register(app: typer.Typer) -> None:
    """Add this module's commands to the top-level app."""
    app.command("checkout")(checkout_cmd)
    app.command("_checkout-worker", hidden=True)(worker_cmd)
    app.command("handoff")(handoff)
