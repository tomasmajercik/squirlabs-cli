"""`sqr context`, `sqr hook <name>`, `sqr install`, `sqr uninstall`. Owned by worker A."""

import json
import sys
from pathlib import Path
from typing import Annotated

import typer
from rich.markup import escape

from sqr import agent_id, agents, api, install, localtime, paths
from sqr.agents.base import Adapter, Detection, InstallError, Result
from sqr.project import resolve_slug
from sqr.ui import console, err_console, fail, ok

SLUG_HELP = "Project slug (default: the one in .sqr)."


def _tilde(path: object) -> str:
    return str(path).replace(str(Path.home()), "~", 1)


def context(
    slug: Annotated[str | None, typer.Argument(help=SLUG_HELP)] = None,
    project: Annotated[str | None, typer.Option("-p", "--project", help=SLUG_HELP)] = None,
) -> None:
    """Print the agent brief for a project (Markdown)."""
    target = resolve_slug(slug or project)
    # The local date decides "overdue"; the offset says which day the saved contexts belong to.
    brief = api.client().get_text(f"/projects/{target}/context", **localtime.context_params())
    sys.stdout.write(brief if brief.endswith("\n") else brief + "\n")
    try:
        cache = paths.cache_dir() / f"{target}.md"
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_text(brief, encoding="utf-8")
    except OSError:
        pass


def hook(
    name: Annotated[str, typer.Argument()] = "",
    agent: Annotated[str, typer.Option("--agent", help="Which agent runs the hook.")] = "claude",
) -> None:
    """Internal: run an agent hook (reads the hook JSON from stdin)."""
    from sqr.hooks import run_hook

    raise typer.Exit(run_hook(name, agent))


def _report_old_commands(result: Result) -> None:
    for path in result.removed:
        if path.stem in install.OLD_COMMAND_NAMES:
            ok(f"Removed the old /{path.stem} command ({escape(_tilde(path))}).", soft_wrap=True)
    for old, new in result.renamed:
        console.print(
            f"[yellow]![/yellow] /{old.stem} was edited, so it was kept as {escape(_tilde(new))}. "
            "The command is gone; use "
            f"{agent_id.command('checkout')} and {agent_id.command('checkin')}.",
            soft_wrap=True,
        )


def _split(values: list[str]) -> list[str]:
    return [p.strip().lower() for v in values for p in v.replace(" ", ",").split(",") if p.strip()]


def _parse_choice(text: str, adapters: list[Adapter]) -> list[Adapter]:
    """`1,3`, names (`codex`, `gemini cli`) or `all`. Raises ValueError for anything else."""
    chosen: list[Adapter] = []
    for part in [p.strip().lower() for p in text.replace(";", ",").split(",") if p.strip()]:
        if part == "all":
            return list(adapters)
        found = None
        if part.isdigit() and 1 <= int(part) <= len(adapters):
            found = adapters[int(part) - 1]
        else:
            found = next(
                (
                    a
                    for a in adapters
                    if part in (a.kind, a.label.lower(), a.label.lower().split()[0])
                ),
                None,
            )
        if found is None:
            raise ValueError(part)
        if found not in chosen:
            chosen.append(found)
    return chosen


def _by_name(names: list[str], adapters: list[Adapter]) -> list[Adapter]:
    out: list[Adapter] = []
    for n in names:
        found = next((a for a in adapters if n in (a.kind, a.label.lower())), None)
        if found is None:
            fail(
                f"Unknown agent '{n}'.",
                "Use: " + ", ".join(a.kind for a in adapters) + ".",
            )
        if found not in out:
            out.append(found)
    return out


def _show_detection(adapters: list[Adapter], found: dict[str, Detection]) -> None:
    console.print("Agents on this machine:")
    for i, a in enumerate(adapters, 1):
        d = found[a.kind]
        state = f"found ({escape(d.where)})" if d.found else "[dim]not found[/dim]"
        console.print(f"  {i}. {a.label:<12} {state}", soft_wrap=True)


def _choose(
    adapters: list[Adapter],
    found: dict[str, Detection],
    agent_opt: list[str],
    all_flag: bool,
    yes: bool,
) -> list[Adapter]:
    from sqr import agent_id
    from sqr.commands import setup

    seen = [a for a in adapters if found[a.kind].found]
    if agent_opt:
        chosen = _by_name(_split(agent_opt), adapters)
        for a in chosen:
            if not found[a.kind].found:
                console.print(f"[dim]{a.label} was not found here; setting it up anyway.[/dim]")
        return chosen
    if all_flag or yes:
        return seen or adapters[:1]
    if setup._stdin_is_tty():  # noqa: SLF001
        while True:
            names = ", ".join(a.label for a in seen) or "none found"
            text = str(
                typer.prompt(
                    f"Set up sqr for which agents? Press Enter for all found ({names}), "
                    "or type numbers like 1,3 or names",
                    default="",
                    show_default=False,
                )
            )
            if text.strip().lower() in ("", "all found", "found"):
                return seen or adapters[:1]
            try:
                chosen = _parse_choice(text, adapters)
            except ValueError as e:
                console.print(f"[yellow]![/yellow] I don't know '{escape(str(e))}'.")
                continue
            if chosen:
                return chosen
    # Not a terminal (an agent runs this): the calling agent, else Claude Code, else all found.
    caller = agent_id.detect()
    pick = next((a for a in seen if a.kind == caller), None)
    if pick is None:
        pick = next((a for a in seen if a.kind == "claude"), None)
    chosen = [pick] if pick else (seen or adapters[:1])
    for other in (a for a in seen if a not in chosen and not a.is_installed()):
        console.print(
            f"[dim]{other.label} is here too. Add it with: sqr install --agent {other.kind}[/dim]",
            soft_wrap=True,
        )
    return chosen


