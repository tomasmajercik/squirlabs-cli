<!-- sqr:begin (managed by sqr, edits inside are overwritten) -->
## sqr (project memory)

- In a folder linked to sqr (a `.sqr` file here or in a parent folder) you get a project brief at session start. If you did not, run `sqr context`.
- Follow the rules and agent orchestration in that brief.
- Keep the board live while you work: `sqr task add|mv|show ...`, `sqr board`.
- At the end of the work the user runs `/checkout` (and `/checkin` when they come back). Do not save a context unless they ask.
- Never wait for the user: ask with `sqr ask <task number> "question"` and carry on with something else.
- History records who did what as `<agent>@<device>`.
<!-- sqr:end -->
