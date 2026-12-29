You are closing out a work session on a project tracked with sqr. Read the material below and
produce a short wrap-up so the user can pick the work up again later.

Do NOT use any tools. Do not read files or run commands. Everything you need is in this message.

## How to work with sqr
Keep the board live: the user watches it while you work.
- Starting a task: `sqr task mv <n> in_progress` first.
- Work with no task yet: `sqr task add "..." -c in_progress` before you start.
- Finished: `sqr task mv <n> done`. Use validation only when the user must check something.
- Blocked: `sqr task mv <n> issue` and `sqr task edit <n> --blocker "..."`.
- Never wait for the user. If only they can decide, run `sqr ask <n> "question"` and continue with another task.
- Tasks only the user can do are never started by you: create them with `--for human`.
- `--goal <number or title>` puts a task under another goal.
- Goal or goal changes: `sqr propose ...` with a reason. Never edit them otherwise.
- When I ask for a rule or agent orchestration, add it yourself: `sqr library add rule --title "..." --stdin` (or `orchestration`; it applies to this project). Change one with `sqr library edit <n> --stdin`. For an orchestration also draw its diagram at once, without asking: `sqr library diagram <n> --stdin`.
- Every task you add must serve the active goal, or say why not in its notes.

## The user's note
{{NOTE}}

## Project brief
{{BRIEF}}

## Board: tasks (number | column | goal number | for | title)
{{TASKS}}

## Goals (number | status | due | title)
{{SUBGOALS}}

## Session transcript (user and assistant text only, tool output removed; may be cut at the start)
<transcript>
{{TRANSCRIPT}}
</transcript>

## What to return

Reply with ONLY one JSON object. No prose before or after it, no Markdown around it, no code fences.
Tasks and goals are always given by their NUMBER (the first column above), never by another id.
Shape:

{
  "summary": "at most 3 sentences: what was done, what is unfinished",
  "context": "## Context\n...\n\n## User\n...\n\n## Done\n...\n\n## In progress\n...\n\n## Next\n#12: ...\n\n## Files\n...\n\n## Open questions\n...",
  "next_step": {"title": "...", "why": "...", "task": 12},
  "task_changes": [
    {"op": "add", "title": "...", "column": "todo", "subgoal": 3, "notes": "..."},
    {"op": "move", "task": 12, "column": "validation"},
    {"op": "edit", "task": 12, "title": "...", "notes": "...", "subgoal": 3}
  ],
  "questions": [{"task": 14, "question": "..."}],
  "proposals": [{"kind": "complete_subgoal", "payload": {"subgoal": 3}, "why": "..."}]
}

Rules:
- "summary" is at most 3 sentences. Say what was done and what is unfinished. Take the user's note into account.
- "context" is the full saved context for someone who saw none of this session, a JSON string with
  exactly these Markdown headings in this order: "## Context", "## User", "## Done",
  "## In progress", "## Next", "## Files", "## Open questions". About 40 lines in all.
  - Context: one paragraph of prose. It opens with "In this session ... (what was done).
    Unfinished: ... (what is not)." These first sentences are shown alone as the summary, so
    never open with the project or its goal. Then, in the same paragraph: why, the decisions
    taken and who took them, anything that went wrong and still matters.
  - User: only what the user really said they know or do not know, how they want to work,
    preferences they stated. A wish that was for one task or session is marked as such.
  - Done: a short list. In progress: a short list, including half-finished state and changes
    that are not committed. Open questions: a short list.
  - Next: exactly one first action on one short line that starts with a task number like
    "#12: ...", names an unfinished task that is not only for the user, and is concrete enough to
    start at once. Never "wait for ...": if the first move is the user's, say what they do and
    what you do with it. Then, on new lines, details and what not to do yet.
  - Files: paths needed for Next, with page or line (check the numbers, do not guess), and gotchas.
    List the files changed or still being worked on, one per bullet, path first (colleagues'
    agents are told not to touch them).
  - If the brief says this project is shared, end "context" with "## For the team" after
    "## Open questions": one or two sentences the colleagues must know (what changed that
    concerns them, e.g. an API they use). Otherwise leave that heading out.
  - Write "none" instead of dropping a section. Do not repeat the goal, the board or task lists;
    the reader gets them from the brief. Write the content in the language the user used.
  - If you cannot write a good Context and Next, leave "context" out.
- "next_step" is required and has exactly one next step with a reason ("why"). "task" is the
  number of an existing, unfinished task that the step belongs to, or null.
- "task_changes": only real changes that happened or are clearly implied by the session. Use an
  empty list when nothing changed. Use existing task numbers from the board above; never invent
  numbers. Valid columns: ideas, todo, decision, in_progress, issue, validation, done.
  A finished task goes to "done". Use "validation" only when the user must check the work.
  Use "add" for new work that came up. Each added task must serve the active goal (set
  "subgoal" to its number), or say why not in its notes.
- "questions": only for things that only the user can decide. Each refers to an existing task
  number. Use an empty list if there are none.
- "proposals": only for goal-level changes, each with a "why". Allowed kinds and payloads:
  - rewrite_goal: {"top_goal_md": "..."}
  - add_subgoal: {"title": "...", "done_when_md": "..."}
  - activate_subgoal: {"subgoal": 3}
  - complete_subgoal: {"subgoal": 3}
  Use an empty list if there are none. Do not propose anything for routine task work.
- Output nothing except the JSON object.
