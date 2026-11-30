"""`wt start` against the per-repo write lock: refused while another process holds it, setup runs
with it released, reads stay lock-free."""

import json
import subprocess
import sys

import pytest
from harness import commit, git
from test_wt_json import cli_env, run  # noqa: F401  (cli_env is a fixture)

from repo_kit import lock
from repo_kit.errors import RkError
from repo_kit.worktree import list_worktrees, start

HOLD = """
import sys, time
from pathlib import Path
from repo_kit import lock
with lock.repo_lock(Path(sys.argv[1]), command="wt sync"):
    print("ready", flush=True)
    time.sleep(120)
"""


@pytest.fixture
def held(clone):
    """A local clone whose repo lock is held by a child process."""
    local = clone("local")
    proc = subprocess.Popen(
        [sys.executable, "-c", HOLD, str(local)], stdout=subprocess.PIPE, text=True
    )
    assert proc.stdout is not None
    assert proc.stdout.readline().strip() == "ready"
    yield local
    proc.kill()
    proc.wait()
    proc.stdout.close()


def test_start_refuses_while_locked(held, make_ctx, monkeypatch):
    monkeypatch.setenv(lock.TIMEOUT_ENV, "0")
    with pytest.raises(RkError) as caught:
        start(make_ctx(held), "feat/x", no_setup=True)
    assert caught.value.code == "repo_locked"
    assert "wt sync" in str(caught.value)


def test_start_json_refusal_is_repo_locked(held, cli_env, capfd, monkeypatch):  # noqa: F811
    monkeypatch.setenv(lock.TIMEOUT_ENV, "0")
    code, out, _ = run(held, capfd, "wt", "start", "feat/x", "--no-setup", "--json")
    doc = json.loads(out)
    assert code == 1 and not doc["ok"]
    assert doc["errors"][0]["code"] == "repo_locked"


def test_setup_runs_with_the_lock_released(clone, make_ctx, monkeypatch):
    local = clone("local")
    python = sys.executable.replace("\\", "/")
    commit(
        local,
        "trylock.py",
        "from pathlib import Path\n"
        "from repo_kit import lock\n"
        "from repo_kit.errors import RkError\n"
        "try:\n"
        "    with lock.repo_lock(Path.cwd(), command='setup'):\n"
        "        Path('made.txt').write_text('got it')\n"
        "except RkError as exc:\n"
        "    Path('made.txt').write_text(exc.code)\n",
    )
    commit(local, ".repo-kit.toml", f"[worktree]\nsetup = ['{python} trylock.py']\n")
    git(local, "push", "-q", "origin", "HEAD:dev")
    monkeypatch.setenv(lock.TIMEOUT_ENV, "0")

    path = start(make_ctx(local), "feat/x")
    assert (path / "made.txt").read_text() == "got it"


def test_wt_list_works_while_locked(held, make_ctx, monkeypatch):
    monkeypatch.setenv(lock.TIMEOUT_ENV, "0")
    assert list_worktrees(make_ctx(held)) == 0
