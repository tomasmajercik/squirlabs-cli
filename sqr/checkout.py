"""Check-out pipeline: transcript lookup, condensing, prompt, result model, applying, worker.

Transcripts can contain secrets. Nothing here logs transcript or prompt text, only sizes.
"""

import json
import os
import re
import subprocess
import sys
import time
from importlib import resources
from pathlib import Path
from typing import Any, Literal

import httpx
import typer
from pydantic import BaseModel, Field, ValidationError

from sqr import api, config, paths
from sqr.state import state

MAX_TRANSCRIPT_CHARS = 100_000
DEFAULT_TIMEOUT = 600
COLUMNS = ("ideas", "todo", "in_progress", "decision", "issue", "validation", "done")
Column = Literal["ideas", "todo", "in_progress", "decision", "issue", "validation", "done"]


# --- Transcript lookup -------------------------------------------------------------------------


def encode_cwd(cwd: str | Path) -> str:
    """How Claude Code names a project folder: every non-alphanumeric char becomes '-'."""
    return re.sub(r"[^A-Za-z0-9]", "-", str(cwd))


def _newest_jsonl(folder: Path) -> Path | None:
    try:
        files = [p for p in folder.glob("*.jsonl") if p.is_file()]
        return max(files, key=lambda p: p.stat().st_mtime, default=None)
    except OSError:
        return None


def _mtime(path: Path) -> float:
    try:
        return path.stat().st_mtime
    except OSError:
        return 0.0


def find_transcript(cwd: Path, root: Path | None) -> tuple[Path | None, str | None]:
    """(transcript path, claude session id) for a check-out run in `cwd`, or (None, None).

    DECISION: use the path recorded in state.json unless the newest `*.jsonl` in
    ~/.claude/projects/<encoded cwd>/ is newer: /checkout runs inside a live session, before
    SessionEnd has recorded anything for it.
    """
    cwd = cwd.resolve()
    folders = [cwd, *cwd.parents]
    recorded: dict[str, Any] = {}
    data = paths.read_json(paths.state_path())
    for folder in folders:
        entry = data.get(str(folder))
        if isinstance(entry, dict) and entry.get("transcript_path"):
            recorded = entry
            break
        if root is not None and folder == root:
            break
    state_path = Path(str(recorded["transcript_path"])) if recorded else None
    state_sid = recorded.get("session_id") if recorded else None

    best: Path | None = None
    projects = paths.claude_dir() / "projects"
    for base in {cwd: None, **({root: None} if root else {})}:
        cand = _newest_jsonl(projects / encode_cwd(base))
        if cand is not None and (best is None or _mtime(cand) > _mtime(best)):
            best = cand

    if (
        state_path is not None
        and state_path.is_file()
        and (best is None or _mtime(best) <= _mtime(state_path))
    ):
        return state_path, str(state_sid) if state_sid else state_path.stem
    if best is not None:
        return best, best.stem
    return None, None


# --- Condensing ----------------------------------------------------------------------------------


def _entry_text(obj: dict[str, Any]) -> tuple[str, str] | None:
    role = obj.get("type")
    if role not in ("user", "assistant") or obj.get("isMeta") is True:
        return None
    message = obj.get("message")
    if not isinstance(message, dict):
        return None
    content = message.get("content")
    text = ""
    if isinstance(content, str):
        text = content
    elif isinstance(content, list):
        parts = [
            b["text"]
            for b in content
            if isinstance(b, dict) and b.get("type") == "text" and isinstance(b.get("text"), str)
        ]
        text = "\n".join(parts)
    text = text.strip()
    return (role, text) if text else None


def condense_transcript(path: Path, limit: int = MAX_TRANSCRIPT_CHARS) -> str:
    """User and assistant text only (no tools, thinking, images, meta), the last `limit` chars."""
    chunks: list[str] = []
    with path.open(encoding="utf-8", errors="replace") as f:
        for line in f:
            try:
                obj = json.loads(line)
            except ValueError:
                continue
            if not isinstance(obj, dict):
                continue
            item = _entry_text(obj)
            if item is not None:
                chunks.append(f"{item[0].upper()}: {item[1]}")
    return "\n\n".join(chunks)[-limit:]


# --- Prompt --------------------------------------------------------------------------------------


def load_template() -> str:
    return resources.files("sqr").joinpath("prompts/checkout.md").read_text(encoding="utf-8")


