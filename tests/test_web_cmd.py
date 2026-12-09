"""sqr web."""

from collections.abc import Callable

import pytest
from typer.testing import Result

Run = Callable[..., Result]


@pytest.fixture
def opened(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    urls: list[str] = []
    monkeypatch.setattr("webbrowser.open", lambda url, *a, **k: urls.append(url) or True)
    monkeypatch.delenv("SQR_CONSOLE_URL", raising=False)
    return urls


def test_web_linked_project(run: Run, opened: list[str], linked: Callable[[str], None]) -> None:
    linked("maths")
    r = run("web")
    assert r.exit_code == 0, r.stderr
    assert opened == ["http://localhost:5173/p/maths/board"]
    assert "http://localhost:5173/p/maths/board" in r.stdout


def test_web_slug_and_option(run: Run, opened: list[str]) -> None:
    run("web", "thesis")
    run("web", "-p", "sqr")
    assert opened == ["http://localhost:5173/p/thesis/board", "http://localhost:5173/p/sqr/board"]


def test_web_no_project_opens_root(run: Run, opened: list[str]) -> None:
    r = run("web")
    assert r.exit_code == 0, r.stderr
    assert opened == ["http://localhost:5173"]


def test_web_console_url_env(run: Run, opened: list[str], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SQR_CONSOLE_URL", "https://console.example/")
    run("web", "maths")
    assert opened == ["https://console.example/p/maths/board"]
