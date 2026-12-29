# sqr

The command-line client for [SquirLabs](https://squirlabs.com).

It gives your Claude Code sessions a memory of a project: its goals, a task board and the history of past sessions.
Every session starts with that context, and wraps up by recording what happened and what comes next.

## Install

macOS, Linux and WSL:

```
curl -fsSL https://squirlabs.com/install.sh | sh
```

Windows (works in cmd, PowerShell and Windows Terminal; no administrator, no git needed):

```
powershell -ExecutionPolicy ByPass -c "irm https://squirlabs.com/install.ps1 | iex"
```

Both accept `SQR_REF` (branch, tag or commit) and `SQR_INSTALL_SOURCE` (another source). Open a new terminal
afterwards if `sqr` is not found. On Windows the config lives in `%LOCALAPPDATA%\sqr` (or
`$XDG_CONFIG_HOME\sqr` if you set it), and `sqr install` writes the full path of `sqr.exe` into the
hooks (with forward slashes, so Git Bash, cmd and PowerShell all read it). Claude Code on Windows
needs Git for Windows. In WSL, install and use sqr as on Linux, separately from the Windows side.

Or manually, with [uv](https://docs.astral.sh/uv/) (Python 3.12, which uv can fetch for you) and [Claude Code](https://claude.com/claude-code) installed:

```
uv tool install --python 3.12 https://github.com/tomasmajercik/squirlabs-cli/archive/main.zip
```

Check it worked with `sqr --version`.

## Quick start

```
sqr login                  # 1. opens the browser to pair this machine (the device) with your account
sqr install                # 2. hooks and /checkin, /checkout for the agents found here (Claude Code, Codex, ...)
cd <your project>
sqr init                   # link this folder to a project
claude
```

`sqr login` only pairs the device. The agents (Claude Code, Codex, Gemini CLI, Copilot CLI) are set up
by `sqr install`, which asks which ones (Enter = all found).

In Codex type `$checkin` and `$checkout` instead of `/checkin` and `/checkout`. Codex blocks the
network in its shell by default, so `sqr install` asks once: "Let Codex's shell commands reach the
sqr server? [Y/n]". Answer yes in a normal terminal (it adds a permissions profile to
`~/.codex/config.toml`; file writes stay limited to the project). Without it, approve each sqr command
when Codex asks. On Windows Codex also offers to set up its sandbox the first time it starts
(administrator prompt, a few minutes): accept it.

Inside Claude Code:

- `/checkin` shows where you left off: last time, what the agent did, open questions, the next step.
  If an earlier session saved a context, `/checkin` loads it into this session as its working memory.
- `/checkout` saves where you stopped. Claude first brings the board up to date, then writes a
  full context (seven sections, see below) and saves it. It prints a short hash.

Saved contexts work like git commits:

- Each `/checkout` gives a 7-character hash (`a1b2c3d`) and stores the full context together with the
  folder Claude Code was started in. Nothing is cut.
- A new session picks it up with `/checkin` (the ones this session does not have yet), or
  `/checkin a1b2c3d` for exactly that one.
- `sqr checkin --list` lists the saved contexts (hash, date, device, first sentence), newest first.
- From a shell: `sqr checkin a1b2c3d` prints it for you; `sqr checkin a1b2c3d --open` starts Claude Code
  in the project folder with `/checkin a1b2c3d` already typed. Without a hash it uses the newest.
- Each Claude Code session remembers which contexts it has loaded, so `/checkin` never loads one twice.
  `/clear` and a new session start fresh; resume and compact keep the list.
- Parallel sessions: when a session starts, it remembers the newest saved context (its base). The
  first `/checkin` loads the newest one (and stays quiet if the session has it already). Later
  `/checkin`s load every context saved after the base that the session does not have yet. Saving a
  context counts as loading everything up to it. A context saved by another session in the
  meantime is labelled "Saved in parallel by another session", so Claude merges it with its own
  context instead of replacing it.

The full context has exactly these headings: `## Context`, `## User`, `## Done`, `## In progress`,
`## Next`, `## Files`, `## Open questions`. `## Context` and `## Next` must not be empty. `## Next`
is one first action that starts with a task number, like `#12: ...`. After the context, `/checkin`
shows "Board since then": what changed on the board after it was saved.

The old `/handoff` and `/handoff-pull` commands are gone. `sqr install` (and `sqr update`) delete
them when they are the files sqr wrote; a copy you edited is kept as `handoff.md.sqr-old`.
`sqr handoff push --stdin | pull [id] | log` still work (`log` is `sqr checkin --list`) as hidden aliases.

Rules and agent orchestration are per project and are part of the brief every session starts with. Claude
adds and changes them itself when you ask; you see "by <agent>" in the Console, can verify, edit or
undo each change:

- `sqr library list` shows what applies to this project (`--all` lists your whole library);
  `sqr library show <n>` prints one (an orchestration with its diagram). Items an agent changed show
  `by <agent>, unverified` until you verify them in the Console.
- `sqr library add rule|orchestration --title "..." (--stdin | --file PATH) [--project <slug>]
  [--all-in-space] [--no-project]` creates one and applies it to this project (the linked folder by
  default). An orchestration prints the line to draw its diagram (`workflow` still works as an alias of
  `orchestration`).
- `sqr library edit <n> (--stdin | --file PATH) [--title "..."]` changes the text and/or title.
  `sqr propose edit-text <n>` is an alias that edits directly (`--why` is ignored).
- `sqr library use <n> [--project <slug>] [--all-in-space]` applies an existing one to a project.
- `sqr library diagram <n> [--text HASH]` saves the Mermaid diagram of an orchestration from stdin. The
  brief tells Claude to draw it at once, and again when it is missing or old. The server's reason
  is printed when it refuses a diagram, so Claude can fix it.
- `sqr library history [<n>]` lists the changes with ids; `sqr library undo <id>` undoes your own.
  `sqr space rules <name>` still edits a space's own rule (it applies to the space's projects).

