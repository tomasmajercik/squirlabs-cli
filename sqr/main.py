"""Entry point: `sqr`. Global options, then the command modules register themselves."""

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
