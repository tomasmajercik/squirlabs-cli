"""Entry point: `sqr`. Global options, then the command modules register themselves."""

from typing import Annotated

import typer

from sqr import __version__
from sqr.commands import (
    board,
    checkin,
    feedback,
    goals,
    hub,
    integration,
    library,
    loop,
    overview,
    projects,
    proposals,
    questions,
    remind,
    setup,
    share,
    spaces,
    tasks,
    undo,
)
from sqr.state import state


def _version() -> str:
    # The source, not the package metadata: an editable install (`uv tool install -e`) keeps the
    # metadata of the day it was installed, so it would show an old version after a merge.
    return __version__


def _version_callback(value: bool) -> None:
    if value:
        typer.echo(f"sqr {_version()} (beta)")
        raise typer.Exit()


app = typer.Typer(
    name="sqr",
    help="Come back to unfinished work: goals, a board and session history.",
    no_args_is_help=False,
    add_completion=False,
    pretty_exceptions_enable=False,
)


@app.callback(invoke_without_command=True)
def main(
    ctx: typer.Context,
    as_me: Annotated[
        bool,
        typer.Option(
            "--as-me", help="Act as you (your user token, or the owner token in local mode)."
        ),
    ] = False,
    env: Annotated[
        str | None, typer.Option("--env", help="Use this env profile (default: the active one).")
    ] = None,
    version: Annotated[
        bool,
        typer.Option(
            "--version",
            "-V",
            callback=_version_callback,
            is_eager=True,
            help="Show the version and exit.",
        ),
    ] = False,
) -> None:
    state.as_me = as_me
    state.env = env
    if ctx.invoked_subcommand is None:
        overview.show_overview()


for _module in (
    setup,
    share,
    spaces,
    projects,  # project rm
    goals,
    tasks,
    questions,
    remind,
    board,
    undo,
    proposals,  # propose, review, web (worker B)
    checkin,  # checkin (worker B)
    integration,  # context, hook, install, uninstall (worker A)
    library,  # library list/show/diagram
    hub,  # hub search/show (read only, 0.3.0)
    loop,  # checkout, _checkout-worker, handoff (worker C)
    feedback,  # feedback (#98)
):
    _module.register(app)


if __name__ == "__main__":
    app()
