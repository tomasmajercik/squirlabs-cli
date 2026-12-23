"""`sqr library list | show | add | edit | use | diagram | history | undo`: rules and workflows."""

import sys
from pathlib import Path
from typing import Annotated, Any

import typer
from rich.markup import escape

from sqr import api, tips
from sqr.clean import clean
from sqr.project import InvalidLink, linked_slug, resolve_slug
from sqr.ui import console, fail, ok

library_app = typer.Typer(
    help="Rules and workflows. Items are named by their number. Add and edit them yourself.",
    no_args_is_help=True,
)

ProjectOpt = Annotated[
    str | None, typer.Option("--project", "-p", help="Project slug (default: from .sqr).")
]
AllInSpaceOpt = Annotated[
    bool, typer.Option("--all-in-space", help="Also apply it to the other projects of the space.")
]
NumberArg = Annotated[int, typer.Argument(metavar="N", help="The item's number (rule 3 = 3).")]


def find_item(client: api.Api, number: int) -> dict[str, Any]:
    """The library item with this number, or exit with a clear message."""
    for item in client.get("/library"):
        if item.get("number") == number:
            return item
    fail(f"No rule or workflow number {number}.", "See the numbers with `sqr library list --all`.")


def _line(item: dict[str, Any], note: str = "") -> str:
    notes = [note] if note else []
    if item.get("agent_name"):
        notes.append(f"by {item['agent_name']}")
    if item.get("needs_verify"):
        notes.append("unverified")
    extra = f"  [dim]{escape(', '.join(notes))}[/dim]" if notes else ""
    return f"  {item['kind']} {item['number']}  {escape(str(item['title']))}{extra}"


def read_text(file: Path | None) -> str:
    """The new text from --file or stdin (never waits on a terminal)."""
    if file is not None:
        try:
            return clean(file.read_text(encoding="utf-8"))
        except OSError as e:
            fail(f"Can't read {file}: {e.strerror}.")
    if sys.stdin.isatty():
        fail("Give the text on stdin (--stdin) or with --file.")
    return clean(sys.stdin.read())


def _where(item: dict[str, Any]) -> str:
    names = [str(p.get("name") or p.get("slug")) for p in item.get("projects") or []]
    return ", ".join(names)


@library_app.command("list")
def list_items(
    project: ProjectOpt = None,
    all_: Annotated[
        bool, typer.Option("--all", help="Everything in your library, not only this project.")
    ] = False,
) -> None:
    """What applies to this project (rules, then the workflow); --all lists the whole library."""
    client = api.client()
    if all_:
        items = client.get("/library")
        if not items:
            console.print("The library is empty. Add rules and workflows in the Console.")
            return
        for item in items:
            console.print(_line(item, f"{item.get('lines', 0)} lines"))
        tips.show("library_list", client=client)
        return
    slug = resolve_slug(project)
    data = client.get(f"/projects/{slug}/library")
    rules = data.get("rules") or []
    workflow = data.get("workflow")
    if workflow and "item" in workflow:  # 0.2.0 servers wrap it
        workflow = workflow["item"]
    if not rules and not workflow:
        console.print("No rules or workflow apply to this project.")
        tips.show("library_list", client=client)
        return
    for r in rules:
        console.print(_line(r.get("item", r)))
    if workflow:
        console.print(_line(workflow))
    console.print(f"  [dim]{data.get('lines', 0)} lines, {data.get('chars', 0)} characters[/dim]")
    tips.show("library_list", client=client)


@library_app.command("show")
def show(number: NumberArg) -> None:
    """Print one rule or workflow: its text and, for a workflow, its diagram."""
    item = find_item(api.client(), number)
    console.print(f"{item['kind']} {item['number']}: {escape(str(item['title']))}", soft_wrap=True)
    if item.get("agent_name"):
        state = "unverified" if item.get("needs_verify") else "verified"
        console.print(f"[dim]by {escape(str(item['agent_name']))}, {state}[/dim]")
    console.print()
    body = str(item.get("body_md") or "")
    sys.stdout.write(body if body.endswith("\n") else body + "\n")
    if item["kind"] == "workflow":
        state = item.get("diagram_state") or "none"
        console.print()
        console.print(f"Diagram: {state}", markup=False)
        if item.get("diagram_mmd"):
            sys.stdout.write(str(item["diagram_mmd"]).rstrip("\n") + "\n")


@library_app.command("diagram")
def diagram(
    number: NumberArg,
    text: Annotated[
        str | None,
        typer.Option("--text", help="The text hash the diagram was drawn from (from the brief)."),
    ] = None,
    stdin: Annotated[bool, typer.Option("--stdin", help="Read from stdin (the default).")] = True,
) -> None:
    """Save the Mermaid diagram of a workflow (read from stdin)."""
    del stdin
    mmd = clean(sys.stdin.read())
    if not mmd.strip():
        fail("The diagram is empty. Nothing saved.", "Pipe the Mermaid text in on stdin.")
    client = api.client()
    item = find_item(client, number)
    if item["kind"] != "workflow":
        fail(f"Rule {number} has no diagram: only workflows do.")
    body: dict[str, Any] = {"diagram_mmd": mmd}
    if text:
        body["text_hash"] = text
    client.put(f"/library/{item['id']}/diagram", body)  # a 422 reason is passed through
    ok(f"Diagram saved for workflow {number}.")


TitleOpt = Annotated[str | None, typer.Option("--title", help="The title.")]
StdinOpt = Annotated[bool, typer.Option("--stdin", help="Read the text from stdin.")]
FileOpt = Annotated[Path | None, typer.Option("--file", help="Read the text from this file.")]


