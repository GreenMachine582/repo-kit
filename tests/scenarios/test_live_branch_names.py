"""The branch names the live suite makes are ones `rk wt start` accepts, against a local origin
that has `dev`: the preconditions the live run meets before its first API call, checked offline."""

import pytest
from livelib import LABELS, live_branch

from repo_kit.worktree import start


@pytest.mark.parametrize("label", LABELS)
def test_wt_start_accepts_each_live_branch(clone, make_ctx, label):
    local = clone("local")
    branch = live_branch(label, 1797578993)
    path = start(make_ctx(local), branch, no_setup=True)
    assert path.is_dir()
