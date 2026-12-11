---
description: Check in on this project with sqr (last time, questions, next step)
allowed-tools: Bash(sqr:*)
---
<!-- sqr:managed -->
Here is the current check-in for this project:

!`sqr checkin --md`

Walk me through it in chat, one thing at a time:

1. If the check-in shows "Hand-off available", first ask me whether to load that hand-off into
   this session. If yes, run `sqr handoff show --latest` and treat its output as your working
   context. If no, start cold.
2. Briefly say where we left off and what the agent did since the last check-in.
3. Ask me each open question. Record my answer with `sqr --as-me answer <task> "<answer>"`.
4. For each pending proposal, show it, ask me, then run `sqr --as-me review accept <id>` or
   `sqr --as-me review reject <id>` according to my decision.
5. Finally, propose exactly one next step with a short reason and ask whether to start on it.
