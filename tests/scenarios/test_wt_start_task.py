"""`rk wt start --task <id>`: the task file as it is on `origin/<base>`, the ready rule, the
`--if-missing` reuse exception, `branch.<name>.rkTask`, the usage error and the JSON `task`."""

import json
import os
from pathlib import Path

import pytest
from harness import commit, git
from jsonschema import Draft202012Validator

import repo_kit
from repo_kit import git as repo_git
from repo_kit.cli import main
from repo_kit.config import UserConfig
from repo_kit.errors import RkError
from repo_kit.worktree import Context, start_worktree

SCHEMAS = Path(repo_kit.__file__).parent / "schemas"

TASKS = """\
schema = 1

[phases.p1]
title = "First"
order = 1

[phases.later]
title = "Later"
order = 9
parked = true

[[tasks]]
id = "alpha"
title = "Ready to start"
type = "feat"
phase = "p1"
acceptance = ["a"]

[[tasks]]
id = "bravo"
title = "Waits on alpha"
type = "fix"
phase = "p1"
depends_on = ["alpha"]
acceptance = ["b"]

[[tasks]]
id = "charlie"
title = "In a parked phase"
type = "docs"
phase = "later"
acceptance = ["c"]

[[tasks]]
id = "delta"
title = "Blocked outright"
type = "chore"
status = "blocked"
blocked_reason = "needs the container"
"""


@pytest.fixture
def local(clone):
    """A clone on `dev` whose origin has `tasks.toml`."""
    work = clone("local")
    git(work, "switch", "-q", "dev")
    commit(work, "tasks.toml", TASKS, "chore: add tasks")
    git(work, "push", "-q", "origin", "dev")
    return work


def push_tasks(clone, text):
    """Change `tasks.toml` on origin from another clone, so `local`'s own file goes stale."""
    other = clone("other")
    git(other, "switch", "-q", "dev")
    commit(other, "tasks.toml", text, "chore: change tasks")
    git(other, "push", "-q", "origin", "dev")


def start_task(make_ctx, work, task, **kwargs):
    ctx = make_ctx(work)
    kwargs.setdefault("no_setup", True)
    return ctx, start_worktree(ctx, None, task=task, **kwargs)


def test_a_ready_task_starts_on_its_branch_and_records_the_task(local, make_ctx):
    ctx, started = start_task(make_ctx, local, "alpha")
    assert started.branch == "feat/alpha" and started.task == "alpha" and not started.existed
    assert started.path.is_dir() and started.base == "dev"
    assert git(local, "config", "--get", "branch.feat/alpha.rkTask") == "alpha"
    assert git(local, "config", "--get", "branch.feat/alpha.rkBase") == "dev"
    assert "recorded branch.feat/alpha.rkTask = alpha" in ctx.changed


def test_a_plain_branch_has_no_task(local, make_ctx):
    started = start_worktree(make_ctx(local), "feat/plain", no_setup=True)
    assert started.task is None
    assert repo_git.config_get(local, "branch.feat/plain.rkTask") is None


@pytest.mark.parametrize(
    ("task", "reason"),
    [
        ("bravo", "waiting"),
        ("charlie", "parked"),
        ("delta", "blocked"),
    ],
)
def test_a_task_that_is_not_ready_is_refused_and_nothing_is_made(local, make_ctx, task, reason):
    with pytest.raises(RkError) as caught:
        start_task(make_ctx, local, task)
    assert caught.value.code == "task_not_ready"
    assert f"is {reason}, not ready" in str(caught.value)
    assert git(local, "branch", "--format=%(refname:short)").split() == ["dev", "main"]
    assert git(local, "worktree", "list").count("\n") == 0


def test_a_waiting_task_names_a_dependency_whose_pr_merged(local, make_ctx, github):
    github.add_pr("feat/alpha", merged=True)
    with pytest.raises(RkError) as caught:
        start_task(make_ctx, local, "bravo")
    message = str(caught.value)
    assert caught.value.code == "task_not_ready" and "is waiting, not ready" in message
    assert "alpha (PR #1 is merged but the task is not marked done)" in message
    assert "rk tasks check --merged" in message


def test_a_waiting_task_with_an_unmerged_dependency_says_nothing_about_merging(
    local, make_ctx, github
):
    github.add_pr("feat/alpha")
    with pytest.raises(RkError) as caught:
        start_task(make_ctx, local, "bravo")
    assert "it waits on alpha" in str(caught.value) and "merged" not in str(caught.value)


def test_a_task_started_twice_is_in_progress(local, make_ctx):
    start_task(make_ctx, local, "alpha")
    with pytest.raises(RkError) as caught:
        start_task(make_ctx, local, "alpha")
    assert caught.value.code == "task_not_ready" and "in_progress" in str(caught.value)


def test_an_open_pr_claims_the_task(local, make_ctx, github):
    github.add_pr("feat/alpha")
    with pytest.raises(RkError) as caught:
        start_task(make_ctx, local, "alpha")
    assert caught.value.code == "task_not_ready"


def test_if_missing_reuses_rks_own_worktree_though_the_task_is_in_progress(local, make_ctx):
    _, first = start_task(make_ctx, local, "alpha")
    git(local, "config", "--unset", "branch.feat/alpha.rkTask")
    head = git(first.path, "rev-parse", "HEAD")

    ctx, again = start_task(make_ctx, local, "alpha", if_missing=True)

    assert again.existed and again.path == first.path and again.task == "alpha"
    assert git(first.path, "rev-parse", "HEAD") == head
    assert git(local, "config", "--get", "branch.feat/alpha.rkTask") == "alpha"
    assert ctx.changed == ["repaired branch.feat/alpha.rkTask = alpha"]
    # A second retry has nothing left to repair.
    ctx, _ = start_task(make_ctx, local, "alpha", if_missing=True)
    assert ctx.changed == []


