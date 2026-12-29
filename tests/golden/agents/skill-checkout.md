---
name: checkout
description: Check out of this project with sqr, saving where we stopped. Use it only when the user types the command; never start it on your own
disable-model-invocation: true
---
<!-- sqr:managed -->
Save where we stopped, so a fresh session (today or next month) can continue without this
conversation. My note is: the text I typed after the command (empty = none).

**Step 1: bring the board up to date.** Only where it is not already. Use the sqr commands from
the rules in your brief:

- Finished tasks go to done (`sqr task mv <number> done`), also mine that I said I finished. Use
  validation only when I must check.
- New work that came up: `sqr task add "..." -c todo`.
- Things only I can decide: `sqr ask <number> "question"`.
- A rule or agent orchestration I asked for: add it yourself with `sqr library add rule|orchestration --title "..." --stdin`;
  for an orchestration draw its diagram at once, without asking (`sqr library diagram <n> --stdin`).

**Step 2: write the full context.** Markdown with exactly these seven headings, in this order (plus one optional eighth, below).
The headings are in English; write the content in the language I use with you. About 40 lines.
Write for someone who saw none of this conversation. The reader already gets the goal, the board
and the sqr rules from the brief, so do not repeat them and do not list tasks.

```
## Context
In this session ... (what was done). Unfinished: ... (what is not). These first sentences are
shown alone as the summary, so do not open with the project or its goal. Then, in the same
paragraph: why, the decisions taken and who took them, what went wrong and still matters.

## User
What I said I know or do not know (and what you already explained), how I want to work,
preferences I stated. Only what I really said; if a wish was for one task or session, say so.
Carry over still-valid notes from the context this session loaded.

## Done
What is finished, short.

## In progress
Including half-finished state and changes that are not committed.

## Next
#12: exactly one first action, on one short line, concrete enough to start at once.
The number is an unfinished task that is not only for me. Never "wait for ...": if the first
move is mine, say what I do and what you do with it. Then, on new lines, details and what not
to do yet.

## Files
Paths needed for Next, with page or line (check the numbers, do not guess), and gotchas.
Carry over still-valid notes. List the files you changed or are still working on, one per
bullet, path first (colleagues' agents are told not to touch them).

## Open questions
```

If the brief says this project is shared, end with `## For the team` after `## Open questions`:
one or two sentences your colleagues must know (what changed that concerns them, e.g. an API
they use). Otherwise leave that heading out.

Write "none" under a heading instead of dropping it. Do not invent anything: if you do not know,
say so.

**Step 3: save it** with a heredoc, exactly as written, without cutting anything:

```
sqr checkout 'my note' --stdin <<'SQR_EOF'
<the full context>
SQR_EOF
```

Leave the note argument out when my note is empty. Otherwise put it in single quotes; if it
contains a single quote, `$` or a backtick, escape it safely (a single quote becomes `'\''`).
Never paste it into double quotes.

If sqr says something is missing, fix the context and run it again. When it is saved, report the
hash it printed in one line. Nothing else.
