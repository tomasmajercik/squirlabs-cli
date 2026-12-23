"""Check-out pipeline: transcript lookup, condensing, prompt, result model, applying, worker.

Transcripts can contain secrets. Nothing here logs transcript or prompt text, only sizes.
"""

import json
import os
import re
import shutil
import subprocess
import sys
import time
from importlib import resources
from pathlib import Path
from typing import Any, Literal

import httpx
import typer
from pydantic import BaseModel, Field, ValidationError

from sqr import api, claude_session, config, localtime, paths
from sqr.clean import clean
from sqr.state import state

MAX_TRANSCRIPT_CHARS = 100_000
DEFAULT_TIMEOUT = 600
COLUMNS = ("ideas", "todo", "decision", "in_progress", "issue", "validation", "done")
Column = Literal["ideas", "todo", "decision", "in_progress", "issue", "validation", "done"]


# --- Transcript lookup -------------------------------------------------------------------------


encode_cwd = paths.encode_cwd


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


def resolve_session(
    cwd: Path, root: Path | None, slug: str | None = None
) -> tuple[Path | None, str | None]:
    """(transcript path, claude session id) of the session this command runs in.

    The id comes from the environment (Claude Code sets it for its Bash tool); without it the
    older lookup by folder and state.json is used."""
    sid = claude_session.current_id()
    if sid is None:
        return find_transcript(cwd, root)
    rec = claude_session.ensure(sid, cwd, slug)
    tp = rec.get("transcript_path")
    if isinstance(tp, str) and Path(tp).is_file():
        return Path(tp), sid
    found, _ = find_transcript(cwd, root)
    return (found if found and found.stem == sid else None), sid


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
    """The prompt for the background summariser. Tasks and goals are shown by number."""
    sub_num = {s["id"]: s.get("number") for s in subgoals}
    task_lines = (
        "\n".join(
            f"{t.get('number')} | {t.get('column')} | {sub_num.get(t.get('subgoal_id')) or '-'}"
            f" | {t.get('assignee') or 'anyone'} | {t.get('title')}"
            for t in tasks
        )
        or "(no tasks yet)"
    )
    sub_lines = (
        "\n".join(
            f"{s.get('number')} | {s.get('status')} | {s.get('due_on') or '-'} | {s.get('title')}"
            for s in subgoals
        )
        or "(no goals yet)"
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


# --- The full context (seven sections) -----------------------------------------------------------

SECTIONS = ("Context", "User", "Done", "In progress", "Next", "Files", "Open questions")
REQUIRED_SECTIONS = ("Context", "Next")
# Optional, after Open questions: only in a shared project. Never reported as missing.
OPTIONAL_SECTIONS = ("For the team",)


def section_bodies(text: str) -> dict[str, str]:
    """`## Heading` -> body text (lower-case heading names). Headings inside code fences are not
    headings."""
    out: dict[str, list[str]] = {}
    current: str | None = None
    fenced = False
    for line in text.splitlines():
        if line.lstrip().startswith("```"):
            fenced = not fenced
        m = None if fenced else re.match(r"^##\s+(?!#)(.+?)\s*$", line)
        if m:
            current = str(m.group(1)).strip().lower()
            out[current] = out.get(current, [])
        elif current is not None:
            out[current].append(line)
    return {k: "\n".join(v).strip() for k, v in out.items()}


def check_context(text: str) -> tuple[list[str], list[str]]:
    """(required sections that are missing or empty, other sections that are missing)."""
    bodies = section_bodies(text)
    required = [h for h in REQUIRED_SECTIONS if not bodies.get(h.lower())]
    other = [h for h in SECTIONS if h not in REQUIRED_SECTIONS and h.lower() not in bodies]
    return required, other


# --- Result model --------------------------------------------------------------------------------


class NextStep(BaseModel):
    title: str
    why: str = ""
    task: int | None = None  # task number


class TaskChange(BaseModel):
    op: Literal["add", "move", "edit"]
    task: int | None = None  # task number
    title: str | None = None
    column: Column | None = None
    subgoal: int | None = None  # goal number
    notes: str | None = None


class Question(BaseModel):
    task: int  # task number
    question: str


class Proposal(BaseModel):
    kind: Literal["rewrite_goal", "add_subgoal", "activate_subgoal", "complete_subgoal"]
    payload: dict[str, Any]
    why: str = ""


class CheckoutResult(BaseModel):
    summary: str
    context: Any = None  # only used when it is a string with the required sections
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
    subgoals: list[dict[str, Any]],
) -> None:
    """Apply task changes, questions and proposals. The result speaks in numbers; they are mapped
    to ids here. A rejected change or an unknown number is logged and skipped."""
    by_num = {t["number"]: t for t in tasks if "number" in t}
    sub_ids = {s["number"]: s["id"] for s in subgoals if "number" in s}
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
        sub_id: int | None = None
        if ch.subgoal is not None:
            sub_id = sub_ids.get(ch.subgoal)
            if sub_id is None:
                print(f"  note: unknown goal {ch.subgoal}, left out", flush=True)
        if ch.op == "add":
            if not ch.title or not ch.title.strip():
                done(False, "add without title")
                continue
            body: dict[str, Any] = {
                "title": ch.title.strip()[:200],
                "column": "todo" if column in (None, "decision") else column,
                "notes_md": ch.notes or "",
            }
            if sub_id is not None:
                body["subgoal_id"] = sub_id
            done(
                _call(client, "POST", f"/projects/{slug}/tasks", body) is not None,
                "add task rejected",
            )
            continue
        task = by_num.get(ch.task) if ch.task is not None else None
        if task is None:
            done(False, f"{ch.op} of unknown task #{ch.task}")
            continue
        patch: dict[str, Any] = {}
        if ch.op == "move":
            # DECISION: a move to decision needs a question: use `questions`, else skip.
            if column is None or column == "decision":
                done(False, f"move of #{ch.task} to decision/none")
                continue
            patch["column"] = column
        else:
            if ch.title and ch.title.strip():
                patch["title"] = ch.title.strip()[:200]
            if ch.notes:
                # DECISION: edits append to existing notes instead of replacing them.
                old = str(task.get("notes_md") or "").rstrip()
                patch["notes_md"] = f"{old}\n\n{ch.notes}".strip()
            if sub_id is not None:
                patch["subgoal_id"] = sub_id
            if column is not None and column != "decision":
                patch["column"] = column
        if not patch:
            done(False, f"empty {ch.op} of #{ch.task}")
            continue
        done(_call(client, "PATCH", f"/tasks/{task['id']}", patch) is not None, f"#{ch.task}")

    for q in result.questions:
        qtask = by_num.get(q.task)
        if qtask is None or not q.question.strip():
            done(False, f"question on unknown task #{q.task}")
            continue
        ok = _call(client, "POST", f"/tasks/{qtask['id']}/ask", {"question": q.question.strip()})
        done(ok is not None, f"ask on #{q.task} rejected")

    for p in result.proposals:
        payload = dict(p.payload)
        if p.kind in ("activate_subgoal", "complete_subgoal"):
            sid = sub_ids.get(payload.get("subgoal"))  # type: ignore[arg-type]
            if sid is None:
                done(False, f"proposal {p.kind} for unknown goal {payload.get('subgoal')}")
                continue
            payload = {"subgoal_id": sid}
        body = {"kind": p.kind, "payload": payload, "why": p.why, "session_id": session_id}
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
    cmd[0] = shutil.which(cmd[0]) or cmd[0]  # Windows: finds claude.exe / claude.cmd via PATHEXT
    try:
        proc = subprocess.run(
            cmd,
            input=prompt,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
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
    brief = client.get_text(f"/projects/{slug}/context", **localtime.context_params())
    tasks = client.get(f"/projects/{slug}/tasks")
    subgoals = client.get(f"/projects/{slug}/subgoals")
    print(f"fetched context ({len(brief)} chars), {len(tasks)} tasks, {len(subgoals)} goals")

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
    apply_result(client, slug, session_id, result, tasks, subgoals)
    by_num = {t["number"]: t["id"] for t in tasks if "number" in t}
    step_task = result.next_step.task
    step_id = by_num.get(step_task) if step_task is not None else None
    if step_task is not None and step_id is None:
        # Not one of this project's tasks: "Go" at check-in would move some other task.
        print(f"  next step: dropped unknown task #{step_task}", flush=True)
    patch: dict[str, Any] = {
        "status": "ready",
        "summary_md": clean(result.summary or ""),
        "next_step": {
            "title": result.next_step.title,
            "why": result.next_step.why,
            "task_id": step_id,
        },
        "error": None,
    }
    if isinstance(result.context, str) and result.context.strip():
        missing, _ = check_context(result.context)
        if missing:
            print(f"  context dropped: missing {', '.join(missing)}", flush=True)
        else:
            patch["context_md"] = clean(result.context)
    else:
        print("  no full context in the answer; saving the summary only", flush=True)
    patched = _call(client, "PATCH", f"/sessions/{session_id}", patch)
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
    detach: dict[str, Any]
    if paths.is_windows():
        # No fork or setsid on Windows: a new process group without a console window.
        flags = getattr(subprocess, "DETACHED_PROCESS", 0x8)
        flags |= getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x200)
        flags |= getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
        detach = {"creationflags": flags}
    else:
        detach = {"start_new_session": True}
    with log.open("ab") as out:
        subprocess.Popen(
            [sys.executable, "-m", "sqr", "--env", env, "_checkout-worker", str(session_id)],
            stdin=subprocess.DEVNULL,
            stdout=out,
            stderr=out,
            cwd=root if root.is_dir() else None,
            **detach,
        )
    return log


def active_env() -> str:
    return config.active_env_name(state.env)
