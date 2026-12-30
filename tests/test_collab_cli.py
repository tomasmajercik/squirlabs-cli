"""0.3.0 collaboration commands: share, members, invites, team, --for, wait-on, board."""

import json
from collections.abc import Callable

import httpx
import pytest
import respx
from typer.testing import Result

from tests.conftest import AGENT_TOKEN, API_URL, OWNER_TOKEN

pytestmark = pytest.mark.usefixtures("logged_in")

Run = Callable[..., Result]

TOMAS = {"user_id": 1, "name": "Tomáš", "email": "tomas@x.sk", "role": "owner", "joined_at": "x"}
PETER = {"user_id": 2, "name": "Peter", "email": "peter@x.sk", "role": "editor", "joined_at": "x"}
JANA = {
    "user_id": 3,
    "name": "Jana",
    "email": "jana@x.sk",
    "role": "viewer",
    "last_active_at": None,
}
PETRA = {"user_id": 4, "name": "Petra", "email": "peter@y.sk", "role": "editor", "joined_at": "x"}


def _members(**kw: object) -> dict[str, object]:
    base = {
        "my_role": "owner",
        "editor_approval": "off",
        "owner": TOMAS,
        "members": [PETER, JANA],
        "invites": [],
    }
    return {**base, **kw}


def _mock_members(respx_mock: respx.MockRouter, data: dict | None = None) -> respx.Route:
    return respx_mock.get(f"{API_URL}/projects/platooning/members").mock(
        return_value=httpx.Response(200, json=data or _members())
    )


def _me(
    respx_mock: respx.MockRouter, email: str = "tomas@x.sk", name: str | None = "Tomáš"
) -> None:
    respx_mock.get(f"{API_URL}/auth/me").mock(
        return_value=httpx.Response(200, json={"email": email, "display_name": name})
    )


def _task(**kw: object) -> dict[str, object]:
    base: dict[str, object] = {
        "id": 120,
        "number": 12,
        "project_id": 1,
        "subgoal_id": None,
        "title": "Read",
        "column": "todo",
        "position": 0,
    }
    return {**base, **kw}


def _tasks(respx_mock: respx.MockRouter, tasks: list[dict] | None = None) -> respx.Route:
    return respx_mock.get(f"{API_URL}/projects/platooning/tasks").mock(
        return_value=httpx.Response(
            200,
            json=tasks
            or [_task(), _task(id=150, number=15, title="Wheel rig", responsible_name="Peter")],
        )
    )


@pytest.fixture(autouse=True)
def _linked(linked: Callable[[str], None]) -> None:
    linked("platooning")


# --- share ---------------------------------------------------------------------------------


def test_share_invites_with_user_token(respx_mock: respx.MockRouter, run: Run) -> None:
    route = respx_mock.post(f"{API_URL}/projects/platooning/invites").mock(
        return_value=httpx.Response(
            201,
            json={"id": 5, "email": "jana@x.sk", "role": "editor", "has_account": True},
        )
    )
    r = run("share", "jana@x.sk")
    assert r.exit_code == 0, r.stderr
    assert "Invited jana@x.sk as editor." in r.stdout
    assert json.loads(route.calls.last.request.content) == {"email": "jana@x.sk", "role": "editor"}
    assert route.calls.last.request.headers["Authorization"] == f"Bearer {OWNER_TOKEN}"


def test_share_viewer_and_existing_invite_updated(respx_mock: respx.MockRouter, run: Run) -> None:
    route = respx_mock.post(f"{API_URL}/projects/platooning/invites").mock(
        return_value=httpx.Response(
            200, json={"id": 5, "email": "a@b.sk", "role": "viewer", "has_account": False}
        )
    )
    r = run("share", "a@b.sk", "--role", "viewer")
    assert r.exit_code == 0, r.stderr
    assert "Updated the invite for a@b.sk as viewer." in r.stdout
    assert "no account yet" in r.stdout
    assert json.loads(route.calls.last.request.content)["role"] == "viewer"


def test_share_bad_role_and_nothing_to_do(run: Run) -> None:
    assert run("share", "a@b.sk", "--role", "boss").exit_code == 1
    r = run("share")
    assert r.exit_code == 1
    assert "--approval" in r.stderr


