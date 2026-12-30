"""0.2.2: `sqr task rm`, `sub rm`, `project rm`, `space rm`, and a folder linked to a deleted
project."""

import json
from collections.abc import Callable
from pathlib import Path

import httpx
import pytest
import respx
from typer.testing import Result

from tests.conftest import AGENT_TOKEN, API_URL, OWNER_TOKEN
from tests.test_hooks import BRIEF, hook, payload, point_config

pytestmark = pytest.mark.usefixtures("logged_in")

Run = Callable[..., Result]
GONE = "This project no longer exists for you (it was deleted, or you left it or were removed)."


def _flat(text: str) -> str:
    return " ".join(text.split())


def _tasks(respx_mock: respx.MockRouter, slug: str = "maths") -> None:
    respx_mock.get(f"{API_URL}/projects/{slug}/tasks").mock(
        return_value=httpx.Response(
            200,
            json=[{"id": 120, "number": 12, "title": "Read chapter 3", "subgoal_id": 70}],
        )
    )


def _event(kind: str = "delete") -> dict[str, object]:
    return {"event": {"id": 55, "kind": kind}, "task": None}


def test_task_rm_agent(
    respx_mock: respx.MockRouter, run: Run, linked: Callable[[str], None]
) -> None:
    linked("maths")
    _tasks(respx_mock)
    route = respx_mock.delete(f"{API_URL}/tasks/120").mock(
        return_value=httpx.Response(200, json=_event())
    )
    r = run("task", "rm", "12")
    assert r.exit_code == 0, r.stderr
    assert route.calls.last.request.headers["authorization"] == f"Bearer {AGENT_TOKEN}"
    assert r.stdout.strip() == '✓ Deleted task #12 "Read chapter 3". Undo: sqr undo 55'


def test_task_rm_as_me_uses_owner_token(
    respx_mock: respx.MockRouter, run: Run, linked: Callable[[str], None]
) -> None:
    linked("maths")
    _tasks(respx_mock)
    route = respx_mock.delete(f"{API_URL}/tasks/120").mock(
        return_value=httpx.Response(200, json=_event())
    )
    r = run("--as-me", "task", "rm", "#12")
    assert r.exit_code == 0, r.stderr
    assert route.calls.last.request.headers["authorization"] == f"Bearer {OWNER_TOKEN}"
    assert "Undo: sqr --as-me undo 55" in r.stdout


def test_task_rm_403_is_printed_with_the_server_text(
    respx_mock: respx.MockRouter, run: Run, linked: Callable[[str], None]
) -> None:
    linked("maths")
    _tasks(respx_mock)
    msg = "Only the user can delete tasks an agent did not create."
    respx_mock.delete(f"{API_URL}/tasks/120").mock(
        return_value=httpx.Response(403, json={"detail": msg})
    )
    r = run("task", "rm", "12")
    assert r.exit_code == 1
    assert msg in _flat(r.stderr) and "--as-me" in r.stderr
    assert "Traceback" not in r.stderr


def test_sub_rm_confirms_and_counts_tasks(
    respx_mock: respx.MockRouter, run: Run, linked: Callable[[str], None]
) -> None:
    linked("maths")
    respx_mock.get(f"{API_URL}/projects/maths/subgoals").mock(
        return_value=httpx.Response(
            200, json=[{"id": 70, "number": 2, "title": "Exams", "status": "active"}]
        )
    )
    respx_mock.get(f"{API_URL}/projects/maths/tasks", params={"subgoal_id": 70}).mock(
        return_value=httpx.Response(200, json=[{"id": 1}, {"id": 2}, {"id": 3}])
    )
    route = respx_mock.delete(f"{API_URL}/subgoals/70").mock(
        return_value=httpx.Response(200, json={"deleted_subgoal_number": 2, "tasks_unlinked": 3})
    )
    r = run("--as-me", "sub", "rm", "2", input="n\n")
    assert r.exit_code == 1 and not route.called
    assert "Its 3 tasks stay on the board without a goal" in _flat(r.stdout)
    r = run("--as-me", "sub", "rm", "2", input="y\n")
    assert r.exit_code == 0, r.stderr
    assert route.called and "Deleted goal 2. 3 tasks lost the goal." in r.stdout
    route.calls.reset()
    r = run("--as-me", "sub", "rm", "2", "--yes")
    assert r.exit_code == 0 and route.called


