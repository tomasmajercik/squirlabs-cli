"""0.2.1: `sqr library add | edit | use | history | undo`, WSL detection."""

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import respx
from typer.testing import Result

from sqr import activity
from tests.conftest import AGENT_TOKEN, API_URL

pytestmark = pytest.mark.usefixtures("logged_in")

Run = Callable[..., Result]


def item(number: int, kind: str = "rule", **kw: Any) -> dict[str, Any]:
    out: dict[str, Any] = {
        "id": 100 + number, "number": number, "kind": kind, "title": f"Item {number}",
        "body_md": "Be brief.\n", "lines": 1, "chars": 9, "text_hash": "h1h1h1h1",
        "agent_name": None, "needs_verify": False, "projects": [{"slug": "maths", "name": "Maths"}],
    }  # fmt: skip
    out.update(kw)
    return out


def test_add_rule_applies_to_the_linked_project(
    respx_mock: respx.MockRouter, run: Run, linked: Callable[[str], None]
) -> None:
    linked("maths")
    post = respx_mock.post(f"{API_URL}/library").respond(201, json=item(5))
    r = run("library", "add", "rule", "--title", " Be brief ", "--stdin", input="Short answers.\n")
    assert r.exit_code == 0, r.stderr
    assert "Added rule 5. It applies to Maths." in r.stdout
    assert "diagram" not in r.stdout
    assert json.loads(post.calls.last.request.content) == {
        "kind": "rule", "title": "Be brief", "body_md": "Short answers.", "project_slug": "maths",
    }  # fmt: skip
    assert post.calls.last.request.headers["Authorization"] == f"Bearer {AGENT_TOKEN}"


def test_add_workflow_prints_the_diagram_line(respx_mock: respx.MockRouter, run: Run) -> None:
    post = respx_mock.post(f"{API_URL}/library").respond(201, json=item(6, "workflow"))
    r = run(
        "library", "add", "workflow", "--title", "Flow", "--stdin", "-p", "maths",
        "--all-in-space", input="Lead agent plus QA.\n",
    )  # fmt: skip
    assert r.exit_code == 0, r.stderr
    assert "sqr library diagram 6 --stdin" in r.stdout
    body = json.loads(post.calls.last.request.content)
    assert body["project_slug"] == "maths" and body["also_space_projects"] is True


def test_add_no_project_file_and_refusals(
    respx_mock: respx.MockRouter, run: Run, home: Path
) -> None:
    post = respx_mock.post(f"{API_URL}/library").respond(201, json=item(7, projects=[]))
    (home / "r.md").write_text("From file\n", encoding="utf-8")
    r = run("library", "add", "rule", "--title", "T", "--file", "r.md", "--no-project")
    assert r.exit_code == 0, r.stderr
    assert "applies to no project yet" in r.stdout
    assert json.loads(post.calls.last.request.content) == {
        "kind": "rule", "title": "T", "body_md": "From file",
    }  # fmt: skip
    n = post.call_count
    assert "empty" in run("library", "add", "rule", "--title", "T", "--stdin", input=" \n").stderr
    assert "Give the text" in run("library", "add", "rule", "--title", "T", "-p", "m").stderr
    assert "Unknown kind" in run("library", "add", "idea", "--title", "T", "--stdin").stderr
    no_link = run("library", "add", "rule", "--title", "T", "--stdin", input="x")
    assert "No project linked" in no_link.stderr and no_link.exit_code == 1
    assert post.call_count == n


def test_edit_sends_base_hash_and_title(respx_mock: respx.MockRouter, run: Run) -> None:
    respx_mock.get(f"{API_URL}/library").respond(200, json=[item(3, "workflow")])
    patch = respx_mock.patch(f"{API_URL}/library/103").respond(200, json=item(3, "workflow"))
    r = run("library", "edit", "3", "--stdin", "--title", "New", input="New text\n")
    assert r.exit_code == 0, r.stderr
    assert "Updated orchestration 3." in r.stdout
    assert "sqr library diagram 3 --stdin" in r.stdout
    assert json.loads(patch.calls.last.request.content) == {
        "body_md": "New text", "base_hash": "h1h1h1h1", "title": "New",
    }  # fmt: skip


