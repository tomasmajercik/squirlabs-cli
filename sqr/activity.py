"""Usage and error reporting for the owner's stats page (#97, contract v020/R3-97-CONTRACT.md).

What is recorded: one line per `sqr` command (`cmd:task.mv`, never the arguments), and a line for a
failed hook (`hook:session-start`). Lines go to `$XDG_CONFIG_HOME/sqr/activity.jsonl` (capped at
500 lines). A normal command (never a hook) sends the lines to `POST /activity` at its end when
there are 20 or when the last send was over 10 minutes ago, with a 1.5 s timeout. Hooks never make
a network call for this. Nothing happens with SQR_HEADLESS=1. Every error here is swallowed:
reporting never changes a command's output or exit code.

Keep imports light: this module is used by the hooks.
"""

import json
import os
import platform
import sys
import time
from datetime import UTC, datetime
from typing import Any

from sqr import __version__, agent_id, paths

MAX_LINES = 500
TRIM_CHECK_BYTES = 40_000
FLUSH_LINES = 20
FLUSH_EVERY_SECONDS = 600
RETRY_AFTER_FAILURE_SECONDS = 60
FLUSH_TIMEOUT = 1.5
SEND_MAX = 100  # the server takes at most 100 items per request


def enabled() -> bool:
    return os.environ.get("SQR_HEADLESS") != "1"


def _is_wsl() -> bool:
    """Linux inside Windows (WSL): the kernel release or /proc/version says "microsoft"."""
    try:
        if "microsoft" in platform.release().lower():
            return True
        with open("/proc/version", encoding="utf-8", errors="ignore") as f:
            return "microsoft" in f.read(4096).lower()
    except Exception:
        return False


def os_name() -> str:
    p = sys.platform
    if p.startswith("darwin"):
        return "darwin"
    if p.startswith("linux"):
        return "wsl" if _is_wsl() else "linux"
    if p.startswith(("win", "cygwin", "msys")):
        return "windows"
    return "other"


def client_header() -> str:
    """Value of X-Sqr-Client."""
    return f"cli/{__version__} {os_name()}"


def activity_path() -> Any:
    return paths.sqr_dir() / "activity.jsonl"


def _state_path() -> Any:
    return paths.sqr_dir() / "activity-state.json"


def _error_code(value: object) -> str | None:
    """A short safe code: an exit code like `exit1`, an exception class name, an HTTP status."""
    if value is None:
        return None
    text = str(value)
    clean = "".join(c for c in text if c.isalnum() or c in "_.:-")[:40]
    return clean or None


def record(source: str, action: str, ok: bool, error_code: object = None) -> None:
    """Append one line. Cheap (one small write), never raises, nothing with SQR_HEADLESS=1."""
    try:
        if not enabled():
            return
        line = {
            "at": datetime.now(UTC).isoformat(timespec="seconds"),
            "source": source,
            "action": action,
            "ok": bool(ok),
            "error_code": _error_code(error_code),
            "client_version": __version__,
            "os": os_name(),
        }
        path = activity_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND | paths.O_BINARY, 0o600)
        try:
            os.write(fd, (json.dumps(line, separators=(",", ":")) + "\n").encode("utf-8"))
        finally:
            os.close(fd)
        if path.stat().st_size > TRIM_CHECK_BYTES:
            _trim(path)
    except Exception:  # noqa: BLE001, S110 - reporting must never break anything
        pass


def _trim(path: Any) -> None:
    lines = path.read_text(encoding="utf-8").splitlines()
    if len(lines) > MAX_LINES:
        _write_lines(path, lines[-MAX_LINES:])


def _write_lines(path: Any, lines: list[str]) -> None:
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | paths.O_BINARY, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write("".join(line + "\n" for line in lines))
    paths.replace_file(tmp, path)


