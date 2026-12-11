# sqr

The command-line client for [SquirLabs](https://squirlabs.com).

It gives your Claude Code sessions a memory of a project: its goals, a task board and the history of past sessions.
Every session starts with that context, and wraps up by recording what happened and what comes next.

## Install

```
curl -fsSL https://squirlabs.com/install.sh | sh
```

Or manually, with [uv](https://docs.astral.sh/uv/) (Python 3.12, which uv can fetch for you) and [Claude Code](https://claude.com/claude-code) installed:

```
uv tool install --python 3.12 git+https://github.com/tomasmajercik/squirlabs-cli
```

Check it worked with `sqr --version`.

## Quick start

```
sqr login                  # opens the browser to pair this machine with your account
sqr install                # Claude Code hooks + the /checkin /checkout /handoff /handoff-pull commands
cd <your project>
sqr init                   # link this folder to a project
claude
```

Inside Claude Code:

- `/checkin` shows where you left off: last time, open questions, the next step.
- `/checkout` wraps up the session in the background (summary, board changes, next step).
- `/handoff` saves a checkpoint so a fresh session (after `/clear`) can continue from it.
- `/handoff-pull` loads a hand-off into the current session.

Hand-offs work like git commits:

- `/handoff` = push: stores a checkpoint plus a board snapshot and prints a short id.
- `/handoff-pull` = pull the latest; `/handoff-pull <id>` = pull that one.
- `sqr handoff log` lists them (`sqr handoff pull [id]` does the same from a shell).

## Updating

```
sqr update
```

This runs `uv tool upgrade sqr`, then refreshes the Claude Code hooks and slash commands automatically (only if you had run `sqr install` before). There is no need to re-run `sqr install` after an update. If sqr was not installed with uv, it tells you to re-run the install script.

## Commands

| Command | What it does |
| --- | --- |
| `login`, `logout` | Pair this machine with your account, or forget the stored credentials |
| `init` | Link the current folder to a project |
| `update` | Upgrade sqr |
| `install`, `uninstall` | Add or remove the Claude Code hooks and slash commands |
| `checkin`, `checkout`, `handoff` | The session loop |
| `context` | Print the brief that new sessions start with |
| `goal`, `sub` | Show or edit the top goal and sub-goals |
| `board`, `task` | The task board; add, move, edit and inspect tasks |
| `ask`, `answer` | Park a task on a question; answer it |
| `propose`, `review` | Propose goal-level changes; accept or reject them |
| `space` | Spaces: areas of life with working-style rules |
| `undo` | Undo one task event |
| `web` | Open the web console on this project |

Run `sqr <command> --help` for details. Use `--as-me` (or `SQR_AS_ME=1`) for actions that only you, not the agent, may take.

## Configuration

Files live in `$XDG_CONFIG_HOME/sqr` (default `~/.config/sqr`):

- `config.toml`: settings (only needed for local development, see below).
- `credentials.toml` (mode 600): your login tokens.

Environment variables:

| Variable | Purpose |
| --- | --- |
| `SQR_CONSOLE_URL` | Web console base URL (default: https://console.squirlabs.com) |
| `SQR_CLAUDE_BIN` | The `claude` binary used by `sqr checkout` |
| `SQR_CHECKOUT_MODEL` | Model used for the checkout summary |
| `SQR_HEADLESS` | Set to `1` to make all hooks do nothing |
| `SQR_AS_ME` | Same as `--as-me` |

## Local development

```
uv sync
uv tool install -e .          # puts an editable `sqr` on your PATH
```

sqr talks to https://api.squirlabs.com by default. To use a self-hosted or dev server, switch
environments (an env is a named API profile; credentials are stored per env, so log in again
after switching):

```
sqr env                                  # show the active env and the others
sqr env use local                        # a server on http://localhost:8000
sqr env add staging https://api.example.com
sqr --env staging board                  # use an env for one command (or SQR_ENV=staging)
sqr env use prod                         # back to the default
```

`SQR_CONSOLE_URL` overrides the web console URL (local default: http://localhost:5173).

Checks:

```
uv run ruff check && uv run ruff format --check . && uv run pyright && uv run pytest
```

Tests run with a temporary `HOME` and never touch your real config or the real `claude`.