def test_share_approval(respx_mock: respx.MockRouter, run: Run) -> None:
    route = respx_mock.patch(f"{API_URL}/projects/platooning/sharing").mock(
        return_value=httpx.Response(200, json={})
    )
    r = run("share", "--approval", "goals")
    assert r.exit_code == 0, r.stderr
    assert "Approval is goals" in r.stdout
    assert json.loads(route.calls.last.request.content) == {"editor_approval": "goals"}
    assert route.calls.last.request.headers["Authorization"] == f"Bearer {OWNER_TOKEN}"
    assert run("share", "--approval", "maybe").exit_code == 1


def test_share_agent_refused_hint(
    respx_mock: respx.MockRouter, run: Run, monkeypatch: pytest.MonkeyPatch
) -> None:
    respx_mock.post(f"{API_URL}/projects/platooning/invites").mock(
        return_value=httpx.Response(403, json={"detail": "Agents can't change sharing."})
    )
    r = run("--as-me", "share", "a@b.sk")
    assert r.exit_code == 1
    assert "Agents can't change sharing." in r.stderr


# --- members -------------------------------------------------------------------------------


def test_members_list(respx_mock: respx.MockRouter, run: Run) -> None:
    data = _members(
        invites=[{"id": 9, "email": "new@x.sk", "role": "viewer", "created_at": "x"}],
    )
    route = _mock_members(respx_mock, data)
    r = run("members")
    assert r.exit_code == 0, r.stderr
    for text in ("Tomáš", "owner", "Peter", "editor", "Jana", "viewer", "new@x.sk", "pending"):
        assert text in r.stdout
    assert "Approval: off" in r.stdout
    assert route.calls.last.request.headers["Authorization"] == f"Bearer {OWNER_TOKEN}"


def test_members_role_by_name_email_and_local_part(respx_mock: respx.MockRouter, run: Run) -> None:
    _mock_members(respx_mock)
    route = respx_mock.patch(f"{API_URL}/projects/platooning/members/3").mock(
        return_value=httpx.Response(200, json={})
    )
    for who in ("jana", "JANA@x.sk", "Jana"):
        r = run("members", "role", who, "editor")
        assert r.exit_code == 0, r.stderr
        assert json.loads(route.calls.last.request.content) == {"role": "editor"}
    assert route.call_count == 3


def test_members_role_ambiguous_lists_matches(respx_mock: respx.MockRouter, run: Run) -> None:
    # "peter" is the name of one and the e-mail local part of another
    data = _members(members=[PETER, {**PETRA, "email": "peter@y.sk"}])
    _mock_members(respx_mock, data)
    r = run("members", "role", "peter", "viewer")
    assert r.exit_code == 1
    assert "more than one person" in r.stderr
    assert "peter@x.sk" in r.stderr and "peter@y.sk" in r.stderr


def test_members_role_unknown_and_owner(respx_mock: respx.MockRouter, run: Run) -> None:
    _mock_members(respx_mock)
    r = run("members", "role", "nobody", "editor")
    assert r.exit_code == 1
    assert "No one matches" in r.stderr and "Peter" in r.stderr
    # the owner is not in the members pool: not found, so nothing is sent
    assert run("members", "role", "Tomáš", "editor").exit_code == 1
    assert run("members", "role", "jana", "boss").exit_code == 1


def test_members_remove_and_revoke_invite(respx_mock: respx.MockRouter, run: Run) -> None:
    data = _members(invites=[{"id": 9, "email": "new@x.sk", "role": "viewer", "created_at": "x"}])
    _mock_members(respx_mock, data)
    rm = respx_mock.delete(f"{API_URL}/projects/platooning/members/2").mock(
        return_value=httpx.Response(204)
    )
    revoke = respx_mock.delete(f"{API_URL}/invites/9").mock(return_value=httpx.Response(204))
    r = run("members", "remove", "peter@x.sk", "-y")
    assert r.exit_code == 0, r.stderr
    assert "Peter is no longer in platooning" in r.stdout
    assert rm.called
    r = run("members", "remove", "new@x.sk")
    assert r.exit_code == 0, r.stderr
    assert "withdrawn" in r.stdout
    assert revoke.called


def test_members_remove_asks(respx_mock: respx.MockRouter, run: Run) -> None:
    _mock_members(respx_mock)
    rm = respx_mock.delete(f"{API_URL}/projects/platooning/members/2").mock(
        return_value=httpx.Response(204)
    )
    assert run("members", "remove", "peter", input="n\n").exit_code == 1
    assert not rm.called


