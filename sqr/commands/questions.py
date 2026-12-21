"""`sqr ask` and `sqr answer`."""

from typing import Annotated, Any

import typer

from sqr import api, numbers
from sqr.project import resolve_slug
from sqr.ui import fail, ok

ProjectOpt = Annotated[
    str | None, typer.Option("--project", "-p", help="Project slug (default: from .sqr).")
]


def _check_options(option: list[str] | None, recommend: int | None) -> list[str]:
    """Mirror the server rules: 2-3 options, 1..200 chars, distinct; --recommend needs them."""
    if not option:
        if recommend is not None:
            fail("--recommend needs --option.", 'Example: --option "A" --option "B" --recommend 1')
        return []
    options = [o.strip() for o in option]
    if not 2 <= len(options) <= 3:
        fail(f"Give 2 or 3 options, not {len(options)}.", "Repeat --option for each one.")
    if any(not o or len(o) > 200 for o in options):
        fail("Each option must be 1 to 200 characters.")
    if len({o.lower() for o in options}) != len(options):
        fail("The options must differ from each other.")
    if recommend is not None and not 1 <= recommend <= len(options):
        fail(f"--recommend must be between 1 and {len(options)}.")
    return options


def ask(
    task_ref: Annotated[str, typer.Argument(metavar="TASK", help="Task number, e.g. 12 or #12.")],
    question: Annotated[str, typer.Argument(help="The question, for the user.")],
    option: Annotated[
        list[str] | None,
        typer.Option("--option", "-o", help="An answer the user can pick. Give 2 or 3."),
    ] = None,
    recommend: Annotated[
        int | None, typer.Option("--recommend", help="Which option you recommend (1, 2 or 3).")
    ] = None,
    project: ProjectOpt = None,
) -> None:
    """Park a task in Decision with a question and carry on with other work.

    Give 2 or 3 --option values (one recommended) when you can: the user answers with one tap.
    """
    n = numbers.parse(task_ref)
    if not question.strip():
        fail("The question is empty.")
    options = _check_options(option, recommend)
    body: dict[str, Any] = {"question": question.strip()}
    if options:
        body["options"] = options
        if recommend is not None:
            body["recommended"] = recommend
    slug = resolve_slug(project)
    client = api.client()
    found = numbers.task(client, slug, task_ref)
    client.post(f"/tasks/{found['id']}/ask", body)
    ok(f"Parked #{n} in decision. Carry on with something else.")


def answer(
    task_ref: Annotated[str, typer.Argument(metavar="TASK", help="Task number, e.g. 12 or #12.")],
    text: Annotated[
        str | None, typer.Argument(metavar="[ANSWER]", help="Your answer (optional with --option).")
    ] = None,
    option: Annotated[
        int | None, typer.Option("--option", "-o", help="Pick option N of the question.")
    ] = None,
    project: ProjectOpt = None,
) -> None:
    """Answer a question (owner only: use --as-me). The task goes back to todo."""
    n = numbers.parse(task_ref)
    body: dict[str, Any] = {}
    if text is not None:
        if not text.strip():
            fail("The answer is empty.")
        body["answer"] = text.strip()
    if option is not None:
        if option < 1:
            fail("--option counts from 1.")
        body["option"] = option
    if not body:
        fail(
            "Give an answer, or pick one with --option N.",
            "Example: sqr --as-me answer 12 --option 2",
        )
    slug = resolve_slug(project)
    client = api.client()
    found = numbers.task(client, slug, task_ref)
    client.post(f"/tasks/{found['id']}/answer", body)
    ok(f"Answer tucked into #{n}. It's back in todo.")


def register(app: typer.Typer) -> None:
    app.command("ask")(ask)
    app.command("answer")(answer)
