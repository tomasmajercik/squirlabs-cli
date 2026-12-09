"""space add / rules / list."""

import json
import stat
from collections.abc import Callable
from pathlib import Path

import httpx
import pytest
import respx
from typer.testing import Result

from tests.conftest import AGENT_TOKEN, API_URL, OWNER_TOKEN

Run = Callable[..., Result]
SPACES = [
    {"id": 1, "name": "School", "rules_md": "Be kind."},
    {"id": 2, "name": "Work", "rules_md": ""},
]


def make_editor(tmp_path: Path, text: str) -> str:
    script = tmp_path / "editor.sh"
    script.write_text(f"#!/bin/sh\nprintf '%s' '{text}' > \"$1\"\n")
    script.chmod(script.stat().st_mode | stat.S_IXUSR)
    return str(script)


@pytest.mark.usefixtures("logged_in")
def test_space_add(run: Run, respx_mock: respx.MockRouter) -> None:
    route = respx_mock.post(f"{API_URL}/spaces").mock(
        return_value=httpx.Response(201, json={"id": 3, "name": "Home", "rules_md": ""})
    )
    result = run("space", "add", "Home")
    assert result.exit_code == 0, result.stderr
    assert json.loads(route.calls.last.request.content) == {"name": "Home"}
    assert route.calls.last.request.headers["Authorization"] == f"Bearer {AGENT_TOKEN}"


@pytest.mark.usefixtures("logged_in")
def test_space_add_duplicate(run: Run, respx_mock: respx.MockRouter) -> None:
    respx_mock.post(f"{API_URL}/spaces").mock(
        return_value=httpx.Response(409, json={"detail": "Space exists."})
    )
    result = run("space", "add", "Home")
    assert result.exit_code == 1
    assert "Space exists." in result.stderr


@pytest.mark.usefixtures("logged_in")
def test_space_list(run: Run, respx_mock: respx.MockRouter) -> None:
    respx_mock.get(f"{API_URL}/spaces").mock(return_value=httpx.Response(200, json=SPACES))
    result = run("space", "list")
    assert "School" in result.stdout
    assert "rules set" in result.stdout
    assert "no rules" in result.stdout


@pytest.mark.usefixtures("logged_in")
def test_space_rules_as_owner(
    run: Run, respx_mock: respx.MockRouter, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("EDITOR", make_editor(tmp_path, "New rules"))
    respx_mock.get(f"{API_URL}/spaces").mock(return_value=httpx.Response(200, json=SPACES))
    patch = respx_mock.patch(f"{API_URL}/spaces/1").mock(
        return_value=httpx.Response(200, json={**SPACES[0], "rules_md": "New rules"})
    )
    result = run("--as-me", "space", "rules", "school")
    assert result.exit_code == 0, result.stderr
    assert json.loads(patch.calls.last.request.content) == {"rules_md": "New rules"}
    assert patch.calls.last.request.headers["Authorization"] == f"Bearer {OWNER_TOKEN}"


@pytest.mark.usefixtures("logged_in")
def test_space_rules_as_agent_gets_hint(
    run: Run, respx_mock: respx.MockRouter, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("EDITOR", make_editor(tmp_path, "New rules"))
    respx_mock.get(f"{API_URL}/spaces").mock(return_value=httpx.Response(200, json=SPACES))
    respx_mock.patch(f"{API_URL}/spaces/1").mock(
        return_value=httpx.Response(403, json={"detail": "Only you can change rules."})
    )
    result = run("space", "rules", "School")
    assert result.exit_code == 1
    assert "--as-me" in result.stderr


@pytest.mark.usefixtures("logged_in")
def test_space_rules_unchanged(
    run: Run, respx_mock: respx.MockRouter, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("EDITOR", make_editor(tmp_path, "Be kind."))
    respx_mock.get(f"{API_URL}/spaces").mock(return_value=httpx.Response(200, json=SPACES))
    result = run("--as-me", "space", "rules", "School")
    assert result.exit_code == 0
    assert "No changes" in result.stdout


@pytest.mark.usefixtures("logged_in")
def test_space_rules_unknown_space(run: Run, respx_mock: respx.MockRouter) -> None:
    respx_mock.get(f"{API_URL}/spaces").mock(return_value=httpx.Response(200, json=SPACES))
    result = run("--as-me", "space", "rules", "Nope")
    assert result.exit_code == 1
    assert "No space named 'Nope'" in result.stderr
