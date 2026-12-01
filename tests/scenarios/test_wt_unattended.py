"""`wt done` and `wt start` in unattended mode, on real worktrees."""

import json
import sys

import pytest
from harness import commit, git
from test_wt_json import cli_env, run  # noqa: F401  (cli_env is a fixture)

from repo_kit import unattended
from repo_kit.worktree import start


@pytest.fixture(autouse=True)
def _unattended_env(monkeypatch):
    # `main` writes the prompt variables into os.environ: have monkeypatch put them back.
    for name in ("GIT_TERMINAL_PROMPT", "GH_PROMPT_DISABLED"):
        monkeypatch.setenv(name, "")
    monkeypatch.setenv(unattended.ENV, "1")
    unattended.set_flag(False)
    yield
    unattended.set_flag(False)


def test_override_is_refused_and_nothing_is_removed(clone, make_ctx, cli_env, capfd):  # noqa: F811
    local = clone("local")
    path = start(make_ctx(local), "feat/x", no_setup=True)
    code, out, _ = run(local, capfd, "wt", "done", "feat/x", "--allow-unmerged", "--json")
    doc = json.loads(out)
    assert code == 1 and not doc["ok"]
    assert doc["errors"][0]["code"] == "unattended_override"
    assert path.is_dir()
    assert "feat/x" in git(local, "branch", "--list", "feat/x")


def test_plain_done_of_a_finished_branch_works(clone, make_ctx, cli_env, capfd):  # noqa: F811
    local = clone("local")
    path = start(make_ctx(local), "feat/x", no_setup=True)
    code, out, _ = run(local, capfd, "wt", "done", "feat/x", "--json")
    doc = json.loads(out)
    assert code == 0 and doc["ok"]
    assert not path.exists()
    assert git(local, "branch", "--list", "feat/x").strip() == ""


def test_setup_reading_stdin_gets_eof(clone, make_ctx):
    local = clone("local")
    python = sys.executable.replace("\\", "/")
    commit(
        local,
        "readin.py",
        "import sys\nfrom pathlib import Path\n"
        "Path('got.txt').write_text(repr(sys.stdin.read()))\n",
    )
    commit(local, ".repo-kit.toml", f"[worktree]\nsetup = ['{python} readin.py']\n")
    git(local, "push", "-q", "origin", "HEAD:dev")
    unattended.set_flag(True)
    path = start(make_ctx(local), "feat/y")
    assert (path / "got.txt").read_text() == "''"
