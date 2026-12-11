You are closing out a work session on a project tracked with sqr. Read the material below and
produce a short wrap-up so the user can pick the work up again later.

Do NOT use any tools. Do not read files or run commands. Everything you need is in this message.

## How to work with sqr
Keep the board live: the user watches it while you work.
- Starting a task: `sqr task mv <id> in_progress` first.
- Work with no task yet: `sqr task add "..." -c in_progress` before you start.
- Finished: `sqr task mv <id> done`. Use `validation` only when the user must check the work.
- Blocked: `sqr task mv <id> issue` and `sqr task edit <id> --blocker "..."`.
- Never wait for the user. If only they can decide, run `sqr ask <task> "question"` and continue with another task.
- Goal or sub-goal changes: `sqr propose ...` with a reason. Never edit them otherwise.
- Every task you add must serve the active sub-goal, or say why not in its notes.

## The user's note
{{NOTE}}

## Project brief
{{BRIEF}}

## Board: tasks (id | column | sub-goal id | title)
{{TASKS}}

## Sub-goals (id | status | title)
{{SUBGOALS}}

## Session transcript (user and assistant text only, tool output removed; may be cut at the start)
<transcript>
{{TRANSCRIPT}}
</transcript>

## What to return

Reply with ONLY one JSON object. No prose before or after it, no Markdown, no code fences.
Shape:

{
  "summary": "at most 3 sentences: what was done, what is unfinished",
  "next_step": {"title": "...", "why": "...", "task_id": 12},
  "task_changes": [
    {"op": "add", "title": "...", "column": "todo", "subgoal_id": 3, "notes": "..."},
    {"op": "move", "task_id": 12, "column": "validation"},
    {"op": "edit", "task_id": 12, "title": "...", "notes": "...", "subgoal_id": 3}
  ],
  "questions": [{"task_id": 14, "question": "..."}],
  "proposals": [{"kind": "complete_subgoal", "payload": {"subgoal_id": 3}, "why": "..."}]
}

Rules:
- "summary" is at most 3 sentences. Say what was done and what is unfinished. Take the user's note into account.
- "next_step" is required and has exactly one next step with a reason ("why"). "task_id" is the id of
  an existing task that the step belongs to, or null.
- "task_changes": only real changes that happened or are clearly implied by the session. Use an
  empty list when nothing changed. Use existing task ids from the board above; never invent ids.
  Valid columns: ideas, todo, in_progress, decision, issue, validation, done.
  A finished task goes to "done". Use "validation" only when the user must check the work.
  Use "add" for new work that came up. Each added task must serve the active sub-goal (set
  "subgoal_id"), or say why not in its notes.
- "questions": only for things that only the user can decide. Each refers to an existing task id.
  Use an empty list if there are none.
- "proposals": only for goal-level changes, each with a "why". Allowed kinds and payloads:
  - rewrite_goal: {"top_goal_md": "..."}
  - add_subgoal: {"title": "...", "done_when_md": "..."}
  - activate_subgoal: {"subgoal_id": 3}
  - complete_subgoal: {"subgoal_id": 3}
  Use an empty list if there are none. Do not propose anything for routine task work.
- Output nothing except the JSON object.