An archived project: `sqr checkin` says so first (and where to restore it), then shows the usual
output. Saving contexts and task commands keep working, nothing is lost.

Task and goal numbers are per project (`#12`, "goal 3"). You and the agent only ever type
these numbers.

## Updating

```
sqr update
```

This reinstalls sqr from the latest `main` zip (`uv tool install --force --reinstall --refresh`, no git needed; `SQR_REF` picks another ref), then refreshes the Claude Code hooks and slash commands automatically (only if you had run `sqr install` before). There is no need to re-run `sqr install` after an update. If sqr was not installed with uv, it tells you to re-run the install script. On Windows a running `sqr.exe` cannot replace itself: if the update fails, run the PowerShell install line above.

## Commands

| Command | What it does |
| --- | --- |
| `login`, `logout` | Pair this machine with your account, or forget the stored credentials |
| `init` | Link the current folder to a project. Without a terminal (or with `-y`) it never prompts: `sqr init --space S --project slug --name "Name" -y`. Missing values get defaults (your only space, the folder name) and each default is printed. An existing `.sqr` is left alone unless `--force`. The top goal is set by you, not an agent (`sqr --as-me goal --edit`). |
| `update` | Reinstall sqr from the latest zip |
| `install`, `uninstall` | Add or remove the Claude Code hooks and slash commands |
| `checkin [hash] [--open]`, `checkout [note] [--stdin]` | The session loop (see above). `checkin` also shows question options (recommended one marked, answer command per option) and setup proposals |
| `context` | Print the brief that new sessions start with |
| `goal` | Show or edit the top goal |
| `goal` (alias `sub`) | Goals: `list`, `add`, `start`, `done`, `due <n> <date\|none>`, `reopen <n>`. A goal closes itself when its last open task is done; `reopen` undoes that |
| `board`, `task` | The task board, columns in this order: ideas, todo, decision, in_progress, issue, validation, done. `task add\|mv\|edit\|show\|verify` by number |
| `ask`, `answer` | `ask <n> "question" [--option A --option B [--option C]] [--recommend N]` parks a task in decision (2 or 3 options, one can be recommended). `answer <n> ["text"] [--option N]` answers it: an option, text, or both (your action: `--as-me`). `task show`, `board` and `checkin` list the options, mark the recommended one and give the answer command for each |
| `remind` | Reminders in this project: `remind "text" --at "2027-01-31 14:30"` (or `--at 2027-01-31`, 09:00; or `--at 14:30`, today, else tomorrow) or `--in 30m\|2h\|3d`; `remind list [--all]` (also plain `remind`), `remind done <n>`, `remind rm <n>` (`r3` works too). Times are your machine's local time |
| `propose`, `review` | Propose changes (`rewrite-goal`, `add-goal`, `activate-goal`, `complete-goal`, `set-deadline`, `edit-text`, `setup`); accept or reject them. `propose setup [--goal "..."] [--subgoal "..."] [--task "..."]...` records a first setup (top goal, one goal, up to 15 tasks) that one accept adds in full; `review` and `checkin` show it as a list |
| `library` | Rules and agent orchestration: `list [--all]`, `show <n>`, `add`, `edit <n>`, `use <n>`, `diagram <n>`, `history`, `undo <id>` |
| `space` | Spaces: areas of life with working-style rules |
| `undo` | Undo one task event |
| `feedback` | `feedback "text" [--type bug\|idea\|other] [--contact]` sends a note to the sqr owner (text `-` or none reads stdin). Meant for the agent to send for you |
| `web` | Open the web console on this project |

