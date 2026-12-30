"""Windows behaviour, simulated on any OS (sys.platform is patched where it only picks a branch).

The real thing runs in the CI matrix and on a Windows PC (v020/WINDOWS-TEST.md).
"""

import io
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from sqr import checkout, config, entry, hooks, install, paths

REAL_SQR_PATH = install.sqr_path  # conftest replaces it on the module


@pytest.fixture
def windows(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "platform", "win32")


def test_config_dir_prefers_xdg_then_localappdata(
    windows: None, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    assert paths.sqr_dir() == tmp_path / "xdg" / "sqr"
    assert config.config_dir() == tmp_path / "xdg" / "sqr"
    monkeypatch.delenv("XDG_CONFIG_HOME")
    assert paths.sqr_dir() == tmp_path / "local" / "sqr"
    monkeypatch.delenv("LOCALAPPDATA")
    assert paths.sqr_dir() == Path.home() / ".config" / "sqr"


def test_config_dir_unchanged_on_posix(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.delenv("XDG_CONFIG_HOME")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    assert paths.sqr_dir() == Path.home() / ".config" / "sqr"


def test_hook_command_uses_forward_slashes_and_quotes_spaces(windows: None) -> None:
    assert install._quote("C:\\Users\\me\\.local\\bin\\sqr.exe") == "C:/Users/me/.local/bin/sqr.exe"
    quoted = install._quote("C:\\Users\\Jan Novak\\.local\\bin\\sqr.exe")
    assert quoted == '"C:/Users/Jan Novak/.local/bin/sqr.exe"'


def test_hook_command_unchanged_on_posix(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "platform", "linux")
    assert install._quote("/home/me/a b/sqr") == '"/home/me/a b/sqr"'
    assert install._quote("/a\\b/sqr") == "/a\\b/sqr"


def test_parse_hook_reads_windows_forms() -> None:
    for cmd in (
        r"C:\Users\me\.local\bin\sqr.exe hook session-end",
        "C:/Users/me/.local/bin/sqr.exe hook session-end",
        r'"C:\Users\Jan Novak\bin\sqr.exe" hook session-end',
        r"C:\Python312\python.exe -m sqr hook session-end",
    ):
        parsed = install.parse_hook(cmd)
        assert parsed is not None and parsed[0] == "session-end", cmd


def test_sqr_path_finds_launcher_without_extension(
    windows: None, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(install, "sqr_path", REAL_SQR_PATH)
    exe = tmp_path / "winbin" / "sqr.exe"
    exe.parent.mkdir()
    exe.write_text("", encoding="utf-8")
    monkeypatch.setattr(sys, "argv", [str(tmp_path / "winbin" / "sqr"), "install"])
    assert install.sqr_path() == str(exe)


def test_bash_path_for_git_bash(windows: None) -> None:
    assert hooks._bash_path("C:\\Users\\me\\bin") == "/c/Users/me/bin"
    assert hooks._bash_path("D:/tools") == "/d/tools"


def test_bash_path_untouched_on_posix(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "platform", "linux")
    assert hooks._bash_path("/opt/x/bin") == "/opt/x/bin"


def test_worker_is_detached_with_creationflags_on_windows(
    windows: None, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    calls: list[dict[str, Any]] = []

    class FakePopen:
        def __init__(self, args: list[str], **kw: Any) -> None:
            calls.append(kw)

    monkeypatch.setattr(subprocess, "Popen", FakePopen)
    checkout.spawn_worker(5, "local", tmp_path)
    kw = calls[0]
    assert "start_new_session" not in kw
    assert kw["creationflags"] & 0x00000008  # DETACHED_PROCESS
    assert kw["creationflags"] & 0x00000200  # CREATE_NEW_PROCESS_GROUP
    assert kw["creationflags"] & 0x08000000  # CREATE_NO_WINDOW


def test_streams_become_utf8(monkeypatch: pytest.MonkeyPatch) -> None:
    out = io.TextIOWrapper(io.BytesIO(), encoding="cp1252", newline="\n")
    err = io.TextIOWrapper(io.BytesIO(), encoding="cp1252", newline="\n")
    inp = io.TextIOWrapper(io.BytesIO("ž — ok".encode()), encoding="cp1252")
    monkeypatch.setattr(sys, "stdout", out)
    monkeypatch.setattr(sys, "stderr", err)
    monkeypatch.setattr(sys, "stdin", inp)
    entry._utf8_streams()
    print("brief \u2014 \u017e")
    out.flush()
    assert out.buffer.getvalue() == "brief \u2014 \u017e\n".encode()  # type: ignore[attr-defined]
    assert inp.read() == "ž — ok"


def test_replace_file_retries_a_locked_target(
    windows: None, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import os

    real = os.replace
    attempts = {"n": 0}

    def flaky(src: Any, dst: Any) -> None:
        attempts["n"] += 1
        if attempts["n"] < 3:
            raise PermissionError("locked")
        real(src, dst)

    monkeypatch.setattr(os, "replace", flaky)
    (tmp_path / "a").write_text("x", encoding="utf-8")
    paths.replace_file(tmp_path / "a", tmp_path / "b")
    assert (tmp_path / "b").read_text(encoding="utf-8") == "x" and attempts["n"] == 3