def test_leave_uses_me(respx_mock: respx.MockRouter, run: Run) -> None:
    _mock_members(respx_mock, _members(my_role="editor", invites=[]))
    _me(respx_mock, "peter@x.sk", "Peter")
    route = respx_mock.delete(f"{API_URL}/projects/platooning/members/2").mock(
        return_value=httpx.Response(204)
    )
    r = run("leave", "-y")
    assert r.exit_code == 0, r.stderr
    assert "You left platooning." in r.stdout
    assert route.called


def test_leave_owner_refused(respx_mock: respx.MockRouter, run: Run) -> None:
    _mock_members(respx_mock)
    r = run("leave", "-y")
    assert r.exit_code == 1
    assert "You own this project." in r.stderr


# --- invites -------------------------------------------------------------------------------


def test_invites_list_accept_decline(respx_mock: respx.MockRouter, run: Run) -> None:
    respx_mock.get(f"{API_URL}/invites").mock(
        return_value=httpx.Response(
            200,
            json=[
                {
                    "id": 7,
                    "project_name": "Platooning",
                    "owner_name": "Tomáš",
                    "owner_email": "tomas@x.sk",
                    "role": "editor",
                    "created_at": "x",
                }
            ],
        )
    )
    r = run("invites")
    assert r.exit_code == 0, r.stderr
    assert "Platooning" in r.stdout and "Tomáš" in r.stdout and "sqr invites accept" in r.stdout
    acc = respx_mock.post(f"{API_URL}/invites/7/accept").mock(
        return_value=httpx.Response(200, json={"slug": "platooning-2"})
    )
    r = run("invites", "accept", "7")
    assert r.exit_code == 0, r.stderr
    assert "platooning-2" in r.stdout
    assert acc.calls.last.request.headers["Authorization"] == f"Bearer {OWNER_TOKEN}"
    dec = respx_mock.post(f"{API_URL}/invites/7/decline").mock(return_value=httpx.Response(204))
    assert run("invites", "decline", "7").exit_code == 0
    assert dec.called


def test_invites_empty(respx_mock: respx.MockRouter, run: Run) -> None:
    respx_mock.get(f"{API_URL}/invites").mock(return_value=httpx.Response(200, json=[]))
    r = run("invites")
    assert "No invitations waiting." in r.stdout


# --- team ----------------------------------------------------------------------------------


def test_team_view(respx_mock: respx.MockRouter, run: Run) -> None:
    route = respx_mock.get(f"{API_URL}/projects/platooning/team").mock(
        return_value=httpx.Response(
            200,
            json={
                "since": "2026-12-20T10:00:00+00:00",
                "people": [
                    {
                        "user_id": 3,
                        "name": "Jana",
                        "agents": ["claude@jana-mbp"],
                        "done": [{"id": 1, "number": 12, "title": "Map"}],
                        "answers": [
                            {"task": {"id": 2, "number": 9, "title": "q"}, "answer_line": "A"}
                        ],
                        "rule_changes": [],
                        "for_team": "API changed",
                        "for_team_hash": "abc1234",
                    }
                ],
                "dont_touch": [
                    {
                        "task": {"id": 3, "number": 15, "title": "Rig"},
                        "person": "Peter",
                        "files": ["rig/a.py"],
                    }
                ],
                "unblocked": [
                    {
                        "task": {"id": 4, "number": 7, "title": "Mine"},
                        "waited_on": {"id": 3, "number": 15, "title": "Rig"},
                        "by": "Peter",
                    }
                ],
                "pending_approval": 2,
            },
        )
    )
    r = run("team", "--since", "2026-12-20")
    assert r.exit_code == 0, r.stderr
    assert route.calls.last.request.url.params["since"] == "2026-12-20"
    assert route.calls.last.request.headers["Authorization"] == f"Bearer {AGENT_TOKEN}"
    for text in ("Jana (claude@jana-mbp)", "#12 Map", "answered  #9", "API changed", "abc1234"):
        assert text in r.stdout
    assert "Ready now" in r.stdout and "#7 Mine: #15 (Peter) is done" in r.stdout
    assert "#15 Rig (Peter): rig/a.py" in r.stdout
    assert "2 waiting for the owner's approval." in r.stdout


