"""The per-repo write lock: an OS file lock in the git common dir, held by one process at a time."""

import subprocess
import sys
from pathlib import Path

import pytest

from repo_kit import lock
from repo_kit.errors import RkError

HOLD = """
import sys, time
from pathlib import Path
from repo_kit import lock
with lock.repo_lock(Path(sys.argv[1]), command="hold"):
    print("ready", flush=True)
    time.sleep(120)
"""


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    return root


@pytest.fixture
def holder(repo):
    """A child process that holds the lock until it is killed."""
    proc = subprocess.Popen(
        [sys.executable, "-c", HOLD, str(repo)],
        stdout=subprocess.PIPE,
        text=True,
    )
    assert proc.stdout is not None
    assert proc.stdout.readline().strip() == "ready"
    yield proc
    proc.kill()
    proc.wait()
    proc.stdout.close()


def test_acquire_and_release(repo):
    with lock.repo_lock(repo, command="t"):
        assert (repo / ".git" / "rk.lock").is_file()
    with lock.repo_lock(repo, command="t"):  # taken again: it was released
        pass


def test_reentrant_in_one_process(repo):
    with lock.repo_lock(repo, command="outer"), lock.repo_lock(repo, command="inner"):
        pass
    with lock.repo_lock(repo, command="again"):  # fully released after the nesting
        pass


def test_released_when_the_block_raises(repo):
    with pytest.raises(ValueError), lock.repo_lock(repo, command="t"):
        raise ValueError("boom")
    with lock.repo_lock(repo, command="t"):
        pass


def test_holder_note_is_written_and_read(repo):
    with lock.repo_lock(repo, command="wt start"):
        note = lock.read_holder(lock.lock_path(repo))
    assert note is not None
    assert note["command"] == "wt start"
    assert isinstance(note["pid"], int) and note["host"] and note["since"]


def test_refuses_at_once_while_a_child_holds_it(repo, holder, monkeypatch):
    monkeypatch.setenv(lock.TIMEOUT_ENV, "0")
    with pytest.raises(RkError) as caught, lock.repo_lock(repo, command="wt start"):
        pass
    assert caught.value.code == "repo_locked"
    assert "rk hold" in str(caught.value) and "pid" in str(caught.value)


def test_a_short_wait_times_out(repo, holder, monkeypatch):
    monkeypatch.setenv(lock.TIMEOUT_ENV, "0.5")
    with pytest.raises(RkError) as caught, lock.repo_lock(repo, command="t"):
        pass
    assert caught.value.code == "repo_locked"


def test_no_stale_lock_after_the_holder_is_killed(repo, holder, monkeypatch):
    monkeypatch.setenv(lock.TIMEOUT_ENV, "0")
    holder.kill()
    holder.wait()
    with lock.repo_lock(repo, command="t"):
        pass


def test_bad_timeout_is_an_error(repo, monkeypatch):
    monkeypatch.setenv(lock.TIMEOUT_ENV, "soon")
    with pytest.raises(RkError) as caught, lock.repo_lock(repo, command="t"):
        pass
    assert caught.value.code == "bad_lock_timeout"


def test_same_lock_from_a_worktree_and_the_main_checkout(repo, monkeypatch):
    subprocess.run(
        [
            "git",
            "-c",
            "user.name=t",
            "-c",
            "user.email=t@t",
            "commit",
            "-q",
            "--allow-empty",
            "-m",
            "x",
        ],
        cwd=repo,
        check=True,
    )
    other = repo.parent / "other"
    subprocess.run(["git", "worktree", "add", "-q", "-b", "b", str(other)], cwd=repo, check=True)
    monkeypatch.setenv(lock.TIMEOUT_ENV, "0")
    assert Path(lock.lock_path(other)) == Path(lock.lock_path(repo))
