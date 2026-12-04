"""`release_due` from real history: feat and fix commits since the latest tag, merges skipped, quiet
when off or when a release task is already planned."""

import json
import os
from pathlib import Path

import pytest
from harness import commit, git

from repo_kit import tasks
from repo_kit.cli import main
from repo_kit.github import NoGitHub

TASKS = """\
schema = 1

[[tasks]]
id = "work"
title = "Some work"
type = "feat"
acceptance = ["a"]
"""

RELEASE_TASK = """
[[tasks]]
id = "ship"
title = "Release the work"
type = "chore"
owner = "you"
depends_on = ["work"]
"""


@pytest.fixture
def repo(clone, monkeypatch):
    """`dev` with a task file, tagged `v0.1.0`."""
    local = clone("local")
    git(local, "switch", "-q", "dev")
    commit(local, "tasks.toml", TASKS, "chore: add tasks")
    git(local, "tag", "v0.1.0")
    monkeypatch.setattr(tasks, "default_github", lambda root, offline=False: NoGitHub())
    return local


def land(repo, feats, fixes):
    """`feats` feat and `fixes` fix commits on dev, then a docs commit and a merge (not counted)."""
    for n in range(feats):
        commit(repo, f"feat{n}.txt", "x\n", f"feat: thing {n}")
    for n in range(fixes):
        commit(repo, f"fix{n}.txt", "x\n", f"fix: bug {n}")
    commit(repo, "notes.md", "x\n", "docs: notes")
    git(repo, "switch", "-q", "-c", "side", "HEAD~1")
    commit(repo, "side.txt", "x\n", "chore: side")
    git(repo, "switch", "-q", "dev")
    git(repo, "merge", "-q", "--no-ff", "--no-edit", "side")


def release_due(repo, capfd):
    old = Path.cwd()
    os.chdir(repo)
    try:
        code = main(["tasks", "check", "--json"])
    finally:
        os.chdir(old)
    doc = json.loads(capfd.readouterr().out)
    assert code == 0, doc
    return [w["message"] for w in doc["result"]["warnings"] if w["code"] == "release_due"]


def test_five_feat_and_fix_commits_since_the_tag_warn(repo, capfd):
    land(repo, feats=3, fixes=2)
    (message,) = release_due(repo, capfd)
    assert message.startswith("5 feat/fix commits since v0.1.0 (release_every = 5)")


def test_four_do_not(repo, capfd):
    land(repo, feats=2, fixes=2)
    assert release_due(repo, capfd) == []


def test_zero_turns_it_off(repo, capfd):
    land(repo, feats=3, fixes=2)
    (repo / ".repo-kit.toml").write_text("[tasks]\nrelease_every = 0\n", encoding="utf-8")
    assert release_due(repo, capfd) == []


def test_a_planned_release_task_keeps_it_quiet(repo, capfd):
    land(repo, feats=3, fixes=2)
    path = repo / "tasks.toml"
    path.write_text(path.read_text(encoding="utf-8") + RELEASE_TASK, encoding="utf-8")
    assert release_due(repo, capfd) == []


def test_with_no_tag_it_counts_from_the_first_commit(repo, capfd):
    git(repo, "tag", "-d", "v0.1.0")
    land(repo, feats=1, fixes=1)
    (repo / ".repo-kit.toml").write_text("[tasks]\nrelease_every = 2\n", encoding="utf-8")
    (message,) = release_due(repo, capfd)
    assert "since the first commit (release_every = 2)" in message
