"""`rk tasks` against a real clone: a task claimed by a local branch, a remote branch and a PR,
`shipped` from a merged PR, offline behaviour and every `--json` document against its schema."""

import json
import os
from pathlib import Path

import pytest
from harness import commit, git, push_branch
from jsonschema import Draft202012Validator

import repo_kit
from repo_kit import tasks
from repo_kit.cli import main

SCHEMAS = Path(repo_kit.__file__).parent / "schemas"

TASKS = """\
schema = 1

[phases.p1]
title = "First"
order = 1

[[tasks]]
id = "alpha"
title = "Claimed by a local branch"
type = "feat"
priority = 1
acceptance = ["a"]
paths = ["README.md", "missing.txt"]

[[tasks]]
id = "bravo"
title = "Claimed by a remote branch"
type = "fix"
acceptance = ["b"]

[[tasks]]
id = "charlie"
title = "Claimed by an open PR"
type = "feat"
acceptance = ["c"]

[[tasks]]
id = "delta"
title = "Shipped, not marked"
type = "feat"
acceptance = ["d"]

[[tasks]]
id = "echo"
title = "Claimed through rkTask"
type = "feat"
acceptance = ["e"]

[[tasks]]
id = "foxtrot"
title = "Waits on alpha"
type = "feat"
depends_on = ["alpha"]
acceptance = ["f"]

[[tasks]]
id = "golf"
title = "Free to start"
type = "docs"
phase = "p1"
priority = 4
acceptance = ["g"]

[[tasks]]
id = "hotel"
title = "Only the Commander can do it"
type = "chore"
owner = "you"

[[tasks]]
id = "india"
title = "Finished"
type = "feat"
status = "done"
"""


def validator(name):
    return Draft202012Validator(json.loads((SCHEMAS / name).read_text(encoding="utf-8")))


@pytest.fixture
def repo(clone, github, monkeypatch):
    """A clone with `tasks.toml` on `dev`, and the fake PR store behind `rk tasks`."""
    local = clone("local")
    git(local, "switch", "-q", "dev")
    commit(local, "tasks.toml", TASKS, "chore: add tasks")
    git(local, "push", "-q", "origin", "dev")
    monkeypatch.setattr(
        tasks, "default_github", lambda root, offline=False: _github(github, offline)
    )
    return local


def _github(fake, offline):
    from repo_kit.github import NoGitHub

    return NoGitHub() if offline else fake


def rk(cwd, capfd, *argv):
    old = Path.cwd()
    os.chdir(cwd)
    try:
        code = main(["tasks", *argv])
    finally:
        os.chdir(old)
    captured = capfd.readouterr()
    return code, captured.out, captured.err


def document(out, schema, ok=True):
    doc = json.loads(out)
    validator("envelope.json").validate(doc)
    assert doc["ok"] is ok
    if ok:
        validator(schema).validate(doc["result"])
    return doc


def by_id(doc):
    return {t["id"]: t for t in doc["result"]["tasks"]}


def claim_everything(repo, github):
    git(repo, "branch", "feat/alpha", "origin/dev")  # local only
    push_branch(repo, "fix/bravo")  # remote, then drop the local branch
    git(repo, "switch", "-q", "dev")
    git(repo, "branch", "-q", "-D", "fix/bravo")
    github.add_pr("feat/charlie")
    github.add_pr("feat/delta", merged=True)
    git(repo, "branch", "work/elsewhere", "origin/dev")
    git(repo, "config", "branch.work/elsewhere.rkTask", "echo")


def test_states_from_branches_and_prs(repo, github, capfd):
    claim_everything(repo, github)
    code, out, _ = rk(repo, capfd, "list", "--json")
    doc = document(out, "tasks-list.json")
    rows = by_id(doc)
    assert code == 0 and doc["result"]["prs_known"] is True
    assert {i: r["state"] for i, r in rows.items()} == {
        "alpha": "in_progress",
        "bravo": "in_progress",
        "charlie": "in_progress",
        "delta": "shipped",
        "echo": "in_progress",
        "foxtrot": "waiting",
        "golf": "ready",
        "hotel": "ready",
        "india": "done",
    }
    for task_id, local in (("alpha", True), ("bravo", False)):
        claim = rows[task_id]["claim"]
        assert claim["local"] is local and claim["remote"] is not local and claim["pr"] is None
        assert claim["last_commit"]  # the branch's tip: a claimed task has some activity date
    assert rows["golf"]["claim"]["last_commit"] is None and rows["golf"]["touched"]
    assert rows["charlie"]["claim"]["pr"] == {"number": 1, "state": "open"}
    assert rows["delta"]["claim"]["pr"] == {"number": 2, "state": "merged"}
    assert rows["echo"]["claim"]["local"] is True  # `rkTask` points at work/elsewhere
    assert rows["foxtrot"]["waiting_on"] == ["alpha"]