def test_team_nothing_and_bad_date(respx_mock: respx.MockRouter, run: Run) -> None:
    respx_mock.get(f"{API_URL}/projects/platooning/team").mock(
        return_value=httpx.Response(200, json={"since": None, "people": []})
    )
    assert "Nothing new from your team." in run("team").stdout
    assert run("team", "--since", "yesterday").exit_code == 1


# --- --for, goals, wait-on -------------------------------------------------------------------


def test_task_add_for_person_vs_assignee(respx_mock: respx.MockRouter, run: Run) -> None:
    _mock_members(respx_mock)
    respx_mock.get(f"{API_URL}/projects/platooning/subgoals").mock(
        return_value=httpx.Response(200, json=[])
    )
    route = respx_mock.post(f"{API_URL}/projects/platooning/tasks").mock(
        return_value=httpx.Response(201, json=_task())
    )
    assert run("task", "add", "x", "--for", "jana").exit_code == 0
    body = json.loads(route.calls.last.request.content)
    assert body["responsible_user_id"] == 3 and "assignee" not in body
    assert run("task", "add", "x", "--for", "agent").exit_code == 0
    body = json.loads(route.calls.last.request.content)
    assert body["assignee"] == "agent" and "responsible_user_id" not in body
    assert run("task", "add", "x", "--for", "inherit").exit_code == 1


def test_task_add_for_me(respx_mock: respx.MockRouter, run: Run) -> None:
    _mock_members(respx_mock)
    _me(respx_mock, "peter@x.sk", "Peter")
    respx_mock.get(f"{API_URL}/projects/platooning/subgoals").mock(
        return_value=httpx.Response(200, json=[])
    )
    route = respx_mock.post(f"{API_URL}/projects/platooning/tasks").mock(
        return_value=httpx.Response(201, json=_task())
    )
    assert run("task", "add", "x", "--for", "me").exit_code == 0
    assert json.loads(route.calls.last.request.content)["responsible_user_id"] == 2


def test_task_edit_for_person_and_inherit(respx_mock: respx.MockRouter, run: Run) -> None:
    _mock_members(respx_mock)
    _tasks(respx_mock)
    route = respx_mock.patch(f"{API_URL}/tasks/120").mock(
        return_value=httpx.Response(200, json=_task())
    )
    assert run("task", "edit", "12", "--for", "Peter").exit_code == 0
    assert json.loads(route.calls.last.request.content) == {"responsible_user_id": 2}
    assert run("task", "edit", "12", "--for", "inherit").exit_code == 0
    assert json.loads(route.calls.last.request.content) == {"responsible_user_id": None}
    assert run("task", "edit", "12", "--for", "human").exit_code == 0
    assert json.loads(route.calls.last.request.content) == {"assignee": "human"}


def test_goal_add_for_and_owner(respx_mock: respx.MockRouter, run: Run) -> None:
    _mock_members(respx_mock)
    add = respx_mock.post(f"{API_URL}/projects/platooning/subgoals").mock(
        return_value=httpx.Response(201, json={"id": 8, "number": 3})
    )
    r = run("goal", "add", "Locate", "--for", "jana@x.sk")
    assert r.exit_code == 0, r.stderr
    assert json.loads(add.calls.last.request.content)["responsible_user_id"] == 3
    respx_mock.get(f"{API_URL}/projects/platooning/subgoals").mock(
        return_value=httpx.Response(200, json=[{"id": 8, "number": 3, "title": "Locate"}])
    )
    patch = respx_mock.patch(f"{API_URL}/subgoals/8").mock(
        return_value=httpx.Response(200, json={"id": 8, "number": 3})
    )
    r = run("goal", "owner", "3", "Peter")
    assert r.exit_code == 0, r.stderr
    assert "Goal 3 is now Peter's." in r.stdout
    assert json.loads(patch.calls.last.request.content) == {"responsible_user_id": 2}


def test_wait_on_add_and_remove(respx_mock: respx.MockRouter, run: Run) -> None:
    _tasks(respx_mock)
    add = respx_mock.post(f"{API_URL}/tasks/120/waits-on").mock(
        return_value=httpx.Response(200, json=_task())
    )
    r = run("task", "wait-on", "12", "#15")
    assert r.exit_code == 0, r.stderr
    assert "#12 now waits on #15" in r.stdout
    assert json.loads(add.calls.last.request.content) == {"task_id": 150}
    rm = respx_mock.delete(f"{API_URL}/tasks/120/waits-on/150").mock(
        return_value=httpx.Response(200, json=_task())
    )
    r = run("task", "wait-on", "12", "15", "--remove")
    assert "#12 no longer waits on #15" in r.stdout
    assert rm.called
    assert run("task", "wait-on", "12", "12").exit_code == 1


