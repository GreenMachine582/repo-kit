"""`rk commit`: the message is data, checked before staging, and stored byte for byte."""

from __future__ import annotations

import io
import json
import subprocess
import sys
from pathlib import Path

import pytest
from harness import git, remote_sha
from jsonschema import Draft202012Validator

import repo_kit
from repo_kit.cli import main

SCHEMAS = Path(repo_kit.__file__).parent / "schemas"

# Everything a shell would mangle: substitution, backticks, both quotes, a cmd variable, a
# backslash-n that must stay two characters, a tab and a non-ASCII character.
TRICKY_BODY = (
    "Keeps $(whoami), `id`, \"double\" and 'single' quotes, %PATH%, $HOME,\n"
    "a literal \\n and \\a, a\ttab and café.\n"
)


def _raw_message(cwd: Path, rev: str = "HEAD") -> bytes:
    """The commit's message exactly as git stored it."""
    raw = subprocess.run(
        ["git", "cat-file", "commit", rev], cwd=cwd, capture_output=True, check=True
    ).stdout
    return raw.split(b"\n\n", 1)[1]


def _doc(capsys: pytest.CaptureFixture[str], name: str) -> dict:
    doc = json.loads(capsys.readouterr().out)
    for schema in ("envelope.json", name):
        validator = Draft202012Validator(json.loads((SCHEMAS / schema).read_text(encoding="utf-8")))
        validator.validate(doc if schema == "envelope.json" else doc["result"])
    return doc


@pytest.fixture
def work(clone, monkeypatch, tmp_path):
    path = clone("work")
    git(path, "switch", "-q", "-c", "feat/x", "origin/dev")
    monkeypatch.chdir(path)
    return path


@pytest.mark.parametrize("newline", ["\n", "\r\n"], ids=["lf", "crlf"])
def test_message_file_is_stored_byte_for_byte(work, tmp_path, newline, capsys):
    message = ('feat: keep $(whoami) and `id` in "x"\n\n' + TRICKY_BODY).replace("\n", newline)
    data = message.encode("utf-8")
    msg = tmp_path / "msg-feat-x.txt"
    msg.write_bytes(data)
    (work / "a.txt").write_text("a\n", encoding="utf-8")

    code = main(["commit", "--message-file", str(msg), "--path", "a.txt", "--json"])

    doc = _doc(capsys, "commit.json")
    assert code == 0, doc
    assert _raw_message(work) == data
    assert doc["result"]["sha"] == git(work, "rev-parse", "HEAD")
    assert doc["result"]["subject"] == 'feat: keep $(whoami) and `id` in "x"'
    assert doc["result"]["files"] == ["a.txt"]
    assert doc["result"]["branch"] == "feat/x"
    assert doc["changed"][-1].startswith("committed ")


def test_message_from_stdin(work, monkeypatch, capsys):
    data = ("fix: from stdin\r\n\r\n" + TRICKY_BODY).encode("utf-8")
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(data)))
    (work / "b.txt").write_text("b\n", encoding="utf-8")
    git(work, "add", "b.txt")

    assert main(["commit", "--message", "-"]) == 0

    assert _raw_message(work) == data
    out = capsys.readouterr().out
    assert "Committed " in out and "committed " in out


def test_path_is_a_literal_pathspec(work, tmp_path, capsys):
    (work / "a.txt").write_text("a\n", encoding="utf-8")
    (work / "ab.txt").write_text("ab\n", encoding="utf-8")
    msg = tmp_path / "msg-feat-x.txt"
    msg.write_bytes(b"test: literal\n")
    if sys.platform != "win32":  # `*` can't be in a Windows file name
        (work / "a*.txt").write_text("star\n", encoding="utf-8")
        assert main(["commit", "--message-file", str(msg), "--path", "a*.txt", "--json"]) == 0
        assert _doc(capsys, "commit.json")["result"]["files"] == ["a*.txt"]
    else:  # the literal name matches nothing, so the pattern isn't expanded to a.txt and ab.txt
        assert main(["commit", "--message-file", str(msg), "--path", "a*.txt", "--json"]) == 1
        doc = json.loads(capsys.readouterr().out)
        assert [e["code"] for e in doc["errors"]] == ["add_failed"]
    assert git(work, "diff", "--cached", "--name-only") == ""
    assert "?? a.txt" in git(work, "status", "--porcelain")


