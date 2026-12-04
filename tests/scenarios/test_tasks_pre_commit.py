"""`rk check pre-commit` against a real clone: the staged task file must go in with its render, and
the check reads the index only."""

import os
import sys
from pathlib import Path

import pytest
from harness import commit, git

from repo_kit import bootstrap
from repo_kit.cli import main
from repo_kit.git import git_path
from repo_kit.git import run as git_run

TASKS = """\
schema = 1

[phases.p1]
title = "First"
order = 1

[[tasks]]
id = "alpha"
title = "Do the first thing"
type = "feat"
phase = "p1"
owner = "lead"
acceptance = ["a"]
"""


@pytest.fixture
def repo(clone, capfd):
    """A clone with a task file, its render config and an in-sync, committed TODO.md."""
    work = clone("local")
    git(work, "switch", "-q", "dev")
    commit(work, "tasks.toml", TASKS, "chore: add tasks")
    commit(work, ".repo-kit.toml", '[tasks]\nrender = "TODO.md"\n', "chore: render config")
    old = Path.cwd()
    os.chdir(work)
    try:
        assert main(["tasks", "render"]) == 0
    finally:
        os.chdir(old)
    capfd.readouterr()
    git(work, "add", "TODO.md")
    git(work, "commit", "-q", "-m", "chore: render tasks")
    return work


def pre_commit(cwd, capfd):
    old = Path.cwd()
    os.chdir(cwd)
    try:
        code = main(["check", "pre-commit"])
    finally:
        os.chdir(old)
    captured = capfd.readouterr()
    return code, captured.out, captured.err


def retitle(repo):
    path = repo / "tasks.toml"
    path.write_text(path.read_text(encoding="utf-8").replace("first thing", "next thing"), "utf-8")


def render(repo, capfd):
    old = Path.cwd()
    os.chdir(repo)
    try:
        assert main(["tasks", "render"]) == 0
    finally:
        os.chdir(old)
    capfd.readouterr()


def test_a_staged_task_file_without_its_render_is_refused(repo, capfd):
    retitle(repo)
    git(repo, "add", "tasks.toml")
    code, out, err = pre_commit(repo, capfd)
    assert code == 1
    assert "render_out_of_sync" in err and "run `rk tasks render`, then `git add TODO.md`" in err
    assert "+- [ ] **(lead)** Do the next thing" in out


def test_a_render_in_the_working_tree_but_not_staged_is_still_refused(repo, capfd):
    retitle(repo)
    render(repo, capfd)
    git(repo, "add", "tasks.toml")
    assert pre_commit(repo, capfd)[0] == 1


def test_both_staged_after_a_render_pass(repo, capfd):
    retitle(repo)
    render(repo, capfd)
    git(repo, "add", "tasks.toml", "TODO.md")
    assert pre_commit(repo, capfd) == (0, "", "")


def test_a_hand_edited_render_file_staged_alone_is_refused(repo, capfd):
    path = repo / "TODO.md"
    path.write_text(path.read_text(encoding="utf-8").replace("first", "1st"), encoding="utf-8")
    git(repo, "add", "TODO.md")
    assert pre_commit(repo, capfd)[0] == 1


def test_other_staged_files_are_not_checked(repo, capfd):
    retitle(repo)  # out of sync, but not staged
    (repo / "a.txt").write_text("a\n", encoding="utf-8")
    git(repo, "add", "a.txt")
    assert pre_commit(repo, capfd) == (0, "", "")


def test_an_invalid_staged_task_file_is_refused(repo, capfd):
    (repo / "tasks.toml").write_text(TASKS.replace('type = "feat"', 'type = "nope"'), "utf-8")
    git(repo, "add", "tasks.toml")
    code, out, _ = pre_commit(repo, capfd)
    assert code == 1 and "as staged isn't valid" in out


def test_without_a_tasks_table_nothing_is_checked(clone, capfd):
    work = clone("local")
    git(work, "switch", "-q", "dev")
    (work / "tasks.toml").write_text(TASKS, encoding="utf-8")
    git(work, "add", "tasks.toml")
    assert pre_commit(work, capfd) == (0, "", "")


def test_the_check_never_writes_or_stages(repo, capfd):
    retitle(repo)
    git(repo, "add", "tasks.toml")
    before = git(repo, "status", "--porcelain")
    assert pre_commit(repo, capfd)[0] == 1
    assert git(repo, "status", "--porcelain") == before
    assert not (Path(git(repo, "rev-parse", "--absolute-git-dir")) / "repo-kit").exists()


def test_the_installed_hook_stops_a_real_commit(repo, capfd, monkeypatch):
    # The hook calls `rk` from PATH: put this environment's scripts first.
    scripts = Path(sys.executable).parent
    monkeypatch.setenv("PATH", f"{scripts}{os.pathsep}{os.environ['PATH']}")
    hook = git_path(repo, "hooks/pre-commit")
    hook.parent.mkdir(parents=True, exist_ok=True)
    hook.write_text(bootstrap.HOOKS["pre-commit"], encoding="utf-8", newline="\n")
    hook.chmod(0o755)

    retitle(repo)
    git(repo, "add", "tasks.toml")
    message = ["commit", "-q", "-m", "chore: retitle alpha"]
    refused = git_run(message, repo, check=False)
    assert refused.returncode != 0
    assert "rk tasks render" in refused.stderr + refused.stdout

    render(repo, capfd)
    git(repo, "add", "TODO.md")
    assert git_run(message, repo, check=False).returncode == 0