def test_task_show_collab_fields(respx_mock: respx.MockRouter, run: Run) -> None:
    _tasks(respx_mock)
    _mock_members(respx_mock)
    detail = _task(
        responsible_name="Jana",
        responsible_inherited=True,
        waits_on=[
            {
                "task_id": 150,
                "number": 15,
                "title": "Wheel rig",
                "column": "in_progress",
                "responsible_name": "Peter",
            }
        ],
        blocking=[
            {
                "task_id": 160,
                "number": 20,
                "title": "Ship",
                "column": "todo",
                "responsible_name": None,
            }
        ],
        events=[
            {
                "id": 1,
                "kind": "create",
                "agent_id": 4,
                "agent_name": "claude@jana-mbp",
                "user_name": "Jana",
                "created_at": "2026-12-20T10:00:00+00:00",
                "after_json": {"title": "Read", "column": "todo"},
            },
            {
                "id": 2,
                "kind": "move",
                "agent_id": None,
                "user_name": "Tomáš",
                "created_at": "2026-12-20T11:00:00+00:00",
                "before_json": {"column": "todo"},
                "after_json": {"column": "done"},
            },
        ],
    )
    respx_mock.get(f"{API_URL}/tasks/120").mock(return_value=httpx.Response(200, json=detail))
    r = run("task", "show", "12")
    assert r.exit_code == 0, r.stderr
    assert "responsible Jana  (from the goal)" in r.stdout
    assert "waits on   #15 Wheel rig (Peter, in_progress)" in r.stdout
    assert "blocking   #20 Ship (todo)" in r.stdout
    assert "Jana · claude@jana-mbp" in r.stdout
    assert "Tomáš" in r.stdout


# --- 202 and 403 -------------------------------------------------------------------------------


PENDING = {"pending_approval": True, "proposal_id": 31, "detail": "Sent to Tomáš for approval."}


def test_202_on_every_task_write(respx_mock: respx.MockRouter, run: Run) -> None:
    _tasks(respx_mock)
    respx_mock.get(f"{API_URL}/projects/platooning/subgoals").mock(
        return_value=httpx.Response(200, json=[])
    )
    respx_mock.post(f"{API_URL}/projects/platooning/tasks").mock(
        return_value=httpx.Response(202, json=PENDING)
    )
    respx_mock.patch(f"{API_URL}/tasks/120").mock(return_value=httpx.Response(202, json=PENDING))
    respx_mock.delete(f"{API_URL}/tasks/120").mock(return_value=httpx.Response(202, json=PENDING))
    respx_mock.post(f"{API_URL}/tasks/120/waits-on").mock(
        return_value=httpx.Response(202, json=PENDING)
    )
    for args in (
        ("task", "add", "x"),
        ("task", "mv", "12", "done"),
        ("task", "edit", "12", "--title", "y"),
        ("task", "rm", "12"),
        ("task", "wait-on", "12", "15"),
        ("--as-me", "task", "verify", "12"),
    ):
        r = run(*args)
        assert r.exit_code == 0, (args, r.stderr)
        assert "Sent to Tomáš for approval (proposal 31)." in r.stdout, args


def test_403_hints_by_code(respx_mock: respx.MockRouter, run: Run) -> None:
    _tasks(respx_mock)
    route = respx_mock.patch(f"{API_URL}/tasks/120")
    route.mock(
        return_value=httpx.Response(403, json={"detail": "x"}, headers={"X-Sqr-Code": "viewer"})
    )
    r = run("task", "mv", "12", "done")
    assert r.exit_code == 1
    assert "You can only view this project." in r.stderr
    route.mock(
        return_value=httpx.Response(
            403,
            json={"detail": "The owner approves goal changes in this project. Propose it instead."},
            headers={"X-Sqr-Code": "approval_required"},
        )
    )
    r = run("task", "mv", "12", "done")
    assert r.exit_code == 1
    assert "Propose it instead" in r.stderr and "sqr propose" in r.stderr
    route.mock(
        return_value=httpx.Response(
            403, json={"detail": "Only the owner"}, headers={"X-Sqr-Code": "owner_only"}
        )
    )
    respx_mock.get(f"{API_URL}/projects/platooning").mock(
        return_value=httpx.Response(200, json={"owner_name": "Tomáš"})
    )
    r = run("task", "mv", "12", "done")
    assert "Only the owner (Tomáš) can do this." in r.stderr