def test_bad_message_is_refused_before_staging(work, tmp_path, capsys):
    msg = tmp_path / "msg-feat-x.txt"
    msg.write_bytes(b"Add a thing\n")
    (work / "a.txt").write_text("a\n", encoding="utf-8")
    before = git(work, "rev-parse", "HEAD")

    code = main(["commit", "--message-file", str(msg), "--path", "a.txt", "--json"])

    doc = json.loads(capsys.readouterr().out)
    assert (code, doc["ok"], doc["result"]) == (1, False, None)
    assert [e["code"] for e in doc["errors"]] == ["commit_msg_invalid"]
    assert "not a conventional commit" in doc["errors"][0]["message"]
    assert doc["changed"] == []
    assert git(work, "diff", "--cached", "--name-only") == ""
    assert git(work, "rev-parse", "HEAD") == before


def test_every_reason_is_its_own_error(work, tmp_path, capsys):
    msg = tmp_path / "msg-feat-x.txt"
    msg.write_bytes(("Feat:" + "x" * 120 + "\n").encode())
    main(["commit", "--message-file", str(msg), "--json"])
    doc = json.loads(capsys.readouterr().out)
    assert [e["code"] for e in doc["errors"]] == ["commit_msg_invalid"] * 2


def test_a_leading_blank_line_is_refused(work, tmp_path, capsys):
    """Verbatim keeps a leading blank line, so the stored first line would be empty."""
    msg = tmp_path / "msg-feat-x.txt"
    msg.write_bytes(b"\nfeat: x\n")
    main(["commit", "--message-file", str(msg), "--json"])
    doc = json.loads(capsys.readouterr().out)
    assert "the first line is empty" in doc["errors"][0]["message"]


def test_nothing_staged_lists_the_changed_files(work, tmp_path, capsys):
    msg = tmp_path / "msg-feat-x.txt"
    msg.write_bytes(b"feat: x\n")
    (work / "left.txt").write_text("x\n", encoding="utf-8")

    code = main(["commit", "--message-file", str(msg), "--json"])

    doc = json.loads(capsys.readouterr().out)
    assert code == 1
    assert [e["code"] for e in doc["errors"]] == ["nothing_staged"]
    assert "left.txt" in doc["errors"][0]["message"]


def test_missing_message_file(work, tmp_path, capsys):
    code = main(["commit", "--message-file", str(tmp_path / "nope.txt"), "--json"])
    doc = json.loads(capsys.readouterr().out)
    assert code == 1
    assert [e["code"] for e in doc["errors"]] == ["message_unreadable"]


def test_never_pushes(work, tmp_path, capsys):
    msg = tmp_path / "msg-feat-x.txt"
    msg.write_bytes(b"feat: local only\n")
    (work / "a.txt").write_text("a\n", encoding="utf-8")
    remote_before = {b: remote_sha(work, b) for b in ("main", "dev", "feat/x")}

    assert main(["commit", "--message-file", str(msg), "--path", "a.txt"]) == 0

    assert {b: remote_sha(work, b) for b in remote_before} == remote_before
    assert not (Path(git(work, "rev-parse", "--git-dir")) / "RK_COMMIT_MSG").exists()


def test_message_and_message_file_are_exclusive(work, capsys):
    with pytest.raises(SystemExit) as caught:
        main(["commit", "--message", "-", "--message-file", "m.txt"])
    assert caught.value.code == 2