def test_shipped_task_warns_to_mark_it_done(repo, github, capfd):
    github.add_pr("feat/delta", merged=True)
    code, out, _ = rk(repo, capfd, "check", "--json")
    doc = document(out, "tasks-check.json")
    codes = [w["code"] for w in doc["result"]["warnings"]]
    assert code == 0 and doc["errors"] == []
    assert codes.count("shipped_not_marked") == 1 and "path_missing" in codes
    assert doc["result"]["tasks"] == 9


def test_check_merged_lists_only_open_tasks_with_a_merged_pr_and_writes_nothing(
    repo, github, capfd
):
    github.add_pr("feat/delta", merged=True)
    github.add_pr("feat/charlie")  # open: not merged
    before = git(repo, "status", "--porcelain")
    code, out, _ = rk(repo, capfd, "check", "--merged", "--json")
    doc = document(out, "tasks-check.json")
    assert code == 0 and doc["errors"] == [] and doc["changed"] == []
    assert doc["result"]["merged"] == [{"id": "delta", "pr": 1, "branch": "feat/delta"}]
    assert git(repo, "status", "--porcelain") == before
    code, out, _ = rk(repo, capfd, "check", "--merged")
    assert code == 0 and "delta  PR #1  feat/delta" in out


def test_check_merged_offline_is_a_note_not_an_error(repo, github, capfd):
    github.add_pr("feat/delta", merged=True)
    code, out, err = rk(repo, capfd, "check", "--merged", "--json", "--offline")
    doc = document(out, "tasks-check.json")
    assert code == 0 and doc["result"]["merged"] == [] and doc["result"]["prs_known"] is False
    assert doc["result"]["note"]


def test_offline_shows_pr_states_as_unknown(repo, github, capfd):
    github.add_pr("feat/delta", merged=True)
    git(repo, "branch", "feat/alpha", "origin/dev")
    code, out, _ = rk(repo, capfd, "list", "--json", "--offline")
    doc = document(out, "tasks-list.json")
    rows = by_id(doc)
    assert code == 0 and doc["result"]["prs_known"] is False and doc["result"]["note"]
    assert rows["alpha"]["state"] == "in_progress" and rows["alpha"]["pr_known"] is False
    assert rows["delta"]["state"] == "ready"  # git alone can't see the merged PR
    assert rows["india"]["pr_known"] is True  # nothing to look up for a done task
    assert all(w["code"] != "shipped_not_marked" for w in doc["result"]["warnings"])


def test_a_lookup_failure_degrades_to_unknown(repo, monkeypatch, capfd):
    from repo_kit.github import GitHubError

    class Broken:
        def prs_for_branch(self, branch):
            raise GitHubError("gh exploded")

    monkeypatch.setattr(tasks, "default_github", lambda root, offline=False: Broken())
    code, out, _ = rk(repo, capfd, "list", "--json")
    doc = document(out, "tasks-list.json")
    assert code == 0 and doc["result"]["prs_known"] is False
    assert "gh exploded" in doc["result"]["note"]


def test_next_takes_the_first_ready_task(repo, github, capfd):
    claim_everything(repo, github)
    code, out, _ = rk(repo, capfd, "next", "--json")
    doc = document(out, "tasks-next.json")
    assert code == 0 and doc["result"]["task"]["id"] == "golf"
    assert doc["result"]["branch"] == "docs/golf"
    assert doc["result"]["start_command"] == "rk wt start --task golf"
    _, out, _ = rk(repo, capfd, "next", "--owner", "you", "--json")
    assert json.loads(out)["result"]["task"]["id"] == "hotel"


def test_next_with_nothing_ready_is_null_and_exit_zero(repo, github, capfd):
    git(repo, "branch", "docs/golf", "origin/dev")
    claim_everything(repo, github)
    code, out, _ = rk(repo, capfd, "next", "--json")
    doc = document(out, "tasks-next.json")
    assert code == 0 and doc["result"]["task"] is None and doc["result"]["branch"] is None


def test_list_filters(repo, github, capfd):
    claim_everything(repo, github)
    _, out, _ = rk(repo, capfd, "list", "--ready", "--json")
    assert sorted(by_id(document(out, "tasks-list.json"))) == ["golf", "hotel"]
    _, out, _ = rk(repo, capfd, "list", "--owner", "you", "--ready", "--json")
    assert sorted(by_id(document(out, "tasks-list.json"))) == ["hotel"]
    _, out, _ = rk(repo, capfd, "list", "--phase", "p1", "--json")
    assert sorted(by_id(document(out, "tasks-list.json"))) == ["golf"]
    _, out, _ = rk(repo, capfd, "list", "--status", "shipped", "--json")
    assert sorted(by_id(document(out, "tasks-list.json"))) == ["delta"]
    _, out, _ = rk(repo, capfd, "list", "--status", "done", "--json")
    assert sorted(by_id(document(out, "tasks-list.json"))) == ["india"]
    code, out, _ = rk(repo, capfd, "list", "--phase", "nope", "--json")
    doc = document(out, "tasks-list.json", ok=False)
    assert code == 1 and doc["errors"][0]["code"] == "unknown_phase"