def test_edit_title_only_conflict_and_refusals(respx_mock: respx.MockRouter, run: Run) -> None:
    respx_mock.get(f"{API_URL}/library").respond(200, json=[item(3)])
    patch = respx_mock.patch(f"{API_URL}/library/103").respond(200, json=item(3))
    assert run("library", "edit", "3", "--title", "Only").exit_code == 0
    assert json.loads(patch.calls.last.request.content) == {"title": "Only"}
    assert "Give the text" in run("library", "edit", "3").stderr
    assert "empty" in run("library", "edit", "3", "--stdin", input="\n").stderr
    patch.respond(409, json={"detail": "The text changed meanwhile."})
    r = run("library", "edit", "3", "--stdin", input="x")
    assert r.exit_code == 1 and "changed meanwhile" in r.stderr


def test_use_rule_and_workflow(
    respx_mock: respx.MockRouter, run: Run, linked: Callable[[str], None]
) -> None:
    linked("maths")
    respx_mock.get(f"{API_URL}/library").respond(200, json=[item(1), item(2, "workflow")])
    rule = respx_mock.post(f"{API_URL}/projects/maths/library/rules").respond(200, json={})
    wf = respx_mock.put(f"{API_URL}/projects/maths/library/workflow").respond(200, json={})
    r = run("library", "use", "1")
    assert r.exit_code == 0, r.stderr
    assert "Rule 1 now applies to maths." in r.stdout
    assert json.loads(rule.calls.last.request.content) == {"item_id": 101}
    r = run("library", "use", "2", "--all-in-space")
    assert "Orchestration 2 now applies to maths." in r.stdout
    assert json.loads(wf.calls.last.request.content) == {
        "workflow_id": 102, "also_space_projects": True,
    }  # fmt: skip


def test_history_and_undo(respx_mock: respx.MockRouter, run: Run) -> None:
    respx_mock.get(f"{API_URL}/library").respond(200, json=[item(1)])
    ev = {
        "id": 12, "created_at": "2026-12-21T10:00:00Z", "kind": "edit", "item_id": 101,
        "item_number": 1, "item_title": "Item 1", "actor": "claude-a", "undone_at": None,
    }  # fmt: skip
    route = respx_mock.get(f"{API_URL}/library/events").respond(
        200, json=[ev, {**ev, "id": 11, "kind": "create", "undone_at": "2026-12-21T11:00:00Z"}]
    )
    r = run("library", "history", "1")
    assert r.exit_code == 0, r.stderr
    assert "#12  2026-12-21 10:00  edit  1  Item 1  by claude-a" in r.stdout
    assert "(undone)" in r.stdout and "sqr library undo <id>" in r.stdout
    assert route.calls.last.request.url.params["item_id"] == "101"
    undo = respx_mock.post(f"{API_URL}/library/events/12/undo").respond(200, json={})
    assert "Change 12 undone." in run("library", "undo", "12").stdout
    assert undo.called
    undo.respond(403, json={"detail": "An agent may undo only its own changes."})
    r = run("library", "undo", "12")
    assert r.exit_code == 1 and "only its own" in r.stderr
    route.respond(200, json=[])
    assert "No changes recorded." in run("library", "history").stdout


def test_show_marks_agent_changes(respx_mock: respx.MockRouter, run: Run) -> None:
    respx_mock.get(f"{API_URL}/library").respond(
        200, json=[item(1, agent_name="claude-a", needs_verify=True)]
    )
    assert "by claude-a, unverified" in run("library", "show", "1").stdout


# --- WSL ---------------------------------------------------------------------------------------


