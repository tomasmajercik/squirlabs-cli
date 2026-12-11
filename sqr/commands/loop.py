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


def _device(s: dict[str, Any]) -> str:
    return str(s.get("agent_name") or "you")


def _local_dt(s: dict[str, Any]) -> str:
    from sqr.commands import _fmt

    dt = _fmt.parse_time(s.get("created_at"))
    return dt.astimezone().strftime("%Y-%m-%d %H:%M") if dt else "?"


def _snapshot_lines(snap: Any) -> list[str]:
    if not isinstance(snap, dict):
        return []
    lines = ["## Board at hand-off"]
    sub = snap.get("active_subgoal")
    if isinstance(sub, dict):
        lines.append(f"Active sub-goal: #{sub.get('id')} {sub.get('title')}")
    tasks = snap.get("tasks") or []
    order: list[str] = []
    grouped: dict[str, list[dict[str, Any]]] = {}
    for t in tasks:
        col = str(t.get("column", "?"))
        if col not in grouped:
            order.append(col)
        grouped.setdefault(col, []).append(t)
    for col in order:
        lines.append(f"{col}:")
        lines += [f"  #{t.get('id')} {t.get('title')}" for t in grouped[col]]
    if len(lines) == 1:
        lines.append("(nothing in progress)")
    return lines


def _print_handoff(slug: str, found: dict[str, Any], label: str) -> None:
    client = api.client()
    console.print(f"Hand-off {label} · {_local_dt(found)} · {_device(found)}", markup=False)
    newer = int(found.get("newer") or 0)
    if newer > 0:
        plural = "hand-off exists" if newer == 1 else "hand-offs exist"
        console.print(
            f"Note: {newer} newer {plural}. See `sqr handoff log`.",
            markup=False,
            highlight=False,
            soft_wrap=True,
        )
    console.print()
    text = (found.get("summary_md") or found.get("note") or "").strip()
    console.print(text or "(empty checkpoint)", markup=False, highlight=False, soft_wrap=True)
    snap = _snapshot_lines(found.get("snapshot_json"))
    if snap:
        console.print()
        for ln in snap:
            console.print(ln, markup=False, highlight=False, soft_wrap=True)
    console.print()
    console.print("---", markup=False)
    console.print()
    console.print(
        client.get_text(f"/projects/{slug}/context").rstrip(),
        markup=False,
        highlight=False,
        soft_wrap=True,
    )


def _pull(slug: str, ref: str | None, session_id: int | None) -> None:
    client = api.client()
    if session_id is not None:
        resp = client.request("GET", f"/sessions/{session_id}", allow=(404,))
        if resp.status_code == 404 or resp.json().get("kind") != "handoff":
            fail(f"No hand-off #{session_id}.")
        found = resp.json()
        if found.get("short_id"):
            # Re-read through the project's hand-offs: scopes it to this project (as before)
            # and adds the "newer" count.
            resp = client.request(
                "GET", f"/projects/{slug}/handoffs/{found['short_id']}", allow=(404,)
            )
            if resp.status_code == 404:
                fail(f"No hand-off #{session_id}.")
            found = resp.json()
        _print_handoff(slug, found, str(found.get("short_id") or f"#{found['id']}"))
        return
    path = f"/projects/{slug}/handoffs/{ref}" if ref else f"/projects/{slug}/handoffs/latest"
    resp = client.request("GET", path, allow=(404, 409))
    if resp.status_code == 404:
        if ref:
            fail(f"No hand-off {ref}.")
        console.print("No hand-offs for this project yet. Start cold, or save one with /handoff.")
        return
    if resp.status_code == 409:
        from sqr.api import _detail

        fail(_detail(resp))
    found = resp.json()
    _print_handoff(slug, found, str(found.get("short_id") or f"#{found['id']}"))


def _log(slug: str, n: int) -> None:
    from sqr.commands import _fmt

    items = api.client().get(f"/projects/{slug}/handoffs", limit=n)
    if not items:
        console.print("No hand-offs for this project yet. Save one with /handoff.")
        return
    for i, s in enumerate(items):
        text = (s.get("summary_md") or s.get("note") or "").strip()
        first = next(
            (
                ln.strip()
                for ln in text.splitlines()
                if ln.strip() and not ln.strip().startswith("#")
            ),
            "",
        ) or _fmt.first_line(text)
        if len(first) > 70:
            first = first[:69].rstrip() + "…"
        ident = str(s.get("short_id") or f"#{s['id']}")
        line = f"{ident}  {_local_dt(s)}  {_device(s)}  {first}"
        if i == 0:
            line += "  (latest)"
        console.print(line, markup=False, highlight=False, soft_wrap=True)


def _push(slug: str) -> None:
    text = sys.stdin.read().strip()
    if not text:
        fail("The checkpoint is empty.")
    cwd = Path.cwd().resolve()
    entry = paths.read_json(paths.state_path()).get(str(cwd))
    claude_sid = entry.get("session_id") if isinstance(entry, dict) else None
    created = api.client().post(
        f"/projects/{slug}/sessions",
        {
            "kind": "handoff",
            "status": "ready",
            "summary_md": text,
            "claude_session_id": claude_sid,
            "cwd": str(cwd),
        },
    )
    sid = created.get("short_id") if isinstance(created, dict) else None
    if sid:
        ok(
            f"Hand-off {sid} saved. In a new session run: /handoff-pull {sid} "
            "(or /handoff-pull for the latest)",
            soft_wrap=True,
        )
    else:
        ok("Checkpoint stashed. Run /clear to start fresh; the next session gets it in its brief.")


def handoff(
    action: Annotated[
        str | None,
        typer.Argument(help="`push` (or --stdin), `pull [ref]`, `log`; `show` = pull."),
    ] = None,
    ref: Annotated[str | None, typer.Argument(help="With pull/show: a hand-off id.")] = None,
    stdin: Annotated[bool, typer.Option("--stdin", help="Read the checkpoint from stdin.")] = False,
    latest: Annotated[
        bool, typer.Option("--latest", help="With show: the newest (default).")
    ] = False,
    session_id: Annotated[
        int | None, typer.Option("--id", help="With show: this hand-off's numeric session id.")
    ] = None,
    n: Annotated[int, typer.Option("-n", help="With log: how many to list.")] = 20,
    p: Annotated[str | None, typer.Option("-p", "--project", help="Project slug.")] = None,
) -> None:
    """Hand-offs, like git commits: `push` saves one, `pull` loads one, `log` lists them."""
    if action in ("pull", "show"):
        _ = latest  # the default; accepted so `show --latest` reads naturally
        _pull(project.resolve_slug(p), None if latest else ref, session_id)
        return
    if action == "log":
        _log(project.resolve_slug(p), n)
        return
    if action not in (None, "push"):
        fail(
            f"Unknown action '{action}'.",
            "Use `sqr handoff push --stdin`, `pull [id]` or `log`.",
        )
    if not stdin:
        fail("Pipe the checkpoint in.", 'Use: echo "..." | sqr handoff push --stdin')
    _push(project.resolve_slug(p))


def register(app: typer.Typer) -> None:
    """Add this module's commands to the top-level app."""
    app.command("checkout")(checkout_cmd)
    app.command("_checkout-worker", hidden=True)(worker_cmd)
    app.command("handoff")(handoff)
