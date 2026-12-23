"""Console entry point. `sqr hook <name>` takes a fast path that skips Typer and Rich, so hooks
start quickly and can never print a traceback. Everything else goes to the Typer app."""

import sys


def _utf8_streams() -> None:
    """Windows consoles and pipes default to a legacy code page (cp1252, cp852...): the brief and
    the hook payload are UTF-8 and would raise UnicodeEncodeError or turn into mojibake."""
    for stream, errors in (
        (sys.stdin, "replace"),
        (sys.stdout, "replace"),
        (sys.stderr, "replace"),
    ):
        try:
            if (getattr(stream, "encoding", "") or "").lower().replace("-", "") != "utf8":
                stream.reconfigure(encoding="utf-8", errors=errors)  # type: ignore[union-attr]
        except Exception:  # noqa: BLE001, S110 - a stream that cannot be changed stays as it is
            pass


def run() -> None:
    _utf8_streams()
    argv = sys.argv[1:]
    if len(argv) >= 1 and argv[0] == "hook":
        try:
            from sqr.hooks import run_hook

            agent = "claude"  # hooks written before 0.2.3 have no --agent
            if "--agent" in argv[2:]:
                i = argv.index("--agent", 2)
                agent = argv[i + 1] if i + 1 < len(argv) else ""
            code = run_hook(argv[1] if len(argv) > 1 else "", agent)
        except BaseException:  # hooks must never break an agent session
            code = 0
        sys.exit(code)
    from sqr import activity
    from sqr.main import app

    activity.run_app(app, argv)