def build_prompt(
    note: str,
    brief: str,
    tasks: list[dict[str, Any]],
    subgoals: list[dict[str, Any]],
    transcript: str,
) -> str:
    task_lines = (
        "\n".join(
            f"{t['id']} | {t.get('column')} | {t.get('subgoal_id') or '-'} | {t.get('title')}"
            for t in tasks
        )
        or "(no tasks yet)"
    )
    sub_lines = (
        "\n".join(f"{s['id']} | {s.get('status')} | {s.get('title')}" for s in subgoals)
        or "(no sub-goals yet)"
    )
    values = {
        "NOTE": note.strip() or "(no note)",
        "BRIEF": brief.strip() or "(no brief)",
        "TASKS": task_lines,
        "SUBGOALS": sub_lines,
        "TRANSCRIPT": transcript or "(no transcript available)",
    }
    out = load_template()
    # Single pass so a placeholder-looking string inside the transcript is never expanded.
    return re.sub(r"\{\{(\w+)\}\}", lambda m: values.get(m.group(1), m.group(0)), out)


# --- Result model --------------------------------------------------------------------------------


class NextStep(BaseModel):
    title: str
    why: str = ""
    task_id: int | None = None


class TaskChange(BaseModel):
    op: Literal["add", "move", "edit"]
    task_id: int | None = None
    title: str | None = None
    column: Column | None = None
    subgoal_id: int | None = None
    notes: str | None = None


class Question(BaseModel):
    task_id: int
    question: str


class Proposal(BaseModel):
    kind: Literal["rewrite_goal", "add_subgoal", "activate_subgoal", "complete_subgoal"]
    payload: dict[str, Any]
    why: str = ""


class CheckoutResult(BaseModel):
    summary: str
    next_step: NextStep
    task_changes: list[TaskChange] = Field(default_factory=list)
    questions: list[Question] = Field(default_factory=list)
    proposals: list[Proposal] = Field(default_factory=list)


def extract_json_object(text: str) -> dict[str, Any] | None:
    """The first `{...}` in `text` that parses as a JSON object (fences/prose are tolerated)."""
    decoder = json.JSONDecoder()
    pos = text.find("{")
    while pos != -1:
        try:
            obj, _ = decoder.raw_decode(text, pos)
        except ValueError:
            obj = None
        if isinstance(obj, dict):
            return obj
        pos = text.find("{", pos + 1)
    return None


def parse_result(envelope_text: str) -> CheckoutResult:
    """Claude's JSON envelope -> CheckoutResult. Raises ValueError with a short message."""
    try:
        envelope = json.loads(envelope_text)
    except ValueError:
        raise ValueError("claude did not return a JSON envelope") from None
    if not isinstance(envelope, dict):
        raise ValueError("claude did not return a JSON envelope")
    result = envelope.get("result")
    if envelope.get("is_error") or envelope.get("subtype", "success") != "success":
        raise ValueError(
            f"claude reported an error: {str(result or envelope.get('subtype'))[:200]}"
        )
    if not isinstance(result, str):
        raise ValueError("claude returned no result text")
    obj = extract_json_object(result)
    if obj is None:
        raise ValueError("no JSON object found in claude's answer")
    try:
        return CheckoutResult.model_validate(obj)
    except ValidationError as e:
        bad = ", ".join(sorted({".".join(str(x) for x in err["loc"]) for err in e.errors()}))
        raise ValueError(f"claude's JSON has the wrong shape ({bad[:150]})") from None


# --- Non-exiting API calls -----------------------------------------------------------------------


def _call(client: api.Api, method: str, path: str, body: Any = None) -> Any | None:
    """One request that never exits: returns the JSON body (or {}), None if it failed."""
    try:
        resp = client.request(method, path, json=body)
    except (typer.Exit, SystemExit, httpx.HTTPError):
        return None
    try:
        return resp.json() if resp.content else {}
    except ValueError:
        return {}


# --- Applying the result -------------------------------------------------------------------------


