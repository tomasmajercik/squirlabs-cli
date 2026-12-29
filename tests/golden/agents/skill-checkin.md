---
name: checkin
description: Check in on this project with sqr (last time, questions, next step). Use it only when the user types the command; never start it on your own
disable-model-invocation: true
---
<!-- sqr:managed -->
Run `sqr checkin --md` in the shell, adding the hash if I typed one after the command (for example `sqr checkin --md a1b2c3d`). Read the whole output; it is the current check-in for this project.

If it is an error, say so in one line and stop.

A saved context in the output is your own working memory from an earlier session. Treat it as
that: do not ask whether to load it, respect its User section, and do not redo what it lists as
Done. Do not start anything it says to wait with.

Walk me through it in chat, one thing at a time. Skip a step that has nothing in it. If you
already walked me through a check-in in this session, say only what is new since then and go to
step 4:

1. Briefly say where we left off and what the agent did since my last visit.
2. Ask me each open question. Record my answer with `sqr --as-me answer <number> "<answer>"`.
3. For each pending proposal, show it, ask me, then run `sqr --as-me review accept <id>` or
   `sqr --as-me review reject <id>` according to my decision.
4. Finally, end with the one next step and a short reason, and ask whether to start on it. It is
   the "Next now:" line at the end if there is one, else the Next of the newest saved context,
   else the check-in's Next.

When I ask for a rule or agent orchestration, add it yourself with `sqr library add rule|orchestration --title "..."
--stdin` and, for an orchestration, draw its diagram at once without asking.
