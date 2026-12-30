"""The per-session memory (sqr.claude_session)."""

import os
import sys
import time
from pathlib import Path

import pytest

from sqr import claude_session as cs
from sqr import paths

SID = "0b8f2c1e-aaaa-4bbb-8ccc-123456789abc"


def test_valid_ids() -> None:
    assert cs.valid(SID) and cs.valid("abcdefgh")
    for bad in (
        "",
        "short",
        "../../etc/passwd",
        "a/b/c/d/e/f/g/h",
        "-abcdefgh",
        "x" * 200,
        None,
        5,
    ):
        assert not cs.valid(bad), bad


def test_current_id_order(monkeypatch: pytest.MonkeyPatch) -> None:
    assert cs.current_id() is None
    monkeypatch.setenv("SQR_CLAUDE_SESSION", "fallback-session-1")
    assert cs.current_id() == "fallback-session-1"
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", SID)
    assert cs.current_id() == SID
    assert cs.current_id("explicit-session-9") == "explicit-session-9"
    assert cs.current_id("") == SID  # an unsubstituted placeholder is ignored
    assert cs.current_id("../x") == SID  # and so is an invalid one
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "bad id")
    assert cs.current_id() == "fallback-session-1"


def test_invalid_id_never_touches_the_disk() -> None:
    cs.add_have("../../evil", ["a1b2c3d"])
    cs.record_start("../../evil", "/x", "/t/y.jsonl", "p", reset=True)
    assert cs.read("../../evil") == {} and cs.have("../../evil") == []
    assert not paths.claude_sessions_dir().exists()
    assert not (paths.sqr_dir().parent / "evil.json").exists()


def test_add_have_merges_without_duplicates() -> None:
    cs.add_have(SID, ["a1b2c3d"])
    cs.add_have(SID, ["a1b2c3d", "bbbbbbb"])
    cs.add_have(SID, [])
    cs.add_have(None, ["ccccccc"])
    assert cs.have(SID) == ["a1b2c3d", "bbbbbbb"]
    if sys.platform != "win32":  # Windows has no 600 mode
        assert (paths.claude_sessions_dir() / f"{SID}.json").stat().st_mode & 0o777 == 0o600


def test_record_start_reset_and_keep(home: Path) -> None:
    tp = paths.claude_dir() / "projects" / paths.encode_cwd(home) / f"{SID}.jsonl"
    cs.record_start(SID, home, str(tp), "maths", reset=True)
    cs.add_have(SID, ["a1b2c3d"])
    cs.record_start(SID, home, str(tp), "maths", reset=False)  # resume / compact
    assert cs.have(SID) == ["a1b2c3d"]
    rec = cs.read(SID)
    assert rec["start_cwd"] == str(home) and rec["project"] == "maths" and rec["updated_at"]
    cs.record_start(SID, home, str(tp), "maths", reset=True)  # startup / clear
    assert cs.have(SID) == []


def test_start_folder_rules(tmp_path: Path) -> None:
    root = tmp_path / "my proj" / "v1.2"
    deep = root / "a" / "b"
    name = paths.encode_cwd(root)
    assert cs.start_folder(deep, name) == str(root)
    assert cs.start_folder(root, name) == str(root)
    assert cs.start_folder(deep, paths.encode_cwd(deep)) == str(deep)
    assert cs.start_folder(deep, "-something-else") is None
    assert cs.start_folder("relative/dir", name) is None


def test_locate_session_without_record(home: Path) -> None:
    root = home / "proj"
    sub = root / "sub"
    sub.mkdir(parents=True)
    t = paths.claude_dir() / "projects" / paths.encode_cwd(root) / f"{SID}.jsonl"
    t.parent.mkdir(parents=True)
    t.write_text("{}\n", encoding="utf-8")
    assert cs.locate(SID, sub) == (str(root), str(t))
    assert cs.locate(SID, home / "elsewhere") == (None, None)  # no folder matches: unknown
    assert cs.locate("ffffffff-no-such-session", sub) == (None, None)
    rec = cs.ensure(SID, sub, "maths")
    assert rec["start_cwd"] == str(root) and cs.have(SID) == []
    assert cs.read(SID)["project"] == "maths"


def test_ensure_without_a_transcript_stores_nothing(home: Path) -> None:
    assert cs.ensure(SID, home, "maths") == {}
    assert not paths.claude_sessions_dir().exists()


def test_never_raises_on_broken_files(home: Path) -> None:
    folder = paths.claude_sessions_dir()
    folder.mkdir(parents=True)
    (folder / f"{SID}.json").write_text("{ not json", encoding="utf-8")
    assert cs.read(SID) == {} and cs.have(SID) == []
    cs.add_have(SID, ["a1b2c3d"])  # overwrites the broken file
    assert cs.have(SID) == ["a1b2c3d"]
    (folder / f"{SID}.json").write_text('{"have": "oops"}', encoding="utf-8")
    assert cs.have(SID) == []
    # a file where the folder should be
    for f in folder.iterdir():
        f.unlink()
    folder.rmdir()
    folder.write_text("file", encoding="utf-8")
    cs.add_have(SID, ["a1b2c3d"])
    cs.prune()
    assert cs.read(SID) == {}


def test_prune_removes_only_old_files() -> None:
    folder = paths.claude_sessions_dir()
    folder.mkdir(parents=True)
    old, fresh = folder / "old.json", folder / "fresh.json"
    old.write_text("{}", encoding="utf-8")
    fresh.write_text("{}", encoding="utf-8")
    t = time.time() - 61 * 86400
    os.utime(old, (t, t))
    cs.prune()
    assert not old.exists() and fresh.exists()


def test_start_folder_resolved_form(tmp_path: Path) -> None:
    real = tmp_path / "real" / "proj"
    real.mkdir(parents=True)
    link = tmp_path / "link"
    link.symlink_to(tmp_path / "real")
    given = link / "proj"
    # Claude named the transcript folder after the resolved path: the resolved form is stored
    assert cs.start_folder(given, paths.encode_cwd(real.resolve())) == str(real.resolve())
    # ... or after the path as given: that form is stored
    assert cs.start_folder(given, paths.encode_cwd(given)) == str(given)