def test_if_missing_does_not_excuse_any_other_claim(local, make_ctx):
    git(local, "branch", "feat/alpha", "origin/dev")  # a branch, but not rk's worktree for it
    with pytest.raises(RkError) as caught:
        start_task(make_ctx, local, "alpha", if_missing=True)
    assert caught.value.code == "task_not_ready"


def test_the_task_file_is_read_from_origin_not_the_main_checkout(local, make_ctx, clone):
    # Origin now says bravo needs nothing, and alpha is done. The main checkout still has the
    # old file on disk.
    new = TASKS.replace('depends_on = ["alpha"]\n', "").replace(
        'title = "Ready to start"\ntype = "feat"\nphase = "p1"',
        'title = "Ready to start"\ntype = "feat"\nphase = "p1"\nstatus = "done"',
    )
    push_tasks(clone, new)
    assert '"alpha"' in (local / "tasks.toml").read_text(encoding="utf-8")
    assert "status" not in (local / "tasks.toml").read_text(encoding="utf-8").split("bravo")[0]

    _, started = start_task(make_ctx, local, "bravo")
    assert started.branch == "fix/bravo"

    with pytest.raises(RkError) as caught:
        start_task(make_ctx, local, "alpha")
    assert caught.value.code == "task_not_ready" and "is done" in str(caught.value)


def test_an_unknown_task_and_a_missing_file_are_refused(local, make_ctx, clone):
    with pytest.raises(RkError) as caught:
        start_task(make_ctx, local, "nope")
    assert caught.value.code == "unknown_task"

    other = clone("other")
    git(other, "switch", "-q", "dev")
    git(other, "rm", "-q", "tasks.toml")
    git(other, "commit", "-q", "-m", "chore: drop tasks")
    git(other, "push", "-q", "origin", "dev")
    with pytest.raises(RkError) as caught:
        start_task(make_ctx, local, "alpha")
    assert caught.value.code == "task_file_missing"


def test_an_invalid_task_file_on_origin_is_refused_with_its_errors(local, make_ctx, clone):
    push_tasks(clone, 'schema = 1\n[[tasks]]\nid = "Bad Id"\n')
    with pytest.raises(RkError) as caught:
        start_task(make_ctx, local, "alpha")
    assert {e.code for e in caught.value.errors} >= {"bad_id", "bad_type"}


def test_the_task_and_a_branch_are_exclusive(local, make_ctx):
    with pytest.raises(RkError) as caught:
        start_worktree(make_ctx(local), "feat/x", task="alpha", no_setup=True)
    assert caught.value.code == "usage"
    with pytest.raises(RkError):
        start_worktree(make_ctx(local), None, no_setup=True)


# --- the command line ------------------------------------------------------------------------


def _validator(name):
    return Draft202012Validator(json.loads((SCHEMAS / name).read_text(encoding="utf-8")))


@pytest.fixture
def cli_env(monkeypatch, wt_root, github):
    real = Context.load.__func__

    def load(cls, cwd, github_=None, user_config=None):
        return real(
            cls,
            cwd,
            github=github_ or github,
            user_config=user_config or UserConfig(worktree_root=wt_root),
        )

    monkeypatch.setattr(Context, "load", classmethod(load))


def run(cwd, capfd, *argv):
    old = Path.cwd()
    os.chdir(cwd)
    try:
        code = main(list(argv))
    finally:
        os.chdir(old)
    captured = capfd.readouterr()
    return code, captured.out, captured.err


def test_json_names_the_task(local, cli_env, capfd):
    code, out, _ = run(local, capfd, "wt", "start", "--task", "alpha", "--no-setup", "--json")
    doc = json.loads(out)
    _validator("envelope.json").validate(doc)
    _validator("wt-start.json").validate(doc["result"])
    assert code == 0 and doc["ok"] and doc["result"]["task"] == "alpha"
    assert doc["result"]["branch"] == "feat/alpha"
    assert "recorded branch.feat/alpha.rkTask = alpha" in doc["changed"]


def test_json_refusal_is_a_document_with_the_code(local, cli_env, capfd):
    code, out, _ = run(local, capfd, "wt", "start", "--task", "bravo", "--no-setup", "--json")
    doc = json.loads(out)
    _validator("envelope.json").validate(doc)
    assert code == 1 and not doc["ok"] and doc["result"] is None
    assert doc["errors"][0]["code"] == "task_not_ready"


def test_json_without_a_task_says_null(local, cli_env, capfd):
    _, out, _ = run(local, capfd, "wt", "start", "feat/plain", "--no-setup", "--json")
    doc = json.loads(out)
    _validator("wt-start.json").validate(doc["result"])
    assert doc["result"]["task"] is None


@pytest.mark.parametrize(
    "argv",
    [
        ["wt", "start", "feat/x", "--task", "alpha"],
        ["wt", "start"],
    ],
    ids=["both", "neither"],
)
def test_a_branch_and_a_task_together_or_neither_is_a_usage_error(local, cli_env, capfd, argv):
    with pytest.raises(SystemExit) as caught:
        run(local, capfd, *argv)
    assert caught.value.code == 2
    assert "--task" in capfd.readouterr().err


def test_task_is_not_an_unattended_override(local, cli_env, capfd, monkeypatch):
    monkeypatch.setenv("RK_UNATTENDED", "1")
    code, out, _ = run(local, capfd, "wt", "start", "--task", "alpha", "--no-setup", "--json")
    doc = json.loads(out)
    assert code == 0 and doc["ok"] and doc["result"]["task"] == "alpha"