def test_old_server_404(respx_mock: respx.MockRouter, run: Run) -> None:
    respx_mock.get(f"{API_URL}/projects/platooning/members").mock(
        return_value=httpx.Response(404, json={"detail": "Not Found"})
    )
    r = run("members")
    assert r.exit_code == 1
    assert "This needs a 0.3.0 server." in r.stderr
    _tasks(respx_mock)
    respx_mock.post(f"{API_URL}/tasks/120/waits-on").mock(
        return_value=httpx.Response(404, json={"detail": "Not Found"})
    )
    assert "This needs a 0.3.0 server." in run("task", "wait-on", "12", "15").stderr


# --- board, overview, init ---------------------------------------------------------------------


def test_board_mine_param(respx_mock: respx.MockRouter, run: Run) -> None:
    route = respx_mock.get(f"{API_URL}/projects/platooning/tasks").mock(
        return_value=httpx.Response(200, json=[_task()])
    )
    respx_mock.get(f"{API_URL}/projects/platooning/subgoals").mock(
        return_value=httpx.Response(200, json=[])
    )
    r = run("board", "--mine")
    assert r.exit_code == 0, r.stderr
    assert route.calls.last.request.url.params["mine"] == "true"
    assert "#12" in r.stdout


def test_board_names_on_other_peoples_tasks(respx_mock: respx.MockRouter, run: Run) -> None:
    mine = [_task(responsible_name="Tomáš")]
    everyone = [*mine, _task(id=150, number=15, title="Wheel rig", responsible_name="Peter")]

    def answer(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=mine if request.url.params.get("mine") else everyone)

    respx_mock.get(f"{API_URL}/projects/platooning/tasks").mock(side_effect=answer)
    respx_mock.get(f"{API_URL}/projects/platooning/subgoals").mock(
        return_value=httpx.Response(200, json=[])
    )
    _mock_members(respx_mock)
    r = run("board")
    assert r.exit_code == 0, r.stderr
    assert "Wheel rig  (Peter)" in r.stdout
    assert "(Tomáš)" not in r.stdout


def test_board_unshared_has_no_names(respx_mock: respx.MockRouter, run: Run) -> None:
    respx_mock.get(f"{API_URL}/projects/platooning/tasks").mock(
        return_value=httpx.Response(200, json=[_task(responsible_name="Tomáš")])
    )
    respx_mock.get(f"{API_URL}/projects/platooning/subgoals").mock(
        return_value=httpx.Response(200, json=[])
    )
    _mock_members(respx_mock, _members(members=[]))
    assert "(Tomáš)" not in run("board").stdout


def test_overview_shared_group(respx_mock: respx.MockRouter, run: Run) -> None:
    row = {
        "slug": "platooning",
        "name": "P",
        "active_subgoal": None,
        "last_session": None,
        "my_role": "editor",
        "owner_name": "Tomáš",
    }
    respx_mock.get(f"{API_URL}/overview").mock(
        return_value=httpx.Response(
            200,
            json={
                "totals": {"spaces": 0, "projects": 0, "questions": 0},
                "spaces": [],
                "shared_projects": [row],
            },
        )
    )
    r = run()
    assert r.exit_code == 0, r.stderr
    assert "SHARED WITH YOU" in r.stdout
    assert "platooning" in r.stdout and "(Tomáš, editor)" in r.stdout
    assert "No spaces yet" not in r.stdout


def test_init_links_a_shared_project(respx_mock: respx.MockRouter, run: Run) -> None:
    respx_mock.get(f"{API_URL}/spaces").mock(
        return_value=httpx.Response(200, json=[{"id": 4, "name": "School", "rules_md": ""}])
    )
    respx_mock.get(f"{API_URL}/projects", params={"space_id": "4"}).mock(
        return_value=httpx.Response(200, json=[])
    )
    respx_mock.get(f"{API_URL}/projects").mock(
        return_value=httpx.Response(
            200,
            json=[
                {
                    "id": 9,
                    "slug": "platooning",
                    "name": "P",
                    "my_role": "editor",
                    "owner_name": "Tomáš",
                }
            ],
        )
    )
    respx_mock.post(f"{API_URL}/projects/platooning/linked").mock(return_value=httpx.Response(204))
    create = respx_mock.post(f"{API_URL}/projects")
    r = run("init", "--project", "platooning", "--force", "-y")
    assert r.exit_code == 0, r.stderr
    assert "shared with you; linking to it" in r.stdout
    assert not create.called


