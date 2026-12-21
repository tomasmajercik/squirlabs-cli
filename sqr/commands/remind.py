"""`sqr remind`: reminders for a project. Times are local time on this machine."""

import re
from datetime import datetime, time, timedelta
from typing import Annotated, Any

import typer

from sqr import api
from sqr.commands import _fmt
from sqr.project import resolve_slug
from sqr.ui import console, fail, header, ok

ProjectOpt = Annotated[
    str | None, typer.Option("--project", "-p", help="Project slug (default: from .sqr).")
]

SUBCOMMANDS = ("list", "done", "rm")
DEFAULT_HOUR = 9
_IN = re.compile(r"(\d+)\s*([mhd])", re.IGNORECASE)
_UNIT = {"m": "minutes", "h": "hours", "d": "days"}
AT_HINT = 'Use "2027-01-31 14:30", "2027-01-31" (09:00) or "14:30" (today, else tomorrow).'
IN_HINT = "Use a number and m, h or d: 30m, 2h, 3d."


def parse_at(raw: str, now: datetime | None = None) -> datetime:
    """A local time as an aware datetime. `YYYY-MM-DD HH:MM`, `YYYY-MM-DD` (09:00), `HH:MM`."""
    text = raw.strip()
    now = now if now is not None else datetime.now().astimezone()
    local_now = now.replace(tzinfo=None)
    try:
        if re.fullmatch(r"\d{1,2}:\d{2}", text):
            t = time.fromisoformat(text.zfill(5))
            when = datetime.combine(local_now.date(), t)
            if when <= local_now:
                when += timedelta(days=1)
        elif re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
            when = datetime.combine(datetime.fromisoformat(text).date(), time(hour=DEFAULT_HOUR))
        elif re.fullmatch(r"\d{4}-\d{2}-\d{2}[ T]\d{1,2}:\d{2}", text):
            day, _, clock = text.replace("T", " ").partition(" ")
            when = datetime.combine(
                datetime.fromisoformat(day).date(), time.fromisoformat(clock.zfill(5))
            )
        else:
            raise ValueError
    except ValueError:
        fail(f"'{raw}' is not a time.", AT_HINT)
    return when.astimezone()  # a naive datetime is read as this machine's local time


def parse_in(raw: str, now: datetime | None = None) -> datetime:
    """`30m`, `2h`, `3d` (also `1d2h`) from now."""
    text = raw.strip()
    parts = _IN.findall(text)
    if not parts or "".join(f"{n}{u}" for n, u in parts) != re.sub(r"\s+", "", text).lower():
        fail(f"'{raw}' is not a duration.", IN_HINT)
    delta = timedelta(**{_UNIT[u.lower()]: int(n) for n, u in parts})
    if delta <= timedelta(0):
        fail("The duration must be more than zero.", IN_HINT)
    return (now if now is not None else datetime.now().astimezone()) + delta


def _number(raw: str) -> int:
    text = raw.strip().lower().lstrip("r#")
    if not text.isdigit() or int(text) < 1:
        fail(f"'{raw}' is not a reminder number.", "Use a number like 3 or r3 (see `sqr remind`).")
    return int(text)


def _find(client: api.Api, slug: str, raw: str) -> dict[str, Any]:
    n = _number(raw)
    items: list[dict[str, Any]] = client.get(f"/projects/{slug}/reminders", include_done="true")
    for r in items:
        if r.get("number") == n:
            return r
    fail(f"No reminder r{n} in {slug}.", "See them with `sqr remind list --all`.")


def _list(slug: str, show_all: bool) -> None:
    client = api.client()
    items: list[dict[str, Any]] = client.get(
        f"/projects/{slug}/reminders", include_done="true" if show_all else "false"
    )
    header(f"{slug} · reminders")
    if not items:
        console.print('No reminders. Add one: sqr remind "text" --in 2h')
        return
    for r in items:
        when = _fmt.when(r.get("due_at"))
        if r.get("done_at"):
            tag = "[dim]done[/dim]"
        elif r.get("due"):
            tag = "[red]due[/red]"
        else:
            tag = ""
        console.print(f"  [cyan]r{r['number']}[/cyan]  {when}  ", end="")
        console.print(r["text"], markup=False, end="")
        console.print(f"  {tag}" if tag else "")


def remind(
    args: Annotated[
        list[str] | None,
        typer.Argument(
            metavar="[TEXT | list | done N | rm N]",
            help="A reminder text, or: list, done <n>, rm <n>. No arguments lists them.",
        ),
    ] = None,
    at: Annotated[
        str | None,
        typer.Option("--at", help='When: "YYYY-MM-DD HH:MM", "YYYY-MM-DD" (09:00) or "HH:MM".'),
    ] = None,
    in_: Annotated[str | None, typer.Option("--in", help="How long from now: 30m, 2h, 3d.")] = None,
    all_: Annotated[
        bool, typer.Option("--all", help="With list: include reminders that are done.")
    ] = False,
    project: ProjectOpt = None,
) -> None:
    """Remind the user of something, in this project.

    sqr remind "Renew the domain" --at "2027-01-31"   |   sqr remind "Call back" --in 2h

    sqr remind list [--all]   |   sqr remind done 3   |   sqr remind rm 3
    """
    words = args or []
    first = words[0].lower() if words else ""
    if not words or (first == "list" and len(words) == 1):
        if at is not None or in_ is not None:
            fail("--at and --in go with a reminder text.", 'Example: sqr remind "text" --in 2h')
        _list(resolve_slug(project), all_)
        return
    if first in ("done", "rm") and len(words) == 1:
        fail(f"Say which reminder: sqr remind {first} <n>.")
    if first in ("done", "rm") and len(words) == 2:
        slug = resolve_slug(project)
        client = api.client()
        found = _find(client, slug, words[1])
        n = found["number"]
        if first == "done":
            client.patch(f"/reminders/{found['id']}", {"done": True})
            ok(f"r{n} marked done.")
        else:
            client.delete(f"/reminders/{found['id']}")
            ok(f"r{n} removed.")
        return
    text = " ".join(words).strip()
    if (at is None) == (in_ is None):
        fail("Say when with exactly one of --at or --in.", 'Example: sqr remind "text" --in 2h')
    if len(text) > 500:
        fail("The reminder text is too long (500 characters at most).")
    due = parse_at(at) if at is not None else parse_in(in_ or "")
    slug = resolve_slug(project)
    r = api.client().post(f"/projects/{slug}/reminders", {"text": text, "due_at": due.isoformat()})
    ok(f"Reminder r{r.get('number', '?')} set for {due.strftime('%Y-%m-%d %H:%M')}.")


def register(app: typer.Typer) -> None:
    app.command("remind")(remind)
