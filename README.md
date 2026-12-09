# sqr CLI

The `sqr` command: goals, a board and (from Round 2) check-in/check-out and Claude Code hooks. Talks to the sqr server over HTTP.

## Install

```
uv tool install -e .
sqr login --agent "personal laptop"          # asks for the server's OWNER_TOKEN once
```

Config lives in `$XDG_CONFIG_HOME/sqr` (default `~/.config/sqr`): `config.toml` (env profiles) and `credentials.toml` (tokens, mode 600). User-only actions need the owner token: `sqr --as-me ...` or `SQR_AS_ME=1`.

Upgrading from Round 1: the entry point changed (`sqr.entry:run`), so reinstall once with
`uv tool install -e . --reinstall`.

## The loop (Round 2)

```
sqr install --print       # show the hooks JSON that would be merged (changes nothing)
sqr install               # hooks into ~/.claude/settings.json (backed up) + /checkin /checkout /handoff
sqr checkin [--md]        # where you left off; answers, proposals, next step
sqr checkout "note"       # returns at once; a detached worker runs `claude -p` and fills the session
sqr checkout --retry      # re-run the last failed check-out
sqr handoff --stdin       # store a checkpoint, then /clear
sqr context               # print the brief the SessionStart hook injects
sqr propose ... / sqr review / sqr web
sqr uninstall             # remove exactly what install added
```

Env: `SQR_CLAUDE_BIN` (default `claude`), `SQR_CHECKOUT_MODEL` (default: claude's own default),
`SQR_CONSOLE_URL` (default `http://localhost:5173`), `SQR_HEADLESS=1` turns every hook into a no-op.
Worker logs: `~/.config/sqr/logs/checkout-<id>.log`.

## Checks

```
uv run ruff check && uv run ruff format --check . && uv run pyright && uv run pytest
```
