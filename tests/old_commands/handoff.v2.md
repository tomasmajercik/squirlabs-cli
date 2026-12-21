---
description: Hand off to a fresh session with an sqr checkpoint (then /clear)
allowed-tools: Bash(sqr:*)
---
<!-- sqr:managed -->
Write a short checkpoint of this session in Markdown, at most 15 lines, with these sections:
Done, In progress, Next, Open questions.

Then save it by piping it into sqr with a heredoc:

```
sqr handoff push --stdin <<'SQR_EOF'
<the checkpoint>
SQR_EOF
```

When that succeeds, tell me to run /clear (or open a new Claude Code session) and then
`/handoff-pull <id>`, using the id that the command printed.
