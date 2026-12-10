"""Entry point: `sqr`. Global options, then the command modules register themselves."""

from importlib import metadata
from typing import Annotated

import typer

from sqr.commands import (
    board,
    checkin,
    goals,
    integration,
    loop,
    overview,
    proposals,
    questions,
    setup,
    spaces,
    tasks,
    undo,
)
from sqr.state import state


def _version() -> str:
    try:
        return metadata.version("sqr")
    except metadata.PackageNotFoundError:
        return "unknown"


def _version_callback(value: bool) -> None:
    if value:
        typer.echo(f"sqr {_version()}")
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
    spaces,
    goals,
    tasks,
    questions,
    board,
    undo,
    proposals,  # propose, review, web (worker B)
    checkin,  # checkin (worker B)
    integration,  # context, hook, install, uninstall (worker A)
    loop,  # checkout, _checkout-worker, handoff (worker C)
):
    _module.register(app)


if __name__ == "__main__":
    app()