def apply_result(
    client: api.Api,
    slug: str,
    session_id: int,
    result: CheckoutResult,
    tasks: list[dict[str, Any]],
) -> None:
    """Apply task changes, questions and proposals. A rejected change is logged and skipped."""
    by_id = {t["id"]: t for t in tasks}
    applied = skipped = 0

    def done(ok: bool, what: str) -> None:
        nonlocal applied, skipped
        if ok:
            applied += 1
        else:
            skipped += 1
            print(f"  skipped: {what}", flush=True)

    for ch in result.task_changes:
        column = ch.column
        if column == "done":
            # DECISION: agents cannot move to done, so a "done" from the model becomes validation.
            column = "validation"
        if ch.op == "add":
            if not ch.title or not ch.title.strip():
                done(False, "add without title")
                continue
            body: dict[str, Any] = {
                "title": ch.title.strip()[:200],
                "column": "todo" if column in (None, "decision") else column,
                "notes_md": ch.notes or "",
            }
            if ch.subgoal_id is not None:
                body["subgoal_id"] = ch.subgoal_id
            done(
                _call(client, "POST", f"/projects/{slug}/tasks", body) is not None,
                "add task rejected",
            )
            continue
        task = by_id.get(ch.task_id) if ch.task_id is not None else None
        if task is None:
            done(False, f"{ch.op} of unknown task {ch.task_id}")
            continue
        patch: dict[str, Any] = {}
        if ch.op == "move":
            # DECISION: a move to decision needs a question: use `questions`, else skip.
            if column is None or column == "decision":
                done(False, f"move of #{ch.task_id} to decision/none")
                continue
            patch["column"] = column
        else:
            if ch.title and ch.title.strip():
                patch["title"] = ch.title.strip()[:200]
            if ch.notes:
                # DECISION: edits append to existing notes instead of replacing them.
                old = str(task.get("notes_md") or "").rstrip()
                patch["notes_md"] = f"{old}\n\n{ch.notes}".strip()
            if ch.subgoal_id is not None:
                patch["subgoal_id"] = ch.subgoal_id
            if column is not None and column != "decision":
                patch["column"] = column
        if not patch:
            done(False, f"empty {ch.op} of #{ch.task_id}")
            continue
        done(_call(client, "PATCH", f"/tasks/{ch.task_id}", patch) is not None, f"#{ch.task_id}")

    for q in result.questions:
        if q.task_id not in by_id or not q.question.strip():
            done(False, f"question on unknown task {q.task_id}")
            continue
        ok = _call(client, "POST", f"/tasks/{q.task_id}/ask", {"question": q.question.strip()})
        done(ok is not None, f"ask on #{q.task_id} rejected")

    for p in result.proposals:
        body = {"kind": p.kind, "payload": p.payload, "why": p.why, "session_id": session_id}
        ok = _call(client, "POST", f"/projects/{slug}/proposals", body)
        done(ok is not None, f"proposal {p.kind} rejected")
    print(f"applied {applied} change(s), skipped {skipped}", flush=True)


# --- Worker --------------------------------------------------------------------------------------


class WorkerError(Exception):
    """A failure with a short, transcript-free message that goes into sessions.error."""


def job_path(session_id: int) -> Path:
    return paths.jobs_dir() / f"{session_id}.json"


def run_claude(prompt: str, cwd: Path) -> str:
    # --no-session-persistence: the headless run must not leave its own transcript in
    # ~/.claude/projects/<cwd>/, where the next check-out would take it for the newest session.
    # --tools "": the prompt carries everything; the model only writes JSON.
    cmd = [
        os.environ.get("SQR_CLAUDE_BIN", "claude"),
        "-p",
        "--output-format",
        "json",
        "--no-session-persistence",
        "--tools",
        "",
    ]
    if model := os.environ.get("SQR_CHECKOUT_MODEL"):
        cmd += ["--model", model]
    try:
        timeout = float(os.environ.get("SQR_CHECKOUT_TIMEOUT", DEFAULT_TIMEOUT))
    except ValueError:
        timeout = DEFAULT_TIMEOUT
    try:
        proc = subprocess.run(
            cmd,
            input=prompt,
            capture_output=True,
            text=True,
            timeout=timeout,
            cwd=cwd if cwd.is_dir() else None,
            env={**os.environ, "SQR_HEADLESS": "1"},
            check=False,
        )
    except FileNotFoundError:
        raise WorkerError(f"The claude binary was not found ({cmd[0]})") from None
    except subprocess.TimeoutExpired:
        raise WorkerError(f"claude timed out after {int(timeout)} s") from None
    except OSError as e:
        raise WorkerError(f"Could not run claude ({e.strerror})") from None
    if proc.returncode != 0:
        tail = (proc.stderr or "").strip().splitlines()[-1:] or [""]
        raise WorkerError(
            f"claude exited with code {proc.returncode}: {tail[0][:150]}".rstrip(": ")
        )
    return proc.stdout