def _report_install(adapter: Adapter, result: Result, multi: bool) -> None:
    if multi:
        console.print(f"[bold]{adapter.label}[/bold]")
    if result.backup:
        console.print(
            f"[dim]Backed up settings to {escape(_tilde(result.backup))}[/dim]", soft_wrap=True
        )
    if result.changed:
        ok(f"Hooks tucked into {escape(_tilde(adapter.hooks_path()))}.", soft_wrap=True)
    else:
        ok("Hooks were already in place.")
    for path in result.written:
        what = "Skill" if path.name == "SKILL.md" else "Slash command"
        ok(f"{what} stashed: {escape(_tilde(path))}", soft_wrap=True)
    for path in result.rules:
        ok(f"Instructions for the agent added to {escape(_tilde(path))}", soft_wrap=True)
    _report_old_commands(result)
    for path in result.skipped:
        console.print(
            f"[yellow]![/yellow] Left {escape(_tilde(path))} alone: it is not managed by sqr.",
            soft_wrap=True,
        )


def _fail_line(message: str) -> None:
    err_console.print(f"[red]✗[/red] {escape(message)}", soft_wrap=True)


def _print_todo(notes: list[tuple[Adapter, list[str]]]) -> None:
    notes = [(a, n) for a, n in notes if n]
    if not notes:
        return
    console.print()
    console.print("[bold]Still to do:[/bold]")
    for adapter, lines in notes:
        console.print(f"  {adapter.label}")
        for line in lines:
            first, *rest = line.split("\n")
            console.print(f"    - {escape(first)}", soft_wrap=True)
            for extra in rest:
                console.print(f"        {escape(extra)}", soft_wrap=True)


def _codex_network(adapter: Adapter, refresh: bool, quiet: bool = False) -> list[str]:
    """Codex only: the network profile in its config.toml (asked once; never on --refresh)."""
    from sqr.agents.codex import CodexAdapter
    from sqr.commands import setup

    if not isinstance(adapter, CodexAdapter):
        return []
    if refresh:
        st = adapter.network_status()
        if st.kind == "missing":
            return ["Codex shell commands can't reach sqr yet: run `sqr install --agent codex`."]
        return []

    def ask(question: str) -> bool:
        return bool(typer.confirm(question, default=True))

    interactive = setup._stdin_is_tty()  # noqa: SLF001
    if quiet and not interactive and adapter.network_status().kind == "missing":
        return []  # nothing changed and nobody to ask: the earlier run already said it
    message, notes = adapter.network_setup(ask if interactive else None)
    if message:
        ok(escape(message), soft_wrap=True)
    return notes


def _announce(kind: str) -> None:
    """Best effort: one authenticated call as this agent, so the server lists it on this device.
    Short timeout, no output, never raises."""
    try:
        import httpx

        from sqr import config
        from sqr.state import state

        prof = config.get_profile(state.env)
        if not prof.agent_token:
            return
        client = api.Api(prof.api_url, prof.agent_token, as_me=False)
        client.agent = kind
        httpx.get(f"{prof.api_url}/auth/me", headers=client._headers(), timeout=2.0)  # noqa: SLF001
    except Exception:  # noqa: BLE001 - never breaks an install
        return


def _refresh(adapters: list[Adapter]) -> None:
    todo: list[tuple[Adapter, list[str]]] = []
    failed = False
    done = 0
    for adapter in adapters:
        if not adapter.is_installed():
            continue
        done += 1
        try:
            res = adapter.install()
        except InstallError as e:
            _fail_line(f"{adapter.label}: {e}")
            failed = True
            continue
        if res.anything:
            ok(f"{adapter.label}: hooks, commands and instructions updated.")
            _report_old_commands(res)
            todo.append((adapter, adapter.refresh_notes(res) + _codex_network(adapter, True)))
        else:
            ok(f"{adapter.label}: everything is up to date.")
            todo.append((adapter, _codex_network(adapter, True)))
    if not done:
        sys.stderr.write("sqr is not set up for any agent; nothing to refresh.\n")
    _print_todo(todo)
    if failed:
        raise typer.Exit(1)


