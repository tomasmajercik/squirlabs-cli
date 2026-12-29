"""The texts sqr writes for the agents, all made from one source: the Claude Code command
templates in sqr/templates/commands (kept byte for byte for Claude). Skills, Gemini's TOML and the
rules blocks are derived here."""

from importlib import resources

from sqr.agents.base import LABELS, command_name

MARKER = "<!-- sqr:managed -->"
TOML_MARKER = "# sqr:managed"
COMMAND_NAMES = ("checkin", "checkout")

CHECKIN_DESCRIPTION = "Check in on this project with sqr (last time, questions, next step)"
CHECKOUT_DESCRIPTION = (
    "Check out of this project with sqr, saving where we stopped (only when the user asks)"
)


def template(name: str) -> str:
    return (resources.files("sqr") / "templates" / "commands" / f"{name}.md").read_text(
        encoding="utf-8"
    )


def _body(name: str) -> str:
    """The template without its front matter and marker line."""
    text = template(name)
    return text.split(MARKER + "\n", 1)[1]


def _checkin_rest() -> str:
    """The check-in walk-through: everything from 'A saved context ...' on."""
    body = _body("checkin")
    return body[body.index("A saved context in the output") :]


def _checkout_rest(note: str) -> str:
    """The check-out steps, with the place that names the user's note rewritten."""
    body = _body("checkout")
    return body.replace("$ARGUMENTS (empty = none)", note)


def skill_text(name: str) -> str:
    """SKILL.md for Codex and Copilot CLI: they have no pre-run line, the agent runs the command."""
    if name == "checkin":
        head = (
            "Run `sqr checkin --md` in the shell, adding the hash if I typed one after the "
            "command (for example `sqr checkin --md a1b2c3d`). Read the whole output; it is the "
            "current check-in for this project.\n\n"
            "If it is an error, say so in one line and stop.\n\n"
        )
        return _skill("checkin", CHECKIN_DESCRIPTION, head + _checkin_rest())
    note = "the text I typed after the command (empty = none)"
    description = CHECKOUT_DESCRIPTION.replace(" (only when the user asks)", "")
    return _skill("checkout", description, _checkout_rest(note))


def _skill(name: str, description: str, body: str) -> str:
    description += ". Use it only when the user types the command; never start it on your own"
    return (
        f"---\nname: {name}\ndescription: {description}\ndisable-model-invocation: true\n---\n"
        f"{MARKER}\n{body}"
    )


def _toml_string(text: str) -> str:
    """A TOML multi-line string that holds `text` as it is."""
    if "'''" not in text:
        return "'''\n" + text + "'''"
    escaped = text.replace("\\", "\\\\").replace('"""', '\\"\\"\\"')
    return '"""\n' + escaped + '"""'


def gemini_command_text(name: str) -> str:
    if name == "checkin":
        head = (
            "!{sqr checkin --md {{args}}}\n\n"
            "The output above is the current check-in for this project. If it is empty or an "
            "error, run `sqr checkin --md {{args}}` in the shell and use that output.\n\n"
        )
        prompt = head + _checkin_rest()
        description = CHECKIN_DESCRIPTION
    else:
        prompt = _checkout_rest("{{args}} (empty = none)")
        description = CHECKOUT_DESCRIPTION
    return (
        f"{TOML_MARKER}\ndescription = {_toml_basic(description)}\n"
        f"prompt = {_toml_string(prompt)}\n"
    )


def _toml_basic(text: str) -> str:
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'


# --- Rules blocks --------------------------------------------------------------------------------


def _spelling(kind: str) -> tuple[str, str]:
    """(check-in command, check-out command) as the user types them in this agent."""
    return command_name(kind, "checkin"), command_name(kind, "checkout")


def global_block(kind: str) -> str:
    """The block in the agent's own global rules file (about 12 lines)."""
    checkin, checkout = _spelling(kind)
    return (
        "## sqr (project memory)\n"
        "\n"
        "- In a folder linked to sqr (a `.sqr` file here or in a parent folder) you get a project "
        "brief at session start. If you did not, run `sqr context`.\n"
        "- Follow the rules and agent orchestration in that brief.\n"
        "- Keep the board live while you work: `sqr task add|mv|show ...`, `sqr board`.\n"
        f"- At the end of the work the user runs `{checkout}` (and `{checkin}` when they come "
        "back). Do not save a context unless they ask.\n"
        '- Never wait for the user: ask with `sqr ask <task number> "question"` and carry on '
        "with something else.\n"
        "- History records who did what as `<agent>@<device>`.\n"
    )


def project_block() -> str:
    """The block in a project's AGENTS.md (read by Codex, Gemini CLI and Copilot CLI)."""
    return (
        "## sqr (project memory)\n"
        "\n"
        "This folder is linked to sqr (see `.sqr`). You get a project brief at session start; if "
        "you did not, run `sqr context`.\n"
        "\n"
        "- Follow the rules and agent orchestration in the brief.\n"
        "- Keep the board live: `sqr task add|mv|show ...`, `sqr board`.\n"
        "- Check in with `/checkin` (in Codex: `$checkin`); the user checks out with `/checkout` "
        "(in Codex: `$checkout`).\n"
        '- Never wait for the user: ask with `sqr ask <task number> "question"` and carry on.\n'
    )


def label(kind: str) -> str:
    return LABELS.get(kind, kind)
