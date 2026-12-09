"""Console entry point. `sqr hook <name>` takes a fast path that skips Typer and Rich, so hooks
start quickly and can never print a traceback. Everything else goes to the Typer app."""

import sys


def run() -> None:
    argv = sys.argv[1:]
    if len(argv) >= 1 and argv[0] == "hook":
        try:
            from sqr.hooks import run_hook

            code = run_hook(argv[1] if len(argv) > 1 else "")
        except BaseException:  # hooks must never break a Claude Code session
            code = 0
        sys.exit(code)
    from sqr.main import app

    app()