def test_show(repo, github, capfd):
    git(repo, "branch", "feat/alpha", "origin/dev")
    code, out, _ = rk(repo, capfd, "show", "foxtrot", "--json")
    doc = document(out, "tasks-show.json")
    assert code == 0 and doc["result"]["task"]["state"] == "waiting"
    assert doc["result"]["dependencies"] == [
        {
            "id": "alpha",
            "title": "Claimed by a local branch",
            "status": "open",
            "state": "in_progress",
        }
    ]
    code, out, _ = rk(repo, capfd, "show", "nobody", "--json")
    doc = document(out, "tasks-show.json", ok=False)
    assert code == 1 and doc["errors"][0]["code"] == "unknown_task" and doc["result"] is None


def test_human_output(repo, github, capfd):
    git(repo, "branch", "feat/alpha", "origin/dev")
    code, out, err = rk(repo, capfd, "list")
    assert code == 0 and "alpha" in out and "in_progress" in out and err == ""
    code, out, _ = rk(repo, capfd, "show", "alpha")
    assert code == 0 and "branch: feat/alpha" in out and "Acceptance:" in out
    code, out, _ = rk(repo, capfd, "next")
    assert code == 0 and "golf" in out and "rk wt start --task golf" in out
    code, out, err = rk(repo, capfd, "list", "--offline")
    assert code == 0 and "PRs unknown" in err and "in_progress?" in out


def test_invalid_file_reports_every_error(repo, capfd):
    bad = TASKS + '\n[[tasks]]\nid = "alpha"\ntitle = "Again"\ntype = "nope"\nstray = 1\n'
    commit(repo, "tasks.toml", bad, "chore: break tasks")
    code, out, err = rk(repo, capfd, "check", "--json")
    doc = document(out, "tasks-check.json", ok=False)
    assert code == 1
    assert sorted(e["code"] for e in doc["errors"]) == [
        "bad_type",
        "duplicate_id",
        "missing_acceptance",
        "unknown_key",
    ]
    assert "tasks[9].stray" in out and "tasks.toml" in err
    for command in (["list"], ["show", "alpha"], ["next"]):
        code, out, _ = rk(repo, capfd, *command, "--json")
        assert code == 1 and json.loads(out)["errors"], command


def test_no_task_file_is_fine_and_a_configured_missing_one_is_not(clone, capfd):
    local = clone("plain")
    for command, schema in (
        ("check", "tasks-check.json"),
        ("list", "tasks-list.json"),
        ("show", "tasks-show.json"),
        ("next", "tasks-next.json"),
    ):
        args = [command, "x", "--json"] if command == "show" else [command, "--json"]
        code, out, _ = rk(local, capfd, *args)
        doc = document(out, schema)
        assert code == 0 and doc["result"]["present"] is False
    code, out, err = rk(local, capfd, "check")
    assert code == 0 and "no task file" in out

    commit(local, ".repo-kit.toml", '[tasks]\nfile = "work/tasks.toml"\n', "chore: tasks table")
    code, out, _ = rk(local, capfd, "check", "--json")
    doc = document(out, "tasks-check.json", ok=False)
    assert code == 1 and doc["errors"][0]["code"] == "task_file_missing"


def test_the_configured_path_is_used(clone, capfd):
    local = clone("custom")
    commit(local, ".repo-kit.toml", '[tasks]\nfile = "work/tasks.toml"\n', "chore: tasks table")
    commit(
        local,
        "work/tasks.toml",
        'schema = 1\n[[tasks]]\nid = "one"\ntitle = "One"\ntype = "feat"\nacceptance = ["x"]\n',
        "chore: add tasks",
    )
    code, out, _ = rk(local, capfd, "check", "--json")
    doc = document(out, "tasks-check.json")
    assert code == 0 and doc["result"] == {
        "file": "work/tasks.toml",
        "present": True,
        "tasks": 1,
        "phases": 0,
        "warnings": [],
    }


def test_bad_toml_and_newer_schema(repo, capfd):
    commit(repo, "tasks.toml", "schema = 1\n[[tasks\n", "chore: break tasks")
    code, out, _ = rk(repo, capfd, "check", "--json")
    assert code == 1 and json.loads(out)["errors"][0]["code"] == "bad_toml"
    commit(repo, "tasks.toml", "schema = 9\n", "chore: newer schema")
    code, out, _ = rk(repo, capfd, "check", "--json")
    doc = json.loads(out)
    assert code == 1 and doc["errors"][0]["code"] == "schema_version"
    assert "upgrade rk" in doc["errors"][0]["message"]


def test_rk_tasks_writes_nothing(repo, github, capfd):
    claim_everything(repo, github)
    before = git(repo, "status", "--porcelain")
    refs = git(repo, "for-each-ref")
    for command in (["check"], ["list"], ["show", "alpha"], ["next"]):
        rk(repo, capfd, *command, "--json")
    assert git(repo, "status", "--porcelain") == before and git(repo, "for-each-ref") == refs