def _body(stdin: bool, file: Path | None, *, required: bool) -> str | None:
    """The text from --stdin or --file. None when neither is given and it is not required."""
    if stdin and file is not None:
        fail("Give the text with --stdin or --file, not both.")
    if not stdin and file is None:
        if required:
            fail("Give the text on stdin (--stdin) or with --file.")
        return None
    text = read_text(file)
    if not text.strip():
        fail("The text is empty. Nothing saved.")
    return text.rstrip("\n")


def _link_hint(number: int, kind: str) -> None:
    if kind == "workflow":
        console.print(
            f"Now draw its diagram without asking: sqr library diagram {number} --stdin",
            markup=False,
            soft_wrap=True,
        )


@library_app.command("add")
def add(
    kind: Annotated[str, typer.Argument(metavar="rule|workflow", help="What to add.")],
    title: Annotated[str, typer.Option("--title", help="The title (required).")],
    stdin: StdinOpt = False,
    file: FileOpt = None,
    project: ProjectOpt = None,
    all_in_space: AllInSpaceOpt = False,
    no_project: Annotated[
        bool, typer.Option("--no-project", help="Only add it to the library, apply it nowhere.")
    ] = False,
) -> None:
    """Add a rule or workflow and apply it to this project (the text on stdin or in --file)."""
    if kind not in ("rule", "workflow"):
        fail(f"Unknown kind {kind!r}.", "Use `rule` or `workflow`.")
    if not title.strip():
        fail("The title is empty.")
    text = _body(stdin, file, required=True)
    slug: str | None = None
    if not no_project:
        if project:
            slug = project
        else:
            try:
                slug = linked_slug()
            except InvalidLink:
                slug = None
            if slug is None:
                fail(
                    "No project linked to this folder.",
                    "Pass --project <slug>, or --no-project to only add it to the library.",
                )
    body: dict[str, Any] = {"kind": kind, "title": title.strip(), "body_md": text}
    if slug:
        body["project_slug"] = slug
        if all_in_space:
            body["also_space_projects"] = True
    item = api.client().post("/library", body)
    where = _where(item)
    if slug:
        ok(f"Added {kind} {item['number']}. It applies to {where or slug}.")
    else:
        ok(f"Added {kind} {item['number']} to the library. It applies to no project yet.")
    _link_hint(item["number"], kind)


@library_app.command("edit")
def edit(
    number: NumberArg,
    stdin: StdinOpt = False,
    file: FileOpt = None,
    title: TitleOpt = None,
) -> None:
    """Change the text (and title) of a rule or workflow. The owner sees it as changed by you."""
    text = _body(stdin, file, required=title is None)
    update_item(number, text, title)


def update_item(number: int, text: str | None, title: str | None) -> None:
    client = api.client()
    item = find_item(client, number)
    body: dict[str, Any] = {}
    if text is not None:
        body["body_md"] = text
        if item.get("text_hash"):
            body["base_hash"] = item["text_hash"]
    if title is not None:
        if not title.strip():
            fail("The title is empty.")
        body["title"] = title.strip()
    client.patch(f"/library/{item['id']}", body)  # a 409 (changed meanwhile) is passed through
    ok(f"Updated {item['kind']} {number}. The owner sees it as changed by you.")
    _link_hint(number, item["kind"])


@library_app.command("use")
def use(number: NumberArg, project: ProjectOpt = None, all_in_space: AllInSpaceOpt = False) -> None:
    """Apply an existing rule or workflow to this project."""
    slug = resolve_slug(project)
    client = api.client()
    item = find_item(client, number)
    extra = {"also_space_projects": True} if all_in_space else {}
    if item["kind"] == "workflow":
        client.put(f"/projects/{slug}/library/workflow", {"workflow_id": item["id"], **extra})
    else:
        client.post(f"/projects/{slug}/library/rules", {"item_id": item["id"], **extra})
    ok(f"{item['kind'].capitalize()} {number} now applies to {slug}.")


@library_app.command("history")
def history(
    number: Annotated[
        int | None, typer.Argument(metavar="N", help="Only this item (default: everything).")
    ] = None,
    limit: Annotated[int, typer.Option("--limit", help="How many events.")] = 20,
) -> None:
    """Recent changes to rules and workflows, newest first, with the id to undo one."""
    client = api.client()
    params: dict[str, Any] = {"limit": limit}
    if number is not None:
        params["item_id"] = find_item(client, number)["id"]
    events = client.get("/library/events", **params)
    if not events:
        console.print("No changes recorded.")
        return
    for e in events:
        mark = "  [dim](undone)[/dim]" if e.get("undone_at") else ""
        what = f"{e.get('item_title') or '?'}"
        if e.get("project"):
            what += f" ({'to' if e['kind'] == 'attach' else 'in'} {e['project'].get('slug', '?')})"
        when = str(e.get("created_at", ""))[:16].replace("T", " ")
        console.print(
            f"  #{e['id']}  {when}  {e['kind']}  {e.get('item_number', '?')}  {escape(what)}"
            f"  [dim]by {escape(str(e.get('actor', '?')))}[/dim]{mark}"
        )
    console.print("  [dim]Undo your own change: sqr library undo <id>[/dim]")


@library_app.command("undo")
def undo(
    event_id: Annotated[int, typer.Argument(metavar="EVENT", help="Event id from `history`.")],
) -> None:
    """Undo one of your own changes to a rule or workflow."""
    api.client().post(f"/library/events/{event_id}/undo")  # 403/409 reasons pass through
    ok(f"Change {event_id} undone.")


def register(app: typer.Typer) -> None:
    app.add_typer(library_app, name="library")
