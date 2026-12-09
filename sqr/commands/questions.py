"""`sqr ask` and `sqr answer`."""

from typing import Annotated

import typer

from sqr import api
from sqr.commands import _fmt
from sqr.ui import fail, ok


def ask(
    task_id: Annotated[str, typer.Argument(metavar="TASK", help="Task id, e.g. 12 or #12.")],
    question: Annotated[str, typer.Argument(help="The question, for the user.")],
) -> None:
    """Park a task in Decision with a question and carry on with other work."""
    tid = _fmt.parse_task_id(task_id)
    if not question.strip():
        fail("The question is empty.")
    api.client().post(f"/tasks/{tid}/ask", {"question": question.strip()})
    ok(f"Parked #{tid} in decision. Carry on with something else.")


def answer(
    task_id: Annotated[str, typer.Argument(metavar="TASK", help="Task id, e.g. 12 or #12.")],
    text: Annotated[str, typer.Argument(metavar="ANSWER", help="Your answer.")],
) -> None:
    """Answer a question (owner only: use --as-me). The task goes back to todo."""
    tid = _fmt.parse_task_id(task_id)
    if not text.strip():
        fail("The answer is empty.")
    api.client().post(f"/tasks/{tid}/answer", {"answer": text.strip()})
    ok(f"Answer tucked into #{tid}. It's back in todo.")


def register(app: typer.Typer) -> None:
    app.command("ask")(ask)
    app.command("answer")(answer)
