"""Staleness and the lifecycle from git: `stale_task`, `idle_claim` and `prune_after_release`,
with commits dated in the past through GIT_COMMITTER_DATE, against a real clone."""

import json
import os
from pathlib import Path

import pytest
from harness import commit, git
from jsonschema import Draft202012Validator

import repo_kit
from repo_kit import tasks
from repo_kit.cli import main
from repo_kit.github import NoGitHub

SCHEMAS = Path(repo_kit.__file__).parent / "schemas"
OLD = "2020-01-01T12:00:00+00:00"

OLD_TASKS = """\
schema = 1

[[tasks]]
id = "old-open"
title = "Written long ago"
type = "feat"
acceptance = ["a"]

[[tasks]]
id = "old-claim"
title = "Claimed long ago, then left"
type = "feat"
acceptance = ["b"]

[[tasks]]
id = "fresh-claim"
title = "An old commit, but the branch was made today"
type = "feat"
acceptance = ["c"]

[[tasks]]
id = "shipped-done"
title = "Done before the release"
type = "feat"
status = "done"

[[tasks]]
id = "needed-done"
title = "Done before the release, still depended on"
type = "feat"
status = "done"
"""

NEW_TASKS = """
[[tasks]]
id = "new-open"
title = "Written today"
type = "feat"
depends_on = ["needed-done"]
acceptance = ["d"]

[[tasks]]
id = "late-done"
title = "Done after the release"
type = "feat"
status = "done"
"""


def dated(monkeypatch, when):
    if when is None:
        monkeypatch.delenv("GIT_COMMITTER_DATE", raising=False)
        monkeypatch.delenv("GIT_AUTHOR_DATE", raising=False)
    else:
        monkeypatch.setenv("GIT_COMMITTER_DATE", when)
        monkeypatch.setenv("GIT_AUTHOR_DATE", when)


@pytest.fixture
def repo(clone, monkeypatch):
    """`dev` with old tasks, an old `v1.0.0` tag, then new tasks committed today; an old remote
    branch for `old-claim`, and a local branch made today for `fresh-claim`."""
    local = clone("local")
    git(local, "switch", "-q", "dev")
    dated(monkeypatch, OLD)
    commit(local, "tasks.toml", OLD_TASKS, "chore: add tasks")
    git(local, "tag", "v1.0.0")
    git(local, "switch", "-q", "-c", "feat/old-claim")
    commit(local, "work.txt", "work\n", "feat: start old-claim")
    git(local, "push", "-q", "origin", "feat/old-claim")
    git(local, "switch", "-q", "dev")
    git(local, "branch", "-D", "feat/old-claim")
    dated(monkeypatch, None)
    git(local, "branch", "feat/fresh-claim", "v1.0.0")
    text = (local / "tasks.toml").read_text(encoding="utf-8")
    commit(local, "tasks.toml", text + NEW_TASKS, "chore: more tasks")
    git(local, "fetch", "-q", "origin")
    monkeypatch.setattr(tasks, "default_github", lambda root, offline=False: NoGitHub())
    return local


def rk(cwd, capfd, *argv):
    old = Path.cwd()
    os.chdir(cwd)
    try:
        code = main(["tasks", *argv])
    finally:
        os.chdir(old)
    return code, capfd.readouterr().out


def test_stale_idle_and_prune_warnings(repo, capfd):
    code, out = rk(repo, capfd, "check", "--json")
    doc = json.loads(out)
    assert code == 0, out
    codes = {(w["code"], w["message"].split("`")[1]) for w in doc["result"]["warnings"]}
    assert ("stale_task", "old-open") in codes
    assert ("idle_claim", "old-claim") in codes
    assert ("prune_after_release", "shipped-done") in codes
    for quiet in ("new-open", "fresh-claim", "needed-done", "late-done"):
        assert not any(task == quiet for _, task in codes), (quiet, codes)


def test_json_carries_the_dates(repo, capfd):
    code, out = rk(repo, capfd, "list", "--json")
    doc = json.loads(out)
    schema = json.loads((SCHEMAS / "tasks-list.json").read_text(encoding="utf-8"))
    Draft202012Validator(schema).validate(doc["result"])
    rows = {t["id"]: t for t in doc["result"]["tasks"]}
    assert code == 0
    assert rows["old-open"]["touched"] == "2020-01-01"
    assert rows["new-open"]["touched"] > "2020-01-01"
    assert rows["old-claim"]["claim"]["last_commit"] == "2020-01-01"
    assert rows["fresh-claim"]["claim"]["last_commit"] > "2020-01-01"  # made today


def test_zero_turns_the_checks_off(repo, capfd):
    config = repo / ".repo-kit.toml"
    text = config.read_text(encoding="utf-8") if config.exists() else ""
    config.write_text(text + "\n[tasks]\nstale_days = 0\nidle_claim_days = 0\n", encoding="utf-8")
    code, out = rk(repo, capfd, "check", "--json")
    codes = {w["code"] for w in json.loads(out)["result"]["warnings"]}
    assert code == 0
    assert "stale_task" not in codes and "idle_claim" not in codes
    assert "prune_after_release" in codes


def test_uncommitted_edit_counts_as_today(repo, capfd):
    path = repo / "tasks.toml"
    text = path.read_text(encoding="utf-8")
    path.write_text(text.replace('title = "Written long ago"', 'title = "Reviewed today"'), "utf-8")
    code, out = rk(repo, capfd, "check", "--json")
    codes = {(w["code"], w["message"].split("`")[1]) for w in json.loads(out)["result"]["warnings"]}
    assert code == 0 and ("stale_task", "old-open") not in codes
