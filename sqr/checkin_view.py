"""Rendering helpers for `sqr checkin` and `sqr review` (Rich screen and plain Markdown)."""

import re
from typing import Any

from rich.console import Group, RenderableType
from rich.padding import Padding
from rich.table import Table
from rich.text import Text

from sqr.commands import _fmt

MAX_EVENTS = 6
BAR_WIDTH = 7


def progress_bar(done: int, total: int, width: int = BAR_WIDTH) -> str:
    filled = round(width * done / total) if total else 0
    return "█" * filled + "░" * (width - filled)


def clip_sentences(text: str | None, n: int = 3) -> str:
    """At most `n` sentences, whitespace collapsed; Markdown heading lines are dropped."""
    body = "\n".join(
        line for line in (text or "").splitlines() if not re.match(r"\s*#{1,6}(\s|$)", line)
    )
    flat = " ".join(body.split())
    parts = re.split(r"(?<=[.!?])\s+", flat)
    return " ".join(parts[:n])


def session_when(session: dict[str, Any]) -> str:
    dt = _fmt.parse_time(session.get("ended_at") or session.get("created_at"))
    return dt.astimezone().strftime("%a %d %b") if dt else "?"


def last_time_header(session: dict[str, Any]) -> str:
    bits = [session_when(session)]
    if session.get("agent_name"):
        bits.append(session["agent_name"])
    return ", ".join(bits)


def _session_line(s: dict[str, Any]) -> str:
    bits = [str(s.get("kind", "?")), session_when(s)]
    if s.get("agent_name"):
        bits.append(str(s["agent_name"]))
    line = " · ".join(bits)
    if s.get("note"):
        line += f': "{_fmt.first_line(s["note"])}"'
    return line


def handoff_head(offer: dict[str, Any], n: int = 5) -> list[str]:
    text = (offer.get("summary_md") or offer.get("note") or "").strip()
    return [ln for ln in text.splitlines() if ln.strip()][:n]


def visible_events(data: dict[str, Any]) -> list[dict[str, Any]]:
    """Agent events that can still be undone, oldest first."""
    events = [e for e in data.get("agent_events", []) if not e.get("undone_at")]
    return list(reversed(events))


def event_line(event: dict[str, Any]) -> str:
    return f"{_fmt.who(event)}: #{event['task_id']} {_fmt.describe_event(event)}"


def proposal_summary(p: dict[str, Any]) -> str:
    kind, pl = p["kind"], p.get("payload_json") or {}
    if kind == "rewrite_goal":
        return "rewrite the top goal"
    if kind == "add_subgoal":
        text = f'add sub-goal "{pl.get("title", "?")}"'
        if pl.get("done_when_md"):
            text += f" (done when: {_fmt.first_line(pl['done_when_md'])})"
        return text
    verb = "activate" if kind == "activate_subgoal" else "complete"
    return f"{verb} sub-goal #{pl.get('subgoal_id', '?')}"