def test_init_links_a_shared_project_without_spaces(respx_mock: respx.MockRouter, run: Run) -> None:
    """A member with no space links the shared project (the line `invites accept` prints)."""
    spaces = respx_mock.get(f"{API_URL}/spaces").mock(return_value=httpx.Response(200, json=[]))
    respx_mock.get(f"{API_URL}/projects").mock(
        return_value=httpx.Response(
            200,
            json=[
                {"id": 9, "slug": "platooning", "name": "P", "my_role": "editor", "owner_name": "T"}
            ],
        )
    )
    respx_mock.post(f"{API_URL}/projects/platooning/linked").mock(return_value=httpx.Response(204))
    r = run("init", "--project", "platooning", "--force", "-y")
    assert r.exit_code == 0, r.stderr
    assert "shared with you; linking to it" in r.stdout
    assert not spaces.called


def test_init_lists_shared_projects_interactively(
    respx_mock: respx.MockRouter, run: Run, monkeypatch: pytest.MonkeyPatch
) -> None:
    from sqr.commands import setup as setup_cmd

    monkeypatch.setattr(setup_cmd, "_stdin_is_tty", lambda: True)
    spaces = respx_mock.get(f"{API_URL}/spaces").mock(
        return_value=httpx.Response(200, json=[{"id": 4, "name": "School", "rules_md": ""}])
    )
    respx_mock.get(f"{API_URL}/projects").mock(
        return_value=httpx.Response(
            200,
            json=[
                {"id": 1, "slug": "maths", "name": "M", "my_role": "owner"},
                {
                    "id": 9,
                    "slug": "platooning",
                    "name": "P",
                    "my_role": "viewer",
                    "owner_name": "Tomáš",
                },
            ],
        )
    )
    respx_mock.post(f"{API_URL}/projects/platooning/linked").mock(return_value=httpx.Response(204))
    r = run("init", "--force", input="platooning\nn\n")
    assert r.exit_code == 0, r.stderr
    assert "platooning (shared by Tomáš, viewer)" in r.stdout
    assert "maths" in r.stdout
    assert "Space (existing" not in r.stdout  # no space question for a shared project
    assert not spaces.called


def test_version() -> None:
    from sqr import __version__

    assert __version__ == "0.4.0"


def test_task_change_proposal_summary() -> None:
    from sqr import checkin_view

    p = {
        "kind": "task_change",
        "payload_json": {"op": "move", "summary": 'Move task #52 "Rig" to done'},
        "user_name": "Peter",
    }
    assert checkin_view.proposal_summary(p) == 'move task #52 "Rig" to done (by Peter)'
    assert checkin_view.proposal_summary(
        {"kind": "task_change", "payload_json": {"op": "edit"}}
    ) == ("edit a task")


def test_task_show_describes_dependency_and_responsible_events(
    respx_mock: respx.MockRouter, run: Run
) -> None:
    _tasks(respx_mock)
    _mock_members(respx_mock)

    def ev(i: int, before: dict, after: dict) -> dict:
        return {
            "id": i, "kind": "edit", "agent_id": None, "user_name": "Tomáš",
            "created_at": "2026-12-20T10:00:00+00:00",
            "before_json": before, "after_json": after,
        }  # fmt: skip

    detail = _task(
        events=[
            ev(1, {"waits_on": []}, {"waits_on": [150]}),
            ev(2, {"waits_on": [150]}, {"waits_on": [999]}),
            ev(3, {"responsible_user_id": None}, {"responsible_user_id": TOMAS["user_id"]}),
            ev(4, {"responsible_user_id": TOMAS["user_id"]}, {"responsible_user_id": None}),
        ]
    )
    respx_mock.get(f"{API_URL}/tasks/120").mock(return_value=httpx.Response(200, json=detail))
    out = run("task", "show", "12").stdout
    assert "waits on #15 added" in out
    assert "waits on #15 removed" in out and "waits on task id 999 added" in out
    assert f"responsible: {TOMAS['name']}" in out
    assert "responsible: inherit from goal" in out
