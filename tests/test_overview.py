"""The bare `sqr` screen."""

from collections.abc import Callable
from datetime import UTC, datetime, timedelta

import httpx
import pytest
import respx
from typer.testing import Result

from sqr.commands.overview import relative_time
from tests.conftest import API_URL

Run = Callable[..., Result]
NOW = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)


def iso(days: int) -> str:
    return (datetime.now(UTC) - timedelta(days=days)).isoformat()


def test_relative_time() -> None:
    def ago(d: int) -> str:
        return relative_time((NOW - timedelta(days=d)).isoformat(), NOW)

    assert ago(0) == "today"
    assert ago(1) == "yesterday"
    assert ago(2) == "2 days ago"
    assert ago(9) == "9 days ago"
    assert ago(14) == "2 weeks ago"
    assert ago(30) == "4 weeks ago"
    assert relative_time(None, NOW) == "—"
    assert relative_time("2026-12-08T10:00:00Z", NOW) == "yesterday"


def project(slug: str, sub: dict | None, days: int | None, q: int = 0, p: int = 0) -> dict:
    last = None if days is None else {"id": 1, "created_at": iso(days), "ended_at": None}
    return {
        "slug": slug,
        "name": slug,
        "active_subgoal": sub,
        "last_session": last,
        "decision_count": q,
        "pending_proposals": p,
    }


@pytest.mark.usefixtures("logged_in")
def test_overview(run: Run, respx_mock: respx.MockRouter) -> None:
    data = {
        "app_name": "X",
        "env": "local",
        "totals": {"spaces": 3, "projects": 3, "questions": 3, "proposals": 2},
        "spaces": [
            {
                "id": 1,
                "name": "School",
                "projects": [
                    project("maths", {"id": 1, "title": "Linear algebra", "tasks_done": 3,
                                      "tasks_total": 7}, 2, q=1),
                    project("thesis", None, None),
                ],
            },
            {
                "id": 2,
                "name": "Work",
                "projects": [
                    project("sqr-cli", {"id": 2, "title": "Pipeline", "tasks_done": 4,
                                        "tasks_total": 6}, 1, q=2, p=2)
                ],
            },
            {"id": 3, "name": "Empty", "projects": []},
        ],
    }  # fmt: skip
    respx_mock.get(f"{API_URL}/overview").mock(return_value=httpx.Response(200, json=data))
    result = run()
    assert result.exit_code == 0, result.stderr
    out = result.stdout
    assert "SquirLabs · 3 spaces · 3 projects · 3 questions waiting" in out
    assert "LOCAL" in out
    assert "SCHOOL" in out and "WORK" in out and "EMPTY" in out
    assert "Linear algebra" in out and "3/7" in out
    assert "2 days ago · 1 question" in out
    assert "yesterday · 2 questions · 2 proposals" in out
    assert "1 questions" not in out
    thesis = next(line for line in out.splitlines() if "thesis" in line)
    assert "—" in thesis
    assert "sqr checkin <project> to dig in" in out


@pytest.mark.usefixtures("logged_in")
def test_overview_singulars(run: Run, respx_mock: respx.MockRouter) -> None:
    data = {
        "totals": {"spaces": 1, "projects": 1, "questions": 1, "proposals": 1},
        "spaces": [{"id": 1, "name": "A", "projects": [project("p", None, 0, p=1)]}],
    }
    respx_mock.get(f"{API_URL}/overview").mock(return_value=httpx.Response(200, json=data))
    out = run().stdout
    assert "1 space · 1 project · 1 question waiting" in out
    assert "today · 1 proposal" in out
    assert "1 proposals" not in out
