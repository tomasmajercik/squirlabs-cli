"""Copyable paths and URLs must not wrap mid-way on a narrow terminal."""

import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import respx

from sqr import paths, ui
from tests.conftest import API_URL


@pytest.fixture(autouse=True)
def narrow(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ui.console, "_width", 40)
    monkeypatch.delenv("SQR_CONSOLE_URL", raising=False)


def test_checkout_log_path_stays_whole(
    logged_in: None,
    linked: Callable[[str], None],
    run: Callable[..., Any],
    respx_mock: respx.MockRouter,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class FakePopen:
        def __init__(self, *a: Any, **kw: Any) -> None:
            pass

    monkeypatch.setattr(subprocess, "Popen", FakePopen)
    linked("maths")
    respx_mock.get(f"{API_URL}/meta").respond(200, json={"api": 2})
    respx_mock.post(f"{API_URL}/projects/maths/sessions").respond(201, json={"id": 42})
    res = run("checkout", "n")
    assert res.exit_code == 0, res.output
    assert str(paths.logs_dir() / "checkout-42.log") in res.stdout


def test_web_url_stays_whole(
    run: Callable[..., Any], monkeypatch: pytest.MonkeyPatch, linked: Callable[[str], None]
) -> None:
    monkeypatch.setattr("webbrowser.open", lambda *a, **k: True)
    monkeypatch.setenv("SQR_CONSOLE_URL", "https://console.example.com/very/long/prefix")
    r = run("web", "a-rather-long-project-slug")
    url = "https://console.example.com/very/long/prefix/p/a-rather-long-project-slug/board"
    assert url in r.stdout


def test_install_paths_stay_whole(run: Callable[..., Any], home: Path) -> None:
    r = run("install")
    cmd = str(paths.claude_dir() / "commands" / "checkin.md").replace(str(home), "~", 1)
    assert cmd in r.stdout
    assert str(Path("~") / ".claude" / "settings.json") in r.stdout
