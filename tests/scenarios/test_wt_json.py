"""`--json` on `wt start|sync|done|list`: one `rk/1` document on stdout, nothing else, and every
document valid against the shipped schemas."""

import json
import os
import sys
from pathlib import Path

import pytest
from harness import commit, git
from jsonschema import Draft202012Validator

import repo_kit
from repo_kit.cli import main
from repo_kit.config import UserConfig
from repo_kit.worktree import Context, start, sync

SCHEMAS = Path(repo_kit.__file__).parent / "schemas"


def _validator(name: str) -> Draft202012Validator:
    return Draft202012Validator(json.loads((SCHEMAS / name).read_text(encoding="utf-8")))


def check_document(text: str, result_schema: str) -> dict:
    doc = json.loads(text)
    _validator("envelope.json").validate(doc)
    if doc["ok"]:
        _validator(result_schema).validate(doc["result"])
    return doc


@pytest.fixture
def cli_env(monkeypatch, wt_root, github):
    """`rk` run from a chosen folder, with the fake PR store and `wt_root`."""
    real = Context.load.__func__
    fake = github

    def load(cls, cwd, github=None, user_config=None):
        return real(
            cls,
            cwd,
            github=github or fake,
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


def test_start_success(clone, cli_env, capfd):
    local = clone("local")
    code, out, _ = run(local, capfd, "wt", "start", "feat/j", "--no-setup", "--json")
    doc = check_document(out, "wt-start.json")
    assert code == 0 and doc["ok"] and doc["command"] == "wt start" and doc["errors"] == []
    assert doc["result"]["branch"] == "feat/j"
    assert doc["result"]["base"] == "dev"
    assert doc["result"]["start_point"] == "origin/dev"
    assert Path(doc["result"]["path"]).is_dir()
    assert doc["changed"][0] == "created branch feat/j from origin/dev"


def test_start_refusal_is_a_document(clone, make_ctx, cli_env, capfd):
    local = clone("local")
    start(make_ctx(local), "feat/j", no_setup=True)
    code, out, err = run(local, capfd, "wt", "start", "feat/j", "--no-setup", "--json")
    doc = check_document(out, "wt-start.json")
    assert code == 1 and not doc["ok"] and doc["result"] is None
    assert doc["errors"][0]["code"] == "branch_exists"
    assert doc["errors"][0]["override"] is None
    assert "already exists" in err


def test_invalid_branch_code(clone, cli_env, capfd):
    code, out, _ = run(clone("local"), capfd, "wt", "start", "nope", "--json")
    doc = check_document(out, "wt-start.json")
    assert code == 1 and doc["errors"][0]["code"] == "invalid_branch"


def test_setup_output_stays_off_stdout(clone, cli_env, capfd):
    local = clone("local")
    python = sys.executable.replace("\\", "/")
    commit(
        local,
        ".repo-kit.toml",
        f"[worktree]\nsetup = ['''{python} -c \"print('hello-' + 'from-setup')\"''']\n",
    )
    git(local, "push", "-q", "origin", "HEAD:dev")
    code, out, err = run(local, capfd, "wt", "start", "feat/j", "--json")
    doc = check_document(out, "wt-start.json")
    assert code == 0 and "hello-from-setup" not in out
    assert "hello-from-setup" in err
    assert any("ran setup" in line for line in doc["changed"])


def test_sync_success_and_conflict(clone, make_ctx, cli_env, capfd):
    local = clone("local")
    path = start(make_ctx(local), "feat/x", no_setup=True)
    commit(path, "x.txt", message="feat: add x")

    code, out, _ = run(path, capfd, "wt", "sync", "--json")
    doc = check_document(out, "wt-sync.json")
    assert code == 0
    assert doc["result"] == {"branch": "feat/x", "base": "dev", "pushed": True}
    assert "pushed feat/x to origin" in doc["changed"]

    other = clone("other")
    git(other, "switch", "-q", "dev")
    commit(other, "x.txt", "different\n", "feat: add x differently")
    git(other, "push", "-q", "origin", "dev")
    code, out, _ = run(path, capfd, "wt", "sync", "--json")
    doc = check_document(out, "wt-sync.json")
    assert code == 1 and not doc["ok"]
    assert doc["errors"][0]["code"] == "merge_conflict"


def test_done_collects_every_refusal_with_its_override(clone, make_ctx, cli_env, capfd):
    local = clone("local")
    path = start(make_ctx(local), "feat/x", no_setup=True)
    commit(path, "x.txt", message="feat: add x")  # never pushed, no PR
    code, out, _ = run(local, capfd, "wt", "done", "feat/x", "--json")
    doc = check_document(out, "wt-done.json")
    assert code == 1 and not doc["ok"]
    assert [(e["code"], e["override"]) for e in doc["errors"]] == [
        ("unmerged", "--allow-unmerged"),
        ("unpushed", "--delete-unpushed"),
    ]


def test_done_success(clone, make_ctx, cli_env, capfd):
    local = clone("local")
    path = start(make_ctx(local), "feat/x", no_setup=True)
    code, out, _ = run(local, capfd, "wt", "done", "feat/x", "--json")
    doc = check_document(out, "wt-done.json")
    assert code == 0
    assert doc["result"] == {"branch": "feat/x", "removed_path": str(path)}
    assert not path.exists()


def test_publish_success_and_no_token(clone, make_ctx, cli_env, capfd, monkeypatch):
    local = clone("local")
    path = start(make_ctx(local), "feat/x", no_setup=True)
    commit(path, "x.txt", message="feat: add x")

    monkeypatch.delenv("GH_TOKEN", raising=False)
    code, out, _ = run(path, capfd, "wt", "publish", "--json")
    doc = check_document(out, "wt-publish.json")
    assert code == 3 and doc["errors"][0]["code"] == "no_token" and doc["changed"] == []

    monkeypatch.setenv("GH_TOKEN", "fake-installation-token")
    code, out, _ = run(path, capfd, "wt", "publish", "--json")
    doc = check_document(out, "wt-publish.json")
    assert code == 0
    result = doc["result"]
    assert (result["branch"], result["base"], result["published"]) == ("feat/x", "dev", True)
    assert [c["verified"] for c in result["commits"]] == [True]
    assert result["commits"][0]["published"] == git(path, "rev-parse", "HEAD")


def test_done_without_worktree(clone, cli_env, capfd):
    code, out, _ = run(clone("local"), capfd, "wt", "done", "feat/none", "--json")
    doc = check_document(out, "wt-done.json")
    assert code == 1 and doc["errors"][0]["code"] == "no_worktree"


def test_list(clone, make_ctx, github, cli_env, capfd):
    local = clone("local")
    path = start(make_ctx(local), "feat/open", no_setup=True)
    commit(path, "o.txt", message="feat: add o")
    sync(make_ctx(path))
    github.add_pr("feat/open")
    start(make_ctx(local), "feat/bare", no_setup=True)

    code, out, _ = run(local, capfd, "wt", "list", "--json")
    doc = check_document(out, "wt-list.json")
    assert code == 0 and doc["changed"] == []
    rows = {w["branch"]: w for w in doc["result"]["worktrees"]}
    assert rows["feat/open"]["pr"]["state"] == "open"
    assert rows["feat/bare"]["pr"] is None
    assert doc["result"]["prs_known"] is True


def test_list_empty(clone, cli_env, capfd):
    code, out, _ = run(clone("local"), capfd, "wt", "list", "--json")
    doc = check_document(out, "wt-list.json")
    assert code == 0 and doc["result"]["worktrees"] == []
