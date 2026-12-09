# sqr CLI

The `sqr` command: goals, a board and (from Round 2) check-in/check-out and Claude Code hooks. Talks to the sqr server over HTTP.

## Install

```
uv tool install -e .
sqr login --agent "personal laptop"          # asks for the server's OWNER_TOKEN once
```

Config lives in `$XDG_CONFIG_HOME/sqr` (default `~/.config/sqr`): `config.toml` (env profiles) and `credentials.toml` (tokens, mode 600). User-only actions need the owner token: `sqr --as-me ...` or `SQR_AS_ME=1`.

## Checks

```
uv run ruff check && uv run ruff format --check . && uv run pyright && uv run pytest
```