def test_sub_rm_agent_403_passes_through(
    respx_mock: respx.MockRouter, run: Run, linked: Callable[[str], None]
) -> None:
    linked("maths")
    respx_mock.get(f"{API_URL}/projects/maths/subgoals").mock(
        return_value=httpx.Response(200, json=[{"id": 70, "number": 2, "title": "E"}])
    )
    respx_mock.get(f"{API_URL}/projects/maths/tasks").mock(
        return_value=httpx.Response(200, json=[])
    )
    respx_mock.delete(f"{API_URL}/subgoals/70").mock(
        return_value=httpx.Response(403, json={"detail": "Only the user can do this."})
    )
    r = run("sub", "rm", "2", "-y")
    assert r.exit_code == 1 and "Not allowed: Only the user can do this." in _flat(r.stderr)


def test_project_rm_needs_the_slug_typed(
    respx_mock: respx.MockRouter, run: Run, linked: Callable[[str], None]
) -> None:
    linked("maths")
    respx_mock.get(f"{API_URL}/projects/maths").mock(
        return_value=httpx.Response(200, json={"slug": "maths", "name": "Maths"})
    )
    route = respx_mock.delete(f"{API_URL}/projects/maths").mock(return_value=httpx.Response(204))
    r = run("--as-me", "project", "rm", "maths", input="nope\n")
    assert r.exit_code == 1 and not route.called
    assert "Type the project slug to delete it and everything in it" in r.stdout
    r = run("--as-me", "project", "rm", "maths", input="maths\n")
    assert r.exit_code == 0, r.stderr
    assert route.called and "Deleted project 'maths'." in r.stdout
    assert "sqr init" in r.stdout  # this folder was linked to it
    assert (Path.cwd() / ".sqr").read_text(
        encoding="utf-8"
    ) == 'project = "maths"\n'  # left as it is


def test_project_rm_yes_and_not_linked(
    respx_mock: respx.MockRouter, run: Run, linked: Callable[[str], None]
) -> None:
    linked("other")
    route = respx_mock.delete(f"{API_URL}/projects/maths").mock(return_value=httpx.Response(204))
    r = run("--as-me", "project", "rm", "maths", "--yes")
    assert r.exit_code == 0 and route.called
    assert "sqr init" not in r.stdout


def test_project_rm_403(respx_mock: respx.MockRouter, run: Run) -> None:
    respx_mock.delete(f"{API_URL}/projects/maths").mock(
        return_value=httpx.Response(403, json={"detail": "Only the user can do this."})
    )
    r = run("project", "rm", "maths", "-y")
    assert r.exit_code == 1 and "Only the user can do this." in _flat(r.stderr)


def test_space_rm_lists_projects_and_confirms(respx_mock: respx.MockRouter, run: Run) -> None:
    respx_mock.get(f"{API_URL}/spaces").mock(
        return_value=httpx.Response(200, json=[{"id": 3, "name": "School"}])
    )
    respx_mock.get(f"{API_URL}/projects", params={"space_id": 3, "include_archived": "true"}).mock(
        return_value=httpx.Response(
            200, json=[{"slug": "maths", "name": "Maths"}, {"slug": "bio", "name": "Bio"}]
        )
    )
    route = respx_mock.delete(f"{API_URL}/spaces/3").mock(
        return_value=httpx.Response(200, json={"deleted_projects": ["maths", "bio"]})
    )
    r = run("--as-me", "space", "rm", "school", input="wrong\n")
    assert r.exit_code == 1 and not route.called
    assert "maths" in r.stdout and "bio" in r.stdout
    r = run("--as-me", "space", "rm", "school", input="School\n")
    assert r.exit_code == 0, r.stderr
    assert route.called and "Deleted space 'School' and 2 projects." in r.stdout
    route.calls.reset()
    assert run("--as-me", "space", "rm", "School", "--yes").exit_code == 0 and route.called


