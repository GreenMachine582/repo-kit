"""`wt done` of a throwaway worktree started from a local base that was never pushed."""

import pytest
from harness import commit, git

from repo_kit import unattended
from repo_kit.errors import RkError
from repo_kit.worktree import done, start


@pytest.fixture
def scout(clone, make_ctx):
    local = clone("local")
    builder = start(make_ctx(local), "feat/builder", no_setup=True)
    commit(builder, "builder.txt", message="feat: builder work")  # local only, never pushed
    path = start(make_ctx(local), "feat/scout", from_branch="feat/builder", no_setup=True)
    return local, path


def test_throwaway_from_a_local_unpushed_base_is_removed_with_no_flags(scout, make_ctx):
    local, path = scout
    ctx = make_ctx(local)
    done(ctx, "feat/scout")
    assert not path.exists()
    assert git(local, "branch", "--list", "feat/scout") == ""
    assert git(local, "branch", "--list", "feat/builder") != ""


def test_throwaway_is_removed_when_unattended(scout, make_ctx, monkeypatch):
    local, path = scout
    monkeypatch.setenv(unattended.ENV, "1")
    unattended.set_flag(True)
    try:
        done(make_ctx(local), "feat/scout")
    finally:
        unattended.set_flag(False)
    assert not path.exists()


def test_a_commit_on_top_of_the_local_base_is_still_refused(scout, make_ctx):
    local, path = scout
    commit(path, "scout.txt", message="feat: scout work")
    with pytest.raises(RkError, match="refusing to remove feat/scout") as exc:
        done(make_ctx(local), "feat/scout")
    message = str(exc.value)
    assert "1 unpushed commit(s)" in message
    assert "scout work" in message and "builder work" not in message
    assert "no PR was found" in message
    assert path.exists()
