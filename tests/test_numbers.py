"""numbers.py helpers."""

from collections.abc import Callable

import httpx
import pytest
import respx
from typer.testing import Result

from sqr import api, numbers, paths
from tests.conftest import API_URL


def test_parse() -> None:
    assert numbers.parse("12") == 12
    assert numbers.parse("#12") == 12
    for bad in ("abc", "0", "", "#"):
        with pytest.raises(Exception):  # noqa: B017  (typer.Exit)
            numbers.parse(bad)


def test_task_ids() -> None:
    assert numbers.task_ids([{"id": 9, "number": 1}, {"id": 4, "number": 2}]) == {1: 9, 2: 4}


@pytest.mark.usefixtures("logged_in")
def test_anonymous_requests_send_api_level(respx_mock: respx.MockRouter) -> None:
    route = respx_mock.get(f"{API_URL}/meta").mock(return_value=httpx.Response(200, json={}))
    api.anonymous(API_URL).get("/meta")
    assert route.calls.last.request.headers["X-Sqr-Api"] == "2"
    assert "authorization" not in route.calls.last.request.headers


@pytest.mark.usefixtures("logged_in")
def test_an_older_server_stops_every_command_before_it_writes(
    respx_mock: respx.MockRouter, run: Callable[..., Result], linked: Callable[[str], None]
) -> None:
    linked("p")
    paths.server_api_path().unlink()
    respx_mock.get(f"{API_URL}/meta").mock(
        return_value=httpx.Response(200, json={"app_name": "x", "version": "0.1.0"})
    )
    write = respx_mock.post(f"{API_URL}/projects/p/sessions")
    write.mock(return_value=httpx.Response(201, json={"id": 1}))
    for args in (["checkout", "--stdin"], ["checkout", "note"]):
        r = run(*args, input="## Context\nA.\n\n## Next\n#1: go\n")
        assert r.exit_code == 1
        assert "The server is older than this sqr. Nothing was changed." in r.stderr
    assert not write.called


@pytest.mark.usefixtures("logged_in")
def test_the_server_is_asked_for_its_level_once(respx_mock: respx.MockRouter) -> None:
    paths.server_api_path().unlink()
    meta = respx_mock.get(f"{API_URL}/meta").mock(return_value=httpx.Response(200, json={"api": 2}))
    respx_mock.get(f"{API_URL}/projects").mock(return_value=httpx.Response(200, json=[]))
    for _ in range(3):
        api.client().get("/projects")
    assert meta.call_count == 1