def test_os_name_wsl(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("sys.platform", "linux")
    monkeypatch.setattr("platform.release", lambda: "5.15.90.1-microsoft-standard-WSL2")
    assert activity.os_name() == "wsl"
    assert activity.client_header().endswith(" wsl")


def test_os_name_linux_and_proc_version(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr("sys.platform", "linux")
    monkeypatch.setattr("platform.release", lambda: "6.1.0-generic")
    real_open = open
    proc = tmp_path / "version"
    proc.write_text("Linux version 6.1 (gcc) #1 SMP Ubuntu", encoding="utf-8")

    def fake_open(path: Any, *a: Any, **k: Any) -> Any:
        return real_open(proc if path == "/proc/version" else path, *a, **k)

    monkeypatch.setattr("builtins.open", fake_open)
    assert activity.os_name() == "linux"
    proc.write_text("Linux version 5.15 microsoft-standard-WSL2", encoding="utf-8")
    assert activity.os_name() == "wsl"


def test_os_name_never_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("sys.platform", "linux")

    def boom() -> str:
        raise RuntimeError("no")

    monkeypatch.setattr("platform.release", boom)
    assert activity.os_name() == "linux"


def test_other_platforms_unchanged(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("sys.platform", "darwin")
    assert activity.os_name() == "darwin"
    monkeypatch.setattr("sys.platform", "win32")
    assert activity.os_name() == "windows"


# --- 0.3.0 #94: rules and workflows in a shared project ---

OWNER_ONLY = "Only the owner changes rules in a shared project. Propose it instead."


def test_editor_write_gets_the_propose_hint(
    respx_mock: respx.MockRouter, run: Run, linked: Callable[[str], None]
) -> None:
    linked("maths")
    respx_mock.post(f"{API_URL}/library").respond(
        403, json={"detail": OWNER_ONLY}, headers={"X-Sqr-Code": "owner_only"}
    )
    r = run("library", "add", "rule", "--title", "T", "--stdin", input="x\n")
    assert r.exit_code == 1
    assert OWNER_ONLY in r.stderr
    assert 'sqr propose rule "<title>" --body-file <file>' in r.stderr
    assert "sqr propose rule-change <n>" in r.stderr


def test_propose_rule(
    respx_mock: respx.MockRouter, run: Run, linked: Callable[[str], None]
) -> None:
    linked("maths")
    post = respx_mock.post(f"{API_URL}/projects/maths/proposals").respond(201, json={"id": 7})
    r = run("propose", "rule", "No prod data", "--body", "Never open it.", "--why", "Safety")
    assert r.exit_code == 0, r.stderr
    sent = json.loads(post.calls.last.request.content)
    assert sent["kind"] == "add_rule" and sent["why"] == "Safety"
    assert sent["payload"] == {"title": "No prod data", "body_md": "Never open it."}


def test_propose_rule_change(
    respx_mock: respx.MockRouter, run: Run, tmp_path: Path, linked: Callable[[str], None]
) -> None:
    linked("maths")
    respx_mock.get(f"{API_URL}/projects/maths/library").respond(
        200, json={"rules": [item(3)], "workflow": None, "workflows": []}
    )
    post = respx_mock.post(f"{API_URL}/projects/maths/proposals").respond(201, json={"id": 8})
    f = tmp_path / "r.md"
    f.write_text("New text\n", encoding="utf-8")
    r = run("propose", "rule-change", "3", "--body-file", str(f), "--why", "Clearer")
    assert r.exit_code == 0, r.stderr
    sent = json.loads(post.calls.last.request.content)
    assert sent["kind"] == "edit_library_item"
    assert sent["payload"] == {"item_id": 103, "body_md": "New text"}
    missing = run("propose", "rule-change", "9", "--body", "x", "--why", "y")
    assert missing.exit_code == 1 and "No rule number 9" in missing.stderr


def test_library_workflow_sets_my_own(
    respx_mock: respx.MockRouter, run: Run, linked: Callable[[str], None]
) -> None:
    linked("maths")
    respx_mock.get(f"{API_URL}/library").respond(200, json=[item(4, "workflow")])
    put = respx_mock.put(f"{API_URL}/projects/maths/library/workflow").respond(200, json={})
    r = run("library", "workflow", "4")
    assert r.exit_code == 0, r.stderr
    assert json.loads(put.calls.last.request.content) == {"workflow_id": 104}
    assert run("library", "workflow", "none").exit_code == 0
    assert json.loads(put.calls.last.request.content) == {"workflow_id": None}


def test_viewer_workflow_is_refused_clearly(
    respx_mock: respx.MockRouter, run: Run, linked: Callable[[str], None]
) -> None:
    linked("maths")
    respx_mock.put(f"{API_URL}/projects/maths/library/workflow").respond(
        403, json={"detail": "v"}, headers={"X-Sqr-Code": "viewer"}
    )
    r = run("library", "workflow", "none")
    assert r.exit_code == 1 and "You can only view this project." in r.stderr


def test_list_shows_workflows_by_person(
    respx_mock: respx.MockRouter, run: Run, linked: Callable[[str], None]
) -> None:
    linked("maths")
    wf = item(4, "workflow", title="Lead plus QA")
    respx_mock.get(f"{API_URL}/projects/maths/library").respond(
        200,
        json={
            "rules": [item(1)], "workflow": wf, "lines": 3, "chars": 20,
            "workflows": [
                {"user_id": 1, "user_name": "Tomas", "role": "owner", "mine": False,
                 "workflow": None},
                {"user_id": 2, "user_name": "Peter", "role": "editor", "mine": True,
                 "workflow": wf},
            ],
            "can_edit_rules": False, "can_propose_rules": True, "can_set_workflow": True,
        },
    )  # fmt: skip
    out = run("library", "list").stdout
    assert "Orchestration by person" in out
    assert "Tomas (owner): none" in out and "you (editor): Lead plus QA" in out
    assert "sqr propose rule" in out


def _shared_lib(respx_mock: respx.MockRouter, *, can_edit: bool) -> None:
    respx_mock.get(f"{API_URL}/projects/maths/library").respond(
        200,
        json={
            "rules": [item(1, title="Never look at production data")], "workflow": None,
            "workflows": [
                {"user_id": 1, "user_name": "Tomas", "role": "owner", "mine": False,
                 "workflow": None},
            ],
            "can_edit_rules": can_edit, "can_propose_rules": True, "can_set_workflow": True,
        },
    )  # fmt: skip


def test_editor_cannot_edit_owner_rule_by_number(
    respx_mock: respx.MockRouter, run: Run, linked: Callable[[str], None]
) -> None:
    linked("maths")
    _shared_lib(respx_mock, can_edit=False)
    own = respx_mock.get(f"{API_URL}/library").respond(200, json=[item(1, "workflow")])
    patch = respx_mock.patch(f"{API_URL}/library/101").respond(200, json=item(1, "workflow"))
    r = run("library", "edit", "1", "--stdin", input="x\n")
    assert r.exit_code == 1
    assert "only the owner changes rules" in r.stderr
    assert "sqr propose rule-change 1" in r.stderr
    assert not patch.called and not own.called
    # edit-text refuses the same way
    f = run("propose", "edit-text", "1", input="x\n")
    assert f.exit_code == 1 and not patch.called
    # --mine edits your own item
    mine = run("library", "edit", "1", "--stdin", "--mine", input="x\n")
    assert mine.exit_code == 0, mine.stderr
    assert patch.called and "owner sees" not in mine.stdout


def test_editor_can_edit_own_item_not_in_project_rules(
    respx_mock: respx.MockRouter, run: Run, linked: Callable[[str], None]
) -> None:
    linked("maths")
    _shared_lib(respx_mock, can_edit=False)
    respx_mock.get(f"{API_URL}/library").respond(200, json=[item(5, "workflow")])
    respx_mock.patch(f"{API_URL}/library/105").respond(200, json=item(5, "workflow"))
    assert run("library", "edit", "5", "--stdin", input="x\n").exit_code == 0


def test_owner_edits_rule_in_shared_project(
    respx_mock: respx.MockRouter, run: Run, linked: Callable[[str], None]
) -> None:
    linked("maths")
    _shared_lib(respx_mock, can_edit=True)
    respx_mock.get(f"{API_URL}/library").respond(200, json=[item(1)])
    respx_mock.patch(f"{API_URL}/library/101").respond(200, json=item(1))
    assert run("library", "edit", "1", "--stdin", input="x\n").exit_code == 0


def test_show_in_shared_project_uses_the_project_rule(
    respx_mock: respx.MockRouter, run: Run, linked: Callable[[str], None]
) -> None:
    linked("maths")
    _shared_lib(respx_mock, can_edit=False)
    respx_mock.get(f"{API_URL}/library").respond(200, json=[item(1, "workflow", title="Mine")])
    out = run("library", "show", "1").stdout
    assert "Never look at production data" in out and "Mine" not in out
    assert "Mine" in run("library", "show", "1", "--mine").stdout


def test_list_header_names_the_owner(
    respx_mock: respx.MockRouter, run: Run, linked: Callable[[str], None]
) -> None:
    linked("maths")
    _shared_lib(respx_mock, can_edit=False)
    assert "Rules (Tomas's library, numbers are the owner's)" in run("library", "list").stdout


def test_propose_names_the_owner_in_a_shared_project(
    respx_mock: respx.MockRouter, run: Run, linked: Callable[[str], None]
) -> None:
    linked("maths")
    respx_mock.get(f"{API_URL}/projects/maths/members").respond(
        200,
        json={"my_role": "editor", "owner": {"user_id": 1, "name": "Tomas"},
              "members": [{"user_id": 2, "name": "Peter", "role": "editor"}]},
    )  # fmt: skip
    respx_mock.post(f"{API_URL}/projects/maths/proposals").respond(201, json={"id": 7})
    r = run("propose", "rule", "T", "--body", "b", "--why", "w")
    assert "stashed for Tomas's review" in r.stdout


# --- 0.4.0 #83: "Agent orchestration" is the name; `workflow` stays as an alias ---


def test_add_orchestration_sends_the_internal_kind(respx_mock: respx.MockRouter, run: Run) -> None:
    post = respx_mock.post(f"{API_URL}/library").respond(201, json=item(6, "workflow"))
    r = run("library", "add", "orchestration", "--title", "Flow", "--stdin", "-p", "maths",
            input="Lead agent plus QA.\n")  # fmt: skip
    assert r.exit_code == 0, r.stderr
    assert "Added orchestration 6." in r.stdout and "workflow" not in r.stdout
    assert "sqr library diagram 6 --stdin" in r.stdout
    assert json.loads(post.calls.last.request.content)["kind"] == "workflow"


def test_workflow_alias_still_adds_and_sets(
    respx_mock: respx.MockRouter, run: Run, linked: Callable[[str], None]
) -> None:
    linked("maths")
    post = respx_mock.post(f"{API_URL}/library").respond(201, json=item(6, "workflow"))
    r = run("library", "add", "workflow", "--title", "Flow", "--stdin", input="Text.\n")
    assert r.exit_code == 0, r.stderr
    assert json.loads(post.calls.last.request.content)["kind"] == "workflow"
    respx_mock.get(f"{API_URL}/library").respond(200, json=[item(4, "workflow")])
    put = respx_mock.put(f"{API_URL}/projects/maths/library/workflow").respond(200, json={})
    assert run("library", "workflow", "4").exit_code == 0
    r = run("library", "orchestration", "4")
    assert r.exit_code == 0 and "Orchestration 4 is now your orchestration" in r.stdout
    assert json.loads(put.calls.last.request.content) == {"workflow_id": 104}