# ---------------------------------------------------------- folder linked to a deleted project


@pytest.mark.parametrize(
    "args",
    [("goal",), ("task", "add", "x"), ("sub", "list"), ("checkin",), ("board",)],
)
def test_commands_in_a_folder_of_a_deleted_project(
    respx_mock: respx.MockRouter, run: Run, linked: Callable[[str], None], args: tuple[str, ...]
) -> None:
    linked("maths")
    respx_mock.route(host="sqr.test").mock(
        return_value=httpx.Response(404, json={"detail": "No project 'maths'."})
    )
    r = run(*args)
    assert r.exit_code == 1, r.stdout
    assert GONE in _flat(r.stderr)
    assert "Traceback" not in r.stderr + r.stdout


def test_explicit_other_project_404_is_plain(
    respx_mock: respx.MockRouter, run: Run, linked: Callable[[str], None]
) -> None:
    linked("maths")
    respx_mock.get(f"{API_URL}/projects/zzz").mock(
        return_value=httpx.Response(404, json={"detail": "No project 'zzz'."})
    )
    r = run("goal", "zzz")
    assert r.exit_code == 1 and "Not found" in r.stderr and GONE not in _flat(r.stderr)


def test_init_relinks_a_folder_of_a_deleted_project(
    respx_mock: respx.MockRouter, run: Run, linked: Callable[[str], None], home: Path
) -> None:
    linked("old")
    respx_mock.get(f"{API_URL}/projects/old").mock(
        return_value=httpx.Response(404, json={"detail": "No project 'old'."})
    )
    respx_mock.get(f"{API_URL}/spaces").mock(
        return_value=httpx.Response(200, json=[{"id": 3, "name": "School"}])
    )
    respx_mock.get(f"{API_URL}/projects").mock(return_value=httpx.Response(200, json=[]))
    respx_mock.post(f"{API_URL}/projects").mock(
        return_value=httpx.Response(201, json={"id": 9, "slug": "maths", "name": "Maths"})
    )
    respx_mock.post(f"{API_URL}/projects/maths/linked").mock(return_value=httpx.Response(200))
    r = run("init", "--space", "School", "--project", "maths", "-y")
    assert r.exit_code == 0, r.stdout + r.stderr
    assert (Path.cwd() / ".sqr").read_text(encoding="utf-8") == 'project = "maths"\n'
    created = [c for c in respx_mock.calls if c.request.method == "POST"]
    assert json.loads(created[0].request.content)["slug"] == "maths"


# ---------------------------------------------------------- hooks


def _gone_server() -> tuple[object, str]:
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer

    class H(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            body = b'{"detail":"No project \'maths\'."}'
            self.send_response(404)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a: object) -> None:
            pass

    httpd = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return httpd, f"http://127.0.0.1:{httpd.server_port}"


@pytest.mark.parametrize(
    "name", ["session-start", "session-start-2", "user-prompt-submit", "pre-compact", "session-end"]
)
def test_hooks_are_silent_for_a_deleted_project(home: Path, name: str) -> None:
    from sqr import paths

    httpd, url = _gone_server()
    try:
        point_config(url)
        folder = home / "maths"
        folder.mkdir()
        (folder / ".sqr").write_text('project = "maths"\n', encoding="utf-8")
        paths.cache_dir().mkdir(parents=True)
        (paths.cache_dir() / "maths.md").write_text(
            BRIEF, encoding="utf-8"
        )  # a cached brief of the old project
        proc, _ = hook(name, payload(folder, prompt="hello"), home)
        assert proc.returncode == 0
        assert proc.stdout == "" or name == "pre-compact", proc.stdout
        assert "Traceback" not in proc.stderr
    finally:
        httpd.shutdown()  # type: ignore[attr-defined]


def test_checkin_md_says_it_on_stdout_without_failing(
    respx_mock: respx.MockRouter, run: Run, linked: Callable[[str], None]
) -> None:
    """/checkin runs this: a non-zero exit would hide the message from the user."""
    linked("maths")
    respx_mock.route(host="sqr.test").mock(
        return_value=httpx.Response(404, json={"detail": "No project 'maths'."})
    )
    r = run("checkin", "--md")
    assert r.exit_code == 0 and GONE in _flat(r.stdout)


