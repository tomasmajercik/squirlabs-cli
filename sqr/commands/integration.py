"""`sqr context`, `sqr hook <name>`, `sqr install`, `sqr uninstall`. Owned by worker A."""

import json
import sys
from pathlib import Path
from typing import Annotated

import typer
from rich.markup import escape

from sqr import api, install, localtime, paths
from sqr.project import resolve_slug
from sqr.ui import console, fail, ok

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


def hook(name: Annotated[str, typer.Argument()] = "") -> None:
    """Internal: run a Claude Code hook (reads the hook JSON from stdin)."""
    from sqr.hooks import run_hook

    raise typer.Exit(run_hook(name))


def _report_old_commands(result: install.Result) -> None:
    for path in result.removed:
        if path.stem in install.OLD_COMMAND_NAMES:
            ok(f"Removed the old /{path.stem} command ({escape(_tilde(path))}).", soft_wrap=True)
    for old, new in result.renamed:
        console.print(
            f"[yellow]![/yellow] /{old.stem} was edited, so it was kept as {escape(_tilde(new))}. "
            "The command is gone; use /checkout and /checkin.",
            soft_wrap=True,
        )


def install_cmd(
    print_only: Annotated[
        bool,
        typer.Option("--print", help="Print the hooks JSON that would be merged; change nothing."),
    ] = False,
    refresh: Annotated[
        bool,
        typer.Option(
            "--refresh",
            help="Update hooks and commands only if already installed (used by update).",
        ),
    ] = False,
) -> None:
    """Add sqr's hooks to ~/.claude/settings.json and its slash commands to ~/.claude/commands."""
    if refresh:
        try:
            res = install.refresh()
        except install.InstallError as e:
            fail(str(e))
        if res is None:
            sys.stderr.write("sqr is not installed in Claude Code; nothing to refresh.\n")
        elif res.changed or res.written or res.removed or res.renamed:
            ok("Hooks and slash commands updated.")
            _report_old_commands(res)
        else:
            ok("Hooks and slash commands are up to date.")
        return
    if print_only:
        sys.stdout.write(json.dumps(install.hook_fragment(), indent=2) + "\n")
        return
    try:
        result = install.install()
    except install.InstallError as e:
        fail(str(e))
    if result.backup:
        console.print(
            f"[dim]Backed up settings to {escape(_tilde(result.backup))}[/dim]", soft_wrap=True
        )
    if result.changed:
        ok(f"Hooks tucked into {escape(_tilde(install.settings_path()))}.", soft_wrap=True)
    else:
        ok("Hooks were already in place.")
    for path in result.written:
        ok(f"Slash command stashed: {escape(_tilde(path))}", soft_wrap=True)
    _report_old_commands(result)
    for path in result.skipped:
        console.print(
            f"[yellow]![/yellow] Left {escape(_tilde(path))} alone: it is not managed by sqr.",
            soft_wrap=True,
        )


def uninstall_cmd() -> None:
    """Remove exactly what `sqr install` added."""
    try:
        result = install.uninstall()
    except install.InstallError as e:
        fail(str(e))
    if result.backup:
        console.print(
            f"[dim]Backed up settings to {escape(_tilde(result.backup))}[/dim]", soft_wrap=True
        )
    if result.changed or result.removed or result.renamed:
        ok("Acorns returned. sqr hooks and slash commands removed.")
        _report_old_commands(result)
    else:
        ok("Nothing to remove.")
    for path in result.skipped:
        console.print(
            f"[yellow]![/yellow] Kept {escape(_tilde(path))}: it was edited since sqr wrote it.",
            soft_wrap=True,
        )


def register(app: typer.Typer) -> None:
    """Add this module's commands to the top-level app."""
    app.command("context")(context)
    app.command("hook", hidden=True)(hook)
    app.command("install")(install_cmd)
    app.command("uninstall")(uninstall_cmd)
