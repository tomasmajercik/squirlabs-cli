"""Console output helpers. Confirmations may be squirrel-flavoured; data never is."""

import os
import shlex
import subprocess
import tempfile
from pathlib import Path
from typing import NoReturn

import typer
from rich.console import Console
from rich.text import Text

from sqr import config
from sqr.constants import SQUIRREL
from sqr.state import state

console = Console(highlight=False)
err_console = Console(stderr=True, highlight=False)


def fail(message: str, hint: str | None = None) -> NoReturn:
    """Print an error to stderr and exit 1."""
    err_console.print(f"[red]✗[/red] {message}")
    if hint:
        err_console.print(f"  [dim]{hint}[/dim]")
    raise typer.Exit(1)


def ok(message: str, *, soft_wrap: bool = False) -> None:
    """A confirmation line, e.g. ok("Stashed. Task #12 is in todo.").

    `soft_wrap=True` keeps paths, URLs and commands in one piece (the terminal wraps instead).
    """
    console.print(f"[green]✓[/green] {message}", soft_wrap=soft_wrap)


def env_pill() -> Text | None:
    """`LOCAL` (or the env name) whenever the active env is not prod. None for prod."""
    name = config.active_env_name(state.env)
    if name == "prod":
        return None
    return Text(f" {name.upper()} ", style="bold black on yellow")


def header(title: str) -> None:
    """First line of a screen: squirrel, title and the env pill."""
    line = Text(f"{SQUIRREL} {title}", style="bold")
    pill = env_pill()
    if pill is not None:
        line.append("  ")
        line.append(pill)
    console.print(line)
    console.print()


def edit_text(initial: str, suffix: str = ".md") -> str | None:
    """Open $VISUAL / $EDITOR (default vi) on `initial`. Returns the new text, None if unchanged."""
    editor = (
        os.environ.get("VISUAL")
        or os.environ.get("EDITOR")
        or ("notepad" if os.name == "nt" else "vi")
    )
    with tempfile.NamedTemporaryFile("w", suffix=suffix, delete=False, encoding="utf-8") as f:
        f.write(initial)
        path = Path(f.name)
    try:
        result = subprocess.run(
            [*shlex.split(editor, posix=os.name != "nt"), str(path)], check=False
        )
        if result.returncode != 0:
            fail(f"The editor exited with code {result.returncode}. Nothing saved.")
        text = path.read_text(encoding="utf-8")
    finally:
        path.unlink(missing_ok=True)
    return None if text == initial else text