def test_pre_compact_is_silent_after_the_hooks_saw_the_project_gone(home: Path) -> None:
    from sqr import paths

    httpd, url = _gone_server()
    try:
        point_config(url)
        folder = home / "maths"
        folder.mkdir()
        (folder / ".sqr").write_text('project = "maths"\n', encoding="utf-8")
        assert hook("session-start", payload(folder), home)[0].stdout == ""
        assert (paths.cache_dir() / "maths.gone").exists()
        proc, _ = hook("pre-compact", payload(folder), home)
        assert (proc.returncode, proc.stdout) == (0, "")
    finally:
        httpd.shutdown()  # type: ignore[attr-defined]


def test_describe_delete_and_restore() -> None:
    from sqr.checkin_view import event_line

    base = {"task_id": 9, "task_number": 5, "task_title": "Old", "agent_name": "laptop"}
    deleted = {
        **base,
        "kind": "delete",
        "before_json": {"deleted_at": None},
        "after_json": {"deleted_at": "x"},
    }
    restored = {
        **base,
        "kind": "undo",
        "before_json": {"deleted_at": "x"},
        "after_json": {"deleted_at": None},
    }
    assert event_line(deleted).endswith('deleted task #5 "Old"')
    assert event_line(restored).endswith('restored task #5 "Old"')


def test_task_rm_says_when_the_subgoal_closed(
    respx_mock: respx.MockRouter, run: Run, linked: Callable[[str], None]
) -> None:
    linked("maths")
    _tasks(respx_mock)
    respx_mock.get(f"{API_URL}/projects/maths/subgoals").mock(
        return_value=httpx.Response(
            200,
            json=[
                {
                    "id": 70,
                    "number": 4,
                    "title": "S",
                    "status": "done",
                    "auto_closed_at": "2026-12-23T10:00:00Z",
                }
            ],
        )
    )
    respx_mock.delete(f"{API_URL}/tasks/120").mock(return_value=httpx.Response(200, json=_event()))
    r = run("task", "rm", "12")
    assert r.exit_code == 0 and "Goal 4 closed itself." in r.stdout


def test_confirm_prompts_show_no_empty_default(respx_mock: respx.MockRouter, run: Run) -> None:
    respx_mock.get(f"{API_URL}/projects/maths").mock(
        return_value=httpx.Response(200, json={"slug": "maths", "name": "Maths"})
    )
    r = run("--as-me", "project", "rm", "maths", input="x\n")
    assert "[]" not in r.stdout
    respx_mock.get(f"{API_URL}/spaces").mock(
        return_value=httpx.Response(200, json=[{"id": 3, "name": "School"}])
    )
    respx_mock.get(f"{API_URL}/projects", params={"space_id": 3, "include_archived": "true"}).mock(
        return_value=httpx.Response(200, json=[])
    )
    r = run("--as-me", "space", "rm", "School", input="x\n")
    assert "[]" not in r.stdout


def test_checkout_in_a_deleted_project_does_not_suggest_saving_with_its_slug(
    respx_mock: respx.MockRouter, run: Run, linked: Callable[[str], None]
) -> None:
    linked("maths")
    respx_mock.route(host="sqr.test").mock(
        return_value=httpx.Response(404, json={"detail": "No project 'maths'."})
    )
    r = run("checkout", "--stdin", input="## Context\nx\n\n## Next\n#1: y\n")
    assert r.exit_code == 1
    err = _flat(r.stderr)
    assert "deleted" in err and "sqr init" in err
    assert "-p maths" not in err and "Save it later" not in err


def test_bare_sqr_with_no_spaces_says_how_to_start(respx_mock: respx.MockRouter, run: Run) -> None:
    respx_mock.get(f"{API_URL}/overview").mock(
        return_value=httpx.Response(
            200,
            json={"totals": {"spaces": 0, "projects": 0, "questions": 0}, "spaces": []},
        )
    )
    r = run()
    assert r.exit_code == 0 and "sqr init" in r.stdout
