"""sqr init without a terminal never prompts."""

import json
import tomllib
from collections.abc import Callable
from pathlib import Path

import httpx
import pytest
import respx
from typer.testing import Result

from sqr.commands import setup as setup_cmd
from tests.conftest import API_URL

Run = Callable[..., Result]
SPACE = {"id": 4, "name": "School", "rules_md": ""}


def _mock(respx_mock: respx.MockRouter, spaces: list[dict]) -> respx.Route:
    respx_mock.get(f"{API_URL}/spaces").mock(return_value=httpx.Response(200, json=spaces))
    respx_mock.get(f"{API_URL}/projects", params={"space_id": "4"}).mock(
        return_value=httpx.Response(200, json=[])
    )
    respx_mock.get(f"{API_URL}/projects").mock(return_value=httpx.Response(200, json=[]))
    return respx_mock.post(f"{API_URL}/projects").mock(
        return_value=httpx.Response(201, json={"id": 1, "slug": "x", "name": "X"})
    )


@pytest.mark.usefixtures("logged_in")
def test_all_flags_no_prompt(run: Run, respx_mock: respx.MockRouter, home: Path) -> None:
    route = _mock(respx_mock, [SPACE])
    r = run("init", "--space", "School", "--project", "maths", "--name", "Maths Class", "-y")
    assert r.exit_code == 0, r.stderr
    assert json.loads(route.calls.last.request.content)["name"] == "Maths Class"
    assert tomllib.loads((home / ".sqr").read_text(encoding="utf-8")) == {"project": "x"}
    assert "default" not in r.stdout


@pytest.mark.usefixtures("logged_in")
def test_only_space_uses_and_prints_defaults(
    run: Run, respx_mock: respx.MockRouter, home: Path
) -> None:
    route = _mock(respx_mock, [SPACE])
    r = run("init", "--space", "School")
    assert r.exit_code == 0, r.stderr
    body = json.loads(route.calls.last.request.content)
    slug = body["slug"]
    assert slug and body["name"] == slug.replace("-", " ").title()
    assert "Project slug:" in r.stdout
    assert "Project name:" in r.stdout and "default from the folder name" in r.stdout


@pytest.mark.usefixtures("logged_in")
def test_single_space_is_used(run: Run, respx_mock: respx.MockRouter) -> None:
    _mock(respx_mock, [SPACE])
    r = run("init", "-y")
    assert r.exit_code == 0, r.stderr
    assert "Space: School (your only space)" in r.stdout


@pytest.mark.usefixtures("logged_in")
def test_several_spaces_fail_clearly(run: Run, respx_mock: respx.MockRouter, home: Path) -> None:
    _mock(respx_mock, [SPACE, {"id": 5, "name": "Work", "rules_md": ""}])
    r = run("init", "-y")
    assert r.exit_code != 0
    assert "School" in r.stderr and "Work" in r.stderr
    assert "sqr init --space" in r.stderr
    assert not (home / ".sqr").exists()


@pytest.mark.usefixtures("logged_in")
def test_existing_link_left_alone(
    run: Run, respx_mock: respx.MockRouter, home: Path, linked: Callable[[str], None]
) -> None:
    linked("old")
    r = run("init", "--space", "School", "--project", "maths")
    assert r.exit_code == 0
    assert "sqr init --force" in r.stdout
    assert (home / ".sqr").read_text(encoding="utf-8") == 'project = "old"\n'
    assert not respx_mock.calls


@pytest.mark.usefixtures("logged_in")
def test_tty_still_prompts(
    run: Run, respx_mock: respx.MockRouter, monkeypatch: pytest.MonkeyPatch
) -> None:
    route = _mock(respx_mock, [SPACE])
    monkeypatch.setattr(setup_cmd, "_stdin_is_tty", lambda: True)
    r = run("init", input="maths\nSchool\nMy Maths\ny\n")
    assert r.exit_code == 0, r.stderr
    assert "Project name" in r.stdout
    assert json.loads(route.calls.last.request.content)["name"] == "My Maths"


@pytest.mark.usefixtures("logged_in")
def test_yes_forces_non_interactive_even_with_tty(
    run: Run, respx_mock: respx.MockRouter, monkeypatch: pytest.MonkeyPatch
) -> None:
    _mock(respx_mock, [SPACE])
    monkeypatch.setattr(setup_cmd, "_stdin_is_tty", lambda: True)
    r = run("init", "--space", "School", "-y")
    assert r.exit_code == 0, r.stderr
    assert "default from the folder name" in r.stdout
