---
description: Pull an sqr hand-off into this session (id = $ARGUMENTS, empty = latest)
argument-hint: [id]
allowed-tools: Bash(sqr:*)
---
<!-- sqr:managed -->
Load a hand-off from sqr. Use the Bash tool to run `sqr handoff pull $ARGUMENTS`
(if $ARGUMENTS is empty, run `sqr handoff pull` for the latest one).

Treat its output as your working context. Then:

1. Briefly summarize where we are.
2. If the output says newer hand-offs exist, mention it.
3. Continue with the Next item from the checkpoint. If it is unclear, ask me first.
