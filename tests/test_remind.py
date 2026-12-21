"""sqr remind."""

import json
from collections.abc import Callable
from datetime import datetime, timedelta

import httpx
import pytest
import respx
import typer
from typer.testing import Result

from sqr.commands.remind import parse_at, parse_in
from tests.conftest import API_URL

pytestmark = pytest.mark.usefixtures("logged_in")

Run = Callable[..., Result]
NOW = datetime.fromisoformat("2026-12-21T10:00:00+01:00")
URL = f"{API_URL}/projects/maths/reminders"


def _rem(n: int, text: str, at: str, **extra: object) -> dict[str, object]:
    return {
        "id": n * 10, "number": n, "project_slug": "maths", "text": text, "due_at": at,
        "done_at": None, "created_at": at, "created_by": "you", "due": False, **extra,
    }  # fmt: skip


def test_parse_at() -> None:
    assert parse_at("2027-01-31 14:30", NOW).replace(tzinfo=None) == datetime(2027, 1, 31, 14, 30)
    assert parse_at("2027-01-31", NOW).replace(tzinfo=None) == datetime(2027, 1, 31, 9, 0)
    assert parse_at("2027-01-31T08:05", NOW).hour == 8
    assert parse_at("2027-01-31", NOW).tzinfo is not None


def test_parse_at_clock_today_or_tomorrow() -> None:
    assert parse_at("14:30", NOW).replace(tzinfo=None) == datetime(2026, 12, 21, 14, 30)
    assert parse_at("9:00", NOW).replace(tzinfo=None) == datetime(2026, 12, 22, 9, 0)


@pytest.mark.parametrize(
    "bad", ["tomorrow", "31.1.2027", "2027-13-01", "25:00", "2027-01-31 99:00", ""]
)
def test_parse_at_bad(bad: str) -> None:
    with pytest.raises(typer.Exit):
        parse_at(bad, NOW)


def test_parse_in() -> None:
    assert parse_in("30m", NOW) == NOW + timedelta(minutes=30)
    assert parse_in("2h", NOW) == NOW + timedelta(hours=2)
    assert parse_in("3d", NOW) == NOW + timedelta(days=3)
    assert parse_in("1d2h", NOW) == NOW + timedelta(days=1, hours=2)


@pytest.mark.parametrize("bad", ["", "5", "h", "2x", "0m", "-3h", "2 hours"])
def test_parse_in_bad(bad: str) -> None:
    with pytest.raises(typer.Exit):
        parse_in(bad, NOW)


def test_add_at(respx_mock: respx.MockRouter, run: Run, linked: Callable[[str], None]) -> None:
    linked("maths")
    route = respx_mock.post(URL).mock(
        return_value=httpx.Response(201, json=_rem(4, "Renew", "2027-01-31T09:00:00+01:00"))
    )
    r = run("remind", "Renew the domain", "--at", "2027-01-31 14:30")
    assert r.exit_code == 0, r.stderr
    assert "r4" in r.stdout and "2027-01-31 14:30" in r.stdout
    body = json.loads(route.calls.last.request.content)
    assert body["text"] == "Renew the domain"
    due = datetime.fromisoformat(body["due_at"])
    assert due.tzinfo is not None
    assert due.replace(tzinfo=None) == datetime(2027, 1, 31, 14, 30)


def test_add_in_and_unquoted_words(
    respx_mock: respx.MockRouter, run: Run, linked: Callable[[str], None]
) -> None:
    linked("maths")
    route = respx_mock.post(URL).mock(
        return_value=httpx.Response(201, json=_rem(1, "x", "2027-01-31T09:00:00+01:00"))
    )
    r = run("remind", "call", "the", "tutor", "--in", "2h", "-p", "maths")
    assert r.exit_code == 0, r.stderr
    body = json.loads(route.calls.last.request.content)
    assert body["text"] == "call the tutor"
    delta = datetime.fromisoformat(body["due_at"]) - datetime.now().astimezone()
    assert timedelta(hours=1, minutes=59) < delta < timedelta(hours=2, minutes=1)


@pytest.mark.parametrize(
    ("args", "message"),
    [
        (["text"], "exactly one of --at or --in"),
        (["text", "--at", "2027-01-31", "--in", "1h"], "exactly one of --at or --in"),
        (["text", "--at", "soon"], "not a time"),
        (["text", "--in", "soon"], "not a duration"),
        (["--at", "14:00"], "go with a reminder text"),
    ],
)
def test_add_bad_input(
    run: Run, linked: Callable[[str], None], args: list[str], message: str
) -> None:
    linked("maths")
    r = run("remind", *args)
    assert r.exit_code == 1
    assert message in r.stderr


def test_list(respx_mock: respx.MockRouter, run: Run, linked: Callable[[str], None]) -> None:
    linked("maths")
    route = respx_mock.get(URL).mock(
        return_value=httpx.Response(
            200,
            json=[
                _rem(2, "Overdue thing", "2026-12-01T09:00:00Z", due=True),
                _rem(3, "Later thing", "2099-01-01T09:00:00Z"),
            ],
        )
    )
    for args in (("remind",), ("remind", "list")):
        r = run(*args)
        assert r.exit_code == 0, r.stderr
        assert "r2" in r.stdout and "Overdue thing" in r.stdout and "due" in r.stdout
        assert "r3" in r.stdout and "Later thing" in r.stdout
        assert route.calls.last.request.url.params["include_done"] == "false"
    run("remind", "list", "--all")
    assert route.calls.last.request.url.params["include_done"] == "true"


def test_list_empty(respx_mock: respx.MockRouter, run: Run, linked: Callable[[str], None]) -> None:
    linked("maths")
    respx_mock.get(URL).mock(return_value=httpx.Response(200, json=[]))
    r = run("remind")
    assert r.exit_code == 0 and "No reminders" in r.stdout


def test_done_and_rm(respx_mock: respx.MockRouter, run: Run, linked: Callable[[str], None]) -> None:
    linked("maths")
    respx_mock.get(URL).mock(
        return_value=httpx.Response(200, json=[_rem(3, "A", "2026-12-01T09:00:00Z")])
    )
    patch = respx_mock.patch(f"{API_URL}/reminders/30").mock(
        return_value=httpx.Response(200, json=_rem(3, "A", "2026-12-01T09:00:00Z"))
    )
    delete = respx_mock.delete(f"{API_URL}/reminders/30").mock(return_value=httpx.Response(204))
    r = run("remind", "done", "r3")
    assert r.exit_code == 0, r.stderr
    assert json.loads(patch.calls.last.request.content) == {"done": True}
    r = run("remind", "rm", "3")
    assert r.exit_code == 0, r.stderr
    assert delete.called and "removed" in r.stdout
    r = run("remind", "done", "9")
    assert r.exit_code == 1 and "No reminder r9" in r.stderr
    assert run("remind", "done", "abc").exit_code == 1
    assert run("remind", "done").exit_code == 1