def command_path(argv: list[str], group: Any) -> str:
    """`task mv 3 done` -> `task.mv`. Only names of known commands, never an argument.
    `group` is the click Group of the app."""
    names: list[str] = []
    cmd = group
    skip = False
    for tok in argv:
        if skip:
            skip = False
            continue
        if tok == "--env":
            skip = True
            continue
        if tok.startswith("-"):
            if tok in ("--version", "-V"):
                return "version"
            if tok in ("--help", "-h"):
                return ".".join([*names, "help"])
            continue
        sub = getattr(cmd, "commands", {}).get(tok)
        if sub is None:
            if not names:
                return "unknown"  # a typo is not a use of the overview
            break
        names.append(tok)
        cmd = sub
    return ".".join(names) or "overview"


def _exit_result(code: object) -> tuple[bool, str | None]:
    if code is None or code == 0:
        return True, None
    if isinstance(code, int):
        return False, f"exit{code}"
    return False, "exit1"  # a message string: exit code 1


def run_app(app: Any, argv: list[str]) -> None:
    """Run the Typer `app` like `app()` does, record the command, flush when due. Output, exit
    code and exceptions are exactly those of `app()`."""
    name: str | None = None
    try:
        if enabled():
            import typer.main

            name = command_path(argv, typer.main.get_command(app))
            if name.startswith("_") or name.split(".")[0].startswith("_"):
                name = None  # internal workers
    except Exception:  # noqa: BLE001
        name = None
    ok, code = True, None
    try:
        app()
    except SystemExit as e:
        ok, code = _exit_result(e.code)
        raise
    except BaseException as e:
        ok, code = False, type(e).__name__
        raise
    finally:
        try:
            if name is not None:
                record("cli", f"cmd:{name}", ok, code)
                flush_if_due()
        except BaseException:  # noqa: BLE001, S110
            pass


def _load_state() -> dict[str, Any]:
    return paths.read_json(_state_path())


def flush_if_due(now: float | None = None) -> bool:
    """Send queued lines when due. True when something was sent. Never raises."""
    try:
        if not enabled():
            return False
        now = time.time() if now is None else now
        path = activity_path()
        lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
        if not lines:
            return False
        st = _load_state()
        last_flush = float(st.get("last_flush", 0) or 0)
        last_attempt = float(st.get("last_attempt", 0) or 0)
        if now - last_attempt < RETRY_AFTER_FAILURE_SECONDS:
            return False
        if len(lines) < FLUSH_LINES and now - last_flush < FLUSH_EVERY_SECONDS:
            return False
        return _send(lines[:SEND_MAX], now)
    except Exception:  # noqa: BLE001
        return False


def _send(lines: list[str], now: float) -> bool:
    from sqr import config
    from sqr.constants import API_LEVEL
    from sqr.state import state

    events = []
    for line in lines:
        try:
            item = json.loads(line)
        except ValueError:
            continue
        if isinstance(item, dict):
            events.append(item)
    prof = config.get_profile(state.env)
    token = prof.agent_token or prof.me_token
    if not token:
        return False
    # Mark the attempt first: a crash or a slow server must not make every command retry.
    paths.write_json(_state_path(), {**_load_state(), "last_attempt": now})
    import httpx

    try:
        resp = httpx.post(
            f"{prof.api_url}/activity",
            json={"events": events},
            headers={
                "Authorization": f"Bearer {token}",
                "X-Sqr-Api": str(API_LEVEL),
                "X-Sqr-Client": client_header(),
                "X-Sqr-Agent": agent_id.header_kind(),
            },
            timeout=httpx.Timeout(FLUSH_TIMEOUT),
        )
    except Exception:  # noqa: BLE001
        return False
    if resp.status_code != 200:
        return False
    # Drop what was sent; lines added meanwhile stay.
    path = activity_path()
    rest = path.read_text(encoding="utf-8").splitlines()[len(lines) :]
    _write_lines(path, rest)
    paths.write_json(_state_path(), {"last_flush": now, "last_attempt": now})
    return True