def sort_proposals(proposals: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """rewrite_goal last (SPEC 6.2), otherwise by id."""
    return sorted(proposals, key=lambda p: (p["kind"] == "rewrite_goal", p["id"]))


def goal_diff(old: str, new: str) -> Table:
    table = Table(show_header=True, header_style="bold", box=None, padding=(0, 2), expand=False)
    table.add_column("Old goal", ratio=1, overflow="fold")
    table.add_column("New goal", ratio=1, overflow="fold")
    table.add_row(Text(old.strip() or "(empty)"), Text(new.strip() or "(empty)"))
    return table


def proposal_block(p: dict[str, Any], old_goal: str) -> RenderableType:
    """A proposal for the Rich screen: one line, plus old vs new for a goal rewrite."""
    head = Text(f"  P#{p['id']}  {proposal_summary(p)}")
    if p.get("why"):
        head.append(f"  why: {p['why']}", style="dim")
    if p["kind"] != "rewrite_goal":
        return head
    new = (p.get("payload_json") or {}).get("top_goal_md", "")
    return Group(head, Padding(goal_diff(old_goal, new), (0, 0, 0, 4)))


def blocked_by_question(data: dict[str, Any]) -> int | None:
    """The next step's task id when that task sits in `decision` (it waits for an answer)."""
    nxt = data.get("next_step")
    tid = nxt.get("task_id") if nxt else None
    if tid is not None and any(q["id"] == tid for q in data.get("questions", [])):
        return int(tid)
    return None


def render_screen(data: dict[str, Any]) -> list[RenderableType]:
    """The six sections of SPEC 6.2 (without the header and the action prompt)."""
    out: list[RenderableType] = []
    last, ready = data.get("last_session"), data.get("last_ready_session")
    failed = last is not None and last["status"] == "failed"
    if failed and last is not None:
        out.append(
            Text(f"LAST TIME ({last_time_header(last)}) - check-out failed", style="bold red")
        )
        if last.get("note"):
            out.append(Text(f'  Your note: "{last["note"]}"'))
        out.append(
            Text(
                "  Retry the check-out: sqr checkout --retry",
                style="red",
                no_wrap=True,
                overflow="ignore",
            )
        )
    elif ready is not None:
        out.append(Text(f"LAST TIME ({last_time_header(ready)})", style="bold"))
        summary = clip_sentences(ready.get("summary_md"))
        if summary:
            out.append(Padding(Text(summary), (0, 0, 0, 2)))
        if ready.get("note"):
            out.append(Text(f'  Your note: "{ready["note"]}"'))
    else:
        out.append(Text("LAST TIME  no check-out yet", style="dim"))
    if last is not None and last["status"] == "processing":
        out.append(Text("  A check-out is still processing…", style="dim"))
    out.append(Text(""))

    offer = data.get("handoff_offer")
    if offer:
        sid = f" {offer['short_id']}" if offer.get("short_id") else ""
        out.append(Text(f"HAND-OFF AVAILABLE{sid} ({last_time_header(offer)})", style="bold"))
        out.extend(Text(f"  {ln}") for ln in handoff_head(offer))
        out.append(
            Text("  Load it: sqr handoff pull (or /handoff-pull in Claude Code)", style="dim")
        )
        out.append(Text(""))
    since = data.get("sessions_since_checkin") or []
    if since:
        out.append(Text("SINCE LAST CHECK-IN", style="bold"))
        out.extend(Text(f"  {_session_line(x)}") for x in since)
        out.append(Text(""))

    heading = data["heading"]
    line = Text("HEADING TO  ", style="bold")
    line.append(heading.get("top_goal_first_line") or "(no top goal yet)")
    out.append(line)
    sub = heading.get("active_subgoal")
    now = Text("NOW         ", style="bold")
    if sub:
        done, total = heading["tasks_done"], heading["tasks_total"]
        now.append(f"{sub['title']}   {progress_bar(done, total)}  {done}/{total}")
    else:
        now.append("no active sub-goal", style="dim")
    out.append(now)
    out.append(Text(""))

    events = visible_events(data)
    if events:
        shown = events[-MAX_EVENTS:]
        out.append(Text(f"AGENT DID ({len(events)})   [u] undo", style="bold"))
        if len(events) > len(shown):
            out.append(Text(f"  … {len(events) - len(shown)} earlier", style="dim"))
        for i, ev in enumerate(shown, 1):
            out.append(Text(f"  {i}. {event_line(ev)}"))
    else:
        out.append(Text("AGENT DID  nothing since your last check-in", style="dim"))
    out.append(Text(""))

    questions, proposals = data.get("questions", []), sort_proposals(data.get("proposals", []))
    if questions or proposals:
        out.append(Text(f"QUESTIONS ({len(questions)})", style="bold"))
        for q in questions:
            out.append(Text(f"  #{q['id']}  {_fmt.first_line(q.get('question_md')) or q['title']}"))
        if proposals:
            out.append(Text(f"PROPOSALS ({len(proposals)})", style="bold"))
            old = data["heading"].get("top_goal_md", "")
            out.extend(proposal_block(p, old) for p in proposals)
    else:
        out.append(Text("QUESTIONS  none", style="dim"))
    out.append(Text(""))

    nxt = data.get("next_step")
    if nxt:
        out.append(Text(f"NEXT  {nxt['title']}", style="bold"))
        if nxt.get("why"):
            out.append(Text(f"      why: {nxt['why']}"))
        blocked = blocked_by_question(data)
        if blocked is not None:
            out.append(
                Text(
                    f"      answer the question first (#{blocked} in Questions above)", style="red"
                )
            )
    else:
        out.append(Text("NEXT  no suggestion yet. Type your own with [t].", style="dim"))
    out.append(Text(""))
    return out


def render_md(data: dict[str, Any], slug: str) -> str:
    """The same content as Markdown, with ids so Claude can act on it."""
    proj, heading = data["project"], data["heading"]
    lines = [f"# Check-in: {proj['name']} ({slug}) · {data['space']['name']}", ""]
    last, ready = data.get("last_session"), data.get("last_ready_session")
    lines.append("## Last time")
    if last is not None and last["status"] == "failed":
        lines.append(f"- The last check-out FAILED ({last_time_header(last)}).")
        if last.get("note"):
            lines.append(f'- Your note: "{last["note"]}"')
        lines.append("- Retry it with `sqr checkout --retry`.")
    elif ready is not None:
        lines.append(f"- {last_time_header(ready)}")
        if ready.get("summary_md"):
            lines.append(f"- Summary: {clip_sentences(ready['summary_md'])}")
        if ready.get("note"):
            lines.append(f'- Your note: "{ready["note"]}"')
    else:
        lines.append("- No check-out yet.")
    offer = data.get("handoff_offer")
    if offer:
        sid = f", id {offer['short_id']}" if offer.get("short_id") else ""
        lines += ["", "## Hand-off available", f"- {last_time_header(offer)}{sid}"]
        lines.append("- Load it: sqr handoff pull (or /handoff-pull in Claude Code)")
        lines += [f"  > {ln}" for ln in handoff_head(offer)]
    since = data.get("sessions_since_checkin") or []
    if since:
        lines += ["", "## Sessions since the last check-in"]
        lines += [f"- {_session_line(x)}" for x in since]
    lines += [
        "",
        "## Heading to",
        f"- Top goal: {heading.get('top_goal_first_line') or '(none yet)'}",
    ]
    sub = heading.get("active_subgoal")
    if sub:
        done, total = heading["tasks_done"], heading["tasks_total"]
        lines.append(f"- Now: {sub['title']} (sub-goal #{sub['id']}) {done}/{total} tasks done")
    else:
        lines.append("- Now: no active sub-goal")
    lines += ["", "## Agent did (since the last check-in)"]
    events = visible_events(data)
    if events:
        lines += [
            f"- event {e['id']}: {event_line(e)} (undo: `sqr --as-me undo {e['id']}`)"
            for e in events
        ]
    else:
        lines.append("- Nothing.")
    lines += ["", "## Questions"]
    questions = data.get("questions", [])
    if questions:
        for q in questions:
            text = _fmt.first_line(q.get("question_md")) or q["title"]
            lines.append(f"- question for task #{q['id']} ({q['title']}): {text}")
            lines.append(f'  answer: `sqr --as-me answer {q["id"]} "<answer>"`')
    else:
        lines.append("- None.")
    lines += ["", "## Proposals"]
    proposals = sort_proposals(data.get("proposals", []))
    if proposals:
        for p in proposals:
            why = f" why: {p['why']}" if p.get("why") else ""
            lines.append(f"- proposal #{p['id']} ({p['kind']}): {proposal_summary(p)}.{why}")
            if p["kind"] == "rewrite_goal":
                old = heading.get("top_goal_md", "").strip() or "(empty)"
                new = (p.get("payload_json") or {}).get("top_goal_md", "").strip() or "(empty)"
                lines += ["  old goal:", *[f"  > {x}" for x in old.splitlines()]]
                lines += ["  new goal:", *[f"  > {x}" for x in new.splitlines()]]
            lines.append(
                f"  accept: `sqr --as-me review accept {p['id']}`"
                f" · reject: `sqr --as-me review reject {p['id']}`"
            )
    else:
        lines.append("- None.")
    lines += ["", "## Next"]
    nxt = data.get("next_step")
    if nxt:
        tid = f" (task #{nxt['task_id']})" if nxt.get("task_id") else ""
        lines.append(f"- {nxt['title']}{tid}")
        if nxt.get("why"):
            lines.append(f"- why: {nxt['why']}")
        blocked = blocked_by_question(data)
        if blocked is not None:
            lines.append(f"- note: answer the question on #{blocked} first (see Questions)")
    else:
        lines.append("- No suggestion yet.")
    for alt in data.get("alternatives", [])[:2]:
        lines.append(f"- alternative: task #{alt['id']} {alt['title']}")
    lines += ["", "## Start", "- Pick the next step above and begin; move its task to in_progress."]
    return "\n".join(lines) + "\n"
