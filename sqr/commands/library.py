"""`sqr library list | show | diagram`: the rules and workflows that apply to a project."""

import sys
from typing import Annotated, Any

import typer
from rich.markup import escape

from sqr import api
from sqr.project import resolve_slug
from sqr.ui import console, fail, ok

library_app = typer.Typer(
    help="Rules and workflows (managed in the Console). Items are named by their number.",
    no_args_is_help=True,
)

ProjectOpt = Annotated[
    str | None, typer.Option("--project", "-p", help="Project slug (default: from .sqr).")
]
NumberArg = Annotated[int, typer.Argument(metavar="N", help="The item's number (rule 3 = 3).")]


def find_item(client: api.Api, number: int) -> dict[str, Any]:
    """The library item with this number, or exit with a clear message."""
    for item in client.get("/library"):
        if item.get("number") == number:
            return item
    fail(f"No rule or workflow number {number}.", "See the numbers with `sqr library list --all`.")


def _line(item: dict[str, Any], note: str = "") -> str:
    extra = f"  [dim]{escape(note)}[/dim]" if note else ""
    return f"  {item['kind']} {item['number']}  {escape(str(item['title']))}{extra}"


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
        return
    slug = resolve_slug(project)
    data = client.get(f"/projects/{slug}/library")
    rules = data.get("rules") or []
    workflow = (data.get("workflow") or {}).get("item")
    if not rules and not workflow:
        console.print("No rules or workflow apply to this project.")
        return
    for r in rules:
        if r.get("on", True):
            console.print(_line(r["item"], f"from the {r.get('source', 'space')}"))
        else:
            console.print(_line(r["item"], "turned off in this project"))
    if workflow:
        src = (data.get("workflow") or {}).get("source", "space")
        console.print(_line(workflow, f"from the {src}"))
    console.print(f"  [dim]{data.get('lines', 0)} lines, {data.get('chars', 0)} characters[/dim]")


@library_app.command("show")
def show(number: NumberArg) -> None:
    """Print one rule or workflow: its text and, for a workflow, its diagram."""
    item = find_item(api.client(), number)
    console.print(f"{item['kind']} {item['number']}: {escape(str(item['title']))}", soft_wrap=True)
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
) -> None:
    """Save the Mermaid diagram of a workflow (read from stdin)."""
    mmd = sys.stdin.read()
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


def register(app: typer.Typer) -> None:
    app.add_typer(library_app, name="library")