Run `sqr <command> --help` for details. Use `--as-me` (or `SQR_AS_ME=1`) for actions that only you, not the agent, may take.

Options worth knowing:

- `sqr task add "title" --goal 3` and `--goal "exam"` (`--sub` still works): attach to a goal by number or by title (default: the active one); `--no-goal` leaves it out.
- `sqr task add|edit --for agent|human|anyone`: who a task is for. The agent never starts a task marked for you.
- `sqr checkin -p <slug>` or a hash: `sqr checkin a1b2c3d`. In a linked folder a hex-looking argument is tried as a hash first, then as a project slug.
- `sqr checkout --retry` re-runs the latest failed background check-out.

### Hooks and PATH

Claude Code cuts one hook's output at 10 000 characters, so a long brief is split over four
SessionStart hooks (`session-start`, `session-start-2`, `-3`, `-4`), each printing its part (up to
9 500 UTF-16 units; each part says "part 2 of 3: all parts belong together"). A short brief is
printed whole by the first one. A brief that does not fit in four parts ends with a line telling
Claude to run `sqr context`. The hooks also run when the session is compacted, so the rules are
in front of Claude again. After an update, `sqr update` (or `sqr install`) adds the extra hooks;
`sqr uninstall` removes all of them.

`sqr install` writes the absolute path of `sqr` into the hooks, so they work when Claude Code was
started from a desktop app with a short `PATH`. At session start the hook also adds sqr's folder to
the session's `PATH` (through `CLAUDE_ENV_FILE`) so `sqr` works in Claude's shell. If you move or
reinstall sqr, run `sqr install` (or `sqr update`) to point the hooks at the new place.

## Configuration

Files live in `$XDG_CONFIG_HOME/sqr` (default `~/.config/sqr`):

- `config.toml`: settings (only needed for local development, see below).
- `credentials.toml` (mode 600): your login tokens.
- `server-api.json`: servers found new enough for this sqr, remembered for 10 minutes (saving a
  context always asks again). With an older server every command stops and changes nothing.
- `unsaved/` (mode 600): when a check-out could not be saved (older or unreachable server), its text is kept here, and the message gives the command to save it later.
- `claude-sessions/`: one small file per Claude Code session (which saved contexts it has loaded). Files older than 60 days are removed at check-out.

Environment variables:

| Variable | Purpose |
| --- | --- |
| `SQR_CONSOLE_URL` | Web console base URL (default: https://console.squirlabs.com) |
| `SQR_CLAUDE_BIN` | The `claude` binary used by `sqr checkout` |
| `SQR_CHECKOUT_MODEL` | Model used for the checkout summary |
| `SQR_HEADLESS` | Set to `1` to make all hooks do nothing |
| `SQR_CLAUDE_SESSION` | Claude Code session id, used when `CLAUDE_CODE_SESSION_ID` is not set |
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

The Console URL is `SQR_CONSOLE_URL`, else the profile's `console_url`, else derived: https://console.squirlabs.com for the `prod` profile or an API on api.squirlabs.com, http://localhost:5173 for everything else.

Checks:

```
uv run ruff check && uv run ruff format --check . && uv run pyright && uv run pytest
```

Tests run with a temporary `HOME` and never touch your real config or the real `claude`.