def _process(session_id: int, job: dict[str, Any], client: api.Api) -> None:
    slug = str(job["slug"])
    root = Path(job.get("project_root") or job.get("cwd") or ".")
    t0 = time.monotonic()
    brief = client.get_text(f"/projects/{slug}/context")
    tasks = client.get(f"/projects/{slug}/tasks")
    subgoals = client.get(f"/projects/{slug}/subgoals")
    print(f"fetched context ({len(brief)} chars), {len(tasks)} tasks, {len(subgoals)} sub-goals")

    tp = job.get("transcript_path")
    if not tp or not Path(tp).is_file():
        raise WorkerError("No Claude Code transcript was found for this folder")
    transcript = condense_transcript(Path(tp))
    print(f"transcript condensed to {len(transcript)} chars", flush=True)
    if not transcript:
        raise WorkerError("The transcript has no user or assistant text")

    prompt = build_prompt(str(job.get("note") or ""), brief, tasks, subgoals, transcript)
    print(f"prompt built ({len(prompt)} chars); running claude", flush=True)
    t1 = time.monotonic()
    out = run_claude(prompt, root)
    print(f"claude finished in {time.monotonic() - t1:.1f}s ({len(out)} chars)", flush=True)

    try:
        result = parse_result(out)
    except ValueError as e:
        raise WorkerError(str(e)) from None
    print(
        f"parsed: {len(result.task_changes)} changes, {len(result.questions)} questions, "
        f"{len(result.proposals)} proposals",
        flush=True,
    )
    apply_result(client, slug, session_id, result, tasks)
    step_task = result.next_step.task_id
    if step_task is not None and step_task not in {t.get("id") for t in tasks}:
        # Not one of this project's tasks: "Go" at check-in would move some other task.
        print(f"  next step: dropped unknown task {step_task}", flush=True)
        result.next_step.task_id = None
    patched = _call(
        client,
        "PATCH",
        f"/sessions/{session_id}",
        {
            "status": "ready",
            "summary_md": result.summary,
            "next_step": result.next_step.model_dump(),
            "error": None,
        },
    )
    if patched is None:
        raise WorkerError("Could not save the result to the server")
    print(f"session {session_id} ready in {time.monotonic() - t0:.1f}s", flush=True)


def run_worker(session_id: int) -> bool:
    """Process one check-out session. Always ends with the session ready or failed (if the server
    can be reached). Returns True on success."""
    print(f"worker start: session {session_id}", flush=True)
    job = paths.read_json(job_path(session_id))
    if job.get("env"):
        state.env = str(job["env"])
    error: str | None = None
    client: api.Api | None = None
    try:
        client = api.client()
        if not job.get("slug"):
            raise WorkerError("The job file is missing; run `sqr checkout --retry`")
        _process(session_id, job, client)
        return True
    except WorkerError as e:
        error = str(e)
    except (typer.Exit, SystemExit):
        error = "The server rejected a request (see the worker log)"
    except Exception as e:  # never let anything escape without failing the session
        error = f"Unexpected error: {type(e).__name__}"
    print(f"FAILED: {error}", flush=True)
    try:
        client = client or api.client()
        _call(client, "PATCH", f"/sessions/{session_id}", {"status": "failed", "error": error})
    except (typer.Exit, SystemExit, Exception):
        print("could not report the failure to the server", flush=True)
    return False


# --- Spawning ------------------------------------------------------------------------------------


def write_job(session_id: int, job: dict[str, Any]) -> None:
    paths.write_json(job_path(session_id), {"session_id": session_id, **job})


def spawn_worker(session_id: int, env: str, root: Path) -> Path:
    """Start the detached worker. Returns the log path."""
    log = paths.logs_dir() / f"checkout-{session_id}.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    with log.open("ab") as out:
        subprocess.Popen(
            [sys.executable, "-m", "sqr", "--env", env, "_checkout-worker", str(session_id)],
            start_new_session=True,
            stdin=subprocess.DEVNULL,
            stdout=out,
            stderr=out,
            cwd=root if root.is_dir() else None,
        )
    return log


def active_env() -> str:
    return config.active_env_name(state.env)
