"""`--json` on `sync --check`, `github diff`, `branches prune`, `check *` and `doctor`: one `rk/1`
document on stdout, nothing else, and every result valid against its shipped schema."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from harness import commit, git, push_branch
from jsonschema import Draft202012Validator

import repo_kit
from repo_kit import branches, doctor, files, github_config
from repo_kit import git as rkgit
from repo_kit.cli import main
from repo_kit.doctor import Check, Status

SCHEMAS = Path(repo_kit.__file__).parent / "schemas"


def _validator(name: str) -> Draft202012Validator:
    return Draft202012Validator(json.loads((SCHEMAS / name).read_text(encoding="utf-8")))


def run(capsys, schema: str, *argv: str) -> tuple[int, dict]:
    """Run rk; stdout must be exactly one document that validates, result included."""
    code = main(list(argv))
    out = capsys.readouterr().out
    doc = json.loads(out)
    _validator("envelope.json").validate(doc)
    _validator(schema).validate(doc["result"])
    assert doc["ok"] is (code == 0)
    return code, doc


def test_doctor(monkeypatch, capsys):
    found = [Check(Status.OK, "a", id="ia"), Check(Status.WARN, "b", "x", "ib")]
    monkeypatch.setattr(doctor, "run_checks", lambda cwd: found)
    code, doc = run(capsys, "doctor.json", "doctor", "--json")
    assert code == 0
    assert doc["command"] == "doctor"
    assert [c["id"] for c in doc["result"]["checks"]] == ["ia", "ib"]


def test_doctor_failure_names_the_failed_check(monkeypatch, capsys):
    monkeypatch.setattr(doctor, "run_checks", lambda cwd: [Check(Status.FAIL, "f", "why", "if")])
    code, doc = run(capsys, "doctor.json", "doctor", "--json")
    assert code == 1
    assert [e["code"] for e in doc["errors"]] == ["doctor_failed"]


def test_doctor_without_a_repo_is_an_error_document(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    code = main(["doctor", "--json"])
    doc = json.loads(capsys.readouterr().out)
    _validator("envelope.json").validate(doc)
    assert (code, doc["ok"], doc["result"]) == (1, False, None)


def test_sync_check(monkeypatch, capsys):
    outcomes = iter([(0, True, True), (1, False, True), (1, True, False)])

    def fake(cwd, *, check, found, say, **kw):
        code, in_sync, pinned = next(outcomes)
        found.update(in_sync=in_sync, ref_pinned=pinned)
        say("progress")
        return code

    monkeypatch.setattr(files, "run_sync", fake)
    codes = []
    for _ in range(3):
        code, doc = run(capsys, "sync-check.json", "sync", "--check", "--json")
        codes.append((code, [e["code"] for e in doc["errors"]]))
    assert codes == [(0, []), (1, ["out_of_sync"]), (1, ["not_ref_pinned"])]


def test_sync_json_needs_check(capsys):
    assert main(["sync", "--json"]) == 2
    assert capsys.readouterr().out == ""


def test_github_diff(monkeypatch, capsys):
    def fake(cwd, *, apply_changes, say, **kw):
        assert not apply_changes
        say("- live")
        return 1

    monkeypatch.setattr(github_config, "run_github", fake)
    code, doc = run(capsys, "github-diff.json", "github", "diff", "--json")
    assert (code, doc["result"]) == (1, {"differs": True, "lines": ["- live"]})
    assert doc["errors"][0]["code"] == "github_differs"


def test_github_apply_has_no_json(monkeypatch, capsys):
    monkeypatch.setattr(github_config, "run_github", lambda *a, **k: pytest.fail("ran"))
    assert main(["github", "--json", "apply"]) == 2
    assert capsys.readouterr().out == ""


def test_branches_prune(clone, github, monkeypatch, capsys):
    work = clone("work")
    git(work, "switch", "-q", "dev")
    sha = push_branch(work, "feat/done")
    github.add_pr("feat/done", head_sha=sha, merged=True)
    git(work, "switch", "-q", "dev")
    monkeypatch.setattr(rkgit, "is_github_url", lambda url: True)
    monkeypatch.setattr(rkgit, "parse_owner_repo", lambda url: ("o", "r"))
    monkeypatch.setattr(branches, "GhCliGitHub", lambda owner, repo: github)
    monkeypatch.chdir(work)

    code, doc = run(capsys, "branches-prune.json", "branches", "prune", "--json")
    assert code == 0
    assert doc["result"]["applied"] is False
    assert {(b["name"], b["outcome"]) for b in doc["result"]["branches"]} >= {
        ("feat/done", "would_delete"),
        ("origin/feat/done", "would_delete"),
    }

    code, doc = run(capsys, "branches-prune.json", "branches", "prune", "--apply", "--json")
    assert code == 0
    assert doc["result"]["applied"] is True
    assert doc["changed"] == [
        "deleted feat/done (PR merged)",
        "deleted origin/feat/done (PR merged)",
    ]


def test_check_commits(clone, monkeypatch, capsys):
    work = clone("work")
    git(work, "switch", "-q", "-c", "feat/x")
    commit(work, "a.txt", message="feat: add a")
    commit(work, "b.txt", message="Add b")
    monkeypatch.chdir(work)
    code, doc = run(capsys, "check-commits.json", "check", "commits", "main..HEAD", "--json")
    assert code == 1
    assert doc["result"]["checked"] == 2
    assert [p["subject"] for p in doc["result"]["problems"]] == ["Add b"]
    assert [e["code"] for e in doc["errors"]] == ["bad_commit_header"]

    code, doc = run(capsys, "check-commits.json", "check", "commits", "HEAD..HEAD", "--json")
    assert (code, doc["result"]["checked"], doc["errors"]) == (0, 0, [])


def test_check_commit_msg(clone, monkeypatch, capsys):
    work = clone("work")
    monkeypatch.chdir(work)
    message = work / "msg-json-commands.txt"
    message.write_text("feat: fine\n", encoding="utf-8")
    code, doc = run(capsys, "check-commit-msg.json", "check", "commit-msg", str(message), "--json")
    assert (code, doc["result"]["header"]) == (0, "feat: fine")
    message.write_text("nope\n", encoding="utf-8")
    code, doc = run(capsys, "check-commit-msg.json", "check", "commit-msg", str(message), "--json")
    assert code == 1
    assert doc["errors"][0]["code"] == "bad_commit_header"


def test_check_pr_title(clone, monkeypatch, capsys):
    monkeypatch.chdir(clone("work"))
    code, doc = run(capsys, "check-pr-title.json", "check", "pr-title", "Add a thing", "--json")
    assert code == 0
    assert doc["result"]["problem"] is None
    code, doc = run(capsys, "check-pr-title.json", "check", "pr-title", "feat: a", "--json")
    assert code == 1
    assert doc["errors"][0]["code"] == "bad_pr_title"
    assert doc["result"]["problem"]


def test_check_pre_commit_with_nothing_to_check(clone, monkeypatch, capsys):
    monkeypatch.chdir(clone("work"))
    code, doc = run(capsys, "check-pre-commit.json", "check", "pre-commit", "--json")
    assert (code, doc["result"]) == (0, {"checked": False})