def install_cmd(
    print_only: Annotated[
        bool,
        typer.Option("--print", help="Print the hooks JSON that would be merged; change nothing."),
    ] = False,
    refresh: Annotated[
        bool,
        typer.Option(
            "--refresh",
            help="Update hooks and commands of the agents already set up (used by update).",
        ),
    ] = False,
    agent: Annotated[
        list[str] | None,
        typer.Option(
            "--agent",
            help="Agents to set up: claude, codex, gemini, copilot (comma separated; also ones "
            "that were not found).",
        ),
    ] = None,
    all_found: Annotated[
        bool, typer.Option("--all", help="Set up every agent that was found.")
    ] = False,
    yes: Annotated[
        bool, typer.Option("--yes", "-y", help="Don't ask: set up every agent that was found.")
    ] = False,
) -> None:
    """Add sqr's hooks, slash commands and instructions to your coding agents (Claude Code, Codex,
    Gemini CLI, Copilot CLI)."""
    adapters = agents.all_adapters()
    if print_only:
        chosen = _by_name(_split(agent or ["claude"]), adapters)
        for a in chosen:
            sys.stdout.write(json.dumps(a.hook_fragment(), indent=2) + "\n")
        return
    if refresh:
        _refresh(_by_name(_split(agent), adapters) if agent else adapters)
        return
    found = {a.kind: a.detect() for a in adapters}
    if not agent:
        _show_detection(adapters, found)
    chosen = _choose(adapters, found, agent or [], all_found, yes)
    multi = len(chosen) > 1
    todo: list[tuple[Adapter, list[str]]] = []
    failed = False
    for adapter in chosen:
        try:
            result = adapter.install()
        except InstallError as e:
            _fail_line(f"{adapter.label}: {e}" if multi else str(e))
            failed = True
            continue
        _report_install(adapter, result, multi)
        notes = adapter.trust_notes(result)
        notes += _codex_network(adapter, False, quiet=not result.anything)
        todo.append((adapter, notes))
        _announce(adapter.kind)
    _print_todo(todo)
    if failed:
        raise typer.Exit(1)


def uninstall_cmd(
    agent: Annotated[
        list[str] | None,
        typer.Option("--agent", help="Agents to remove sqr from (default: all that are set up)."),
    ] = None,
) -> None:
    """Remove exactly what `sqr install` added."""
    adapters = agents.all_adapters()
    chosen = (
        _by_name(_split(agent), adapters)
        if agent
        else [a for a in adapters if a.is_installed()] or adapters[:1]
    )
    multi = len(chosen) > 1
    anything = False
    failed = False
    for adapter in chosen:
        try:
            result = adapter.uninstall()
        except InstallError as e:
            _fail_line(f"{adapter.label}: {e}" if multi else str(e))
            failed = True
            continue
        if multi and result.anything:
            console.print(f"[bold]{adapter.label}[/bold]")
        if result.backup:
            console.print(
                f"[dim]Backed up settings to {escape(_tilde(result.backup))}[/dim]", soft_wrap=True
            )
        if result.anything:
            anything = True
            if result.changed:
                ok(f"Hooks removed from {escape(_tilde(adapter.hooks_path()))}.", soft_wrap=True)
            for path in result.removed:
                if path.stem not in install.OLD_COMMAND_NAMES:
                    ok(f"Removed {escape(_tilde(path))}", soft_wrap=True)
            for path in result.config_removed:
                ok(f"Network profile removed from {escape(_tilde(path))}", soft_wrap=True)
            for path in result.rules_removed:
                ok(
                    f"Instructions for the agent removed from {escape(_tilde(path))}",
                    soft_wrap=True,
                )
            _report_old_commands(result)
        for path in result.skipped:
            console.print(
                f"[yellow]![/yellow] Kept {escape(_tilde(path))}: it was edited since sqr wrote "
                "it, or it is not managed by sqr.",
                soft_wrap=True,
            )
    if anything:
        ok("Acorns returned. sqr hooks, slash commands and instructions removed.")
    elif not failed:
        ok("Nothing to remove.")
    if failed:
        raise typer.Exit(1)


def agents_md_cmd(
    remove: Annotated[
        bool, typer.Option("--remove", help="Take the sqr block out of AGENTS.md.")
    ] = False,
) -> None:
    """Add (or refresh, or with --remove take out) the sqr block in this project's AGENTS.md."""
    from sqr.agents import projectmd
    from sqr.project import project_root

    root = project_root()
    if root is None:
        fail("No project linked to this folder.", "Run `sqr init` here first.")
    target = root / projectmd.FILE_NAME
    if remove:
        if projectmd.remove(root):
            ok(f"Removed the sqr block from {escape(_tilde(target))}.", soft_wrap=True)
        else:
            ok("Nothing to remove.")
        return
    if projectmd.add(root):
        ok(f"sqr instructions written to {escape(_tilde(target))}.", soft_wrap=True)
    else:
        ok("AGENTS.md is already up to date.")


def register(app: typer.Typer) -> None:
    """Add this module's commands to the top-level app."""
    app.command("context")(context)
    app.command("hook", hidden=True)(hook)
    app.command("install")(install_cmd)
    app.command("uninstall")(uninstall_cmd)
    app.command("agents-md")(agents_md_cmd)
