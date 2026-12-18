"""`rk wt publish`: the branch's commits re-created through the (fake) Git Data API, signed as the
App, with the same trees, and the local branch moved onto them."""

import subprocess

import pytest
from harness import commit, contains, git, remote_sha

from repo_kit import publish as publish_mod
from repo_kit.errors import RkError
from repo_kit.publish import with_co_author
from repo_kit.worktree import publish, start, sync


@pytest.fixture(autouse=True)
def token(monkeypatch):
    monkeypatch.setenv("GH_TOKEN", "fake-installation-token")


def advance_dev(clone, name: str, file: str) -> str:
    other = clone(name)
    git(other, "switch", "-q", "dev")
    sha = commit(other, file, f"{file}\n", f"feat: add {file}")
    git(other, "push", "-q", "origin", "HEAD:dev")
    return sha


def add_executable_and_symlink(path):
    """One commit with an executable script and a symlink (written as a 120000 index entry, so the
    test needs no symlink rights on Windows)."""
    script = path / "run.sh"
    script.write_text("#!/bin/sh\necho hi\n", encoding="utf-8")
    script.chmod(0o755)  # noqa: S103 - an executable is the point; filemode on POSIX must agree
    git(path, "add", "run.sh")
    git(path, "update-index", "--chmod=+x", "run.sh")
    target = subprocess.run(
        ["git", "hash-object", "-w", "--stdin"],
        cwd=path,
        input="x.txt",
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    git(path, "update-index", "--add", "--cacheinfo", f"120000,{target},link-to-x")
    git(path, "commit", "-q", "-m", "feat: add a script and a link")
    git(path, "checkout", "--", "link-to-x")  # write the link (or its stand-in) to the worktree


def test_publish_recreates_the_commits_and_moves_the_branch(clone, make_ctx, github):
    local = clone("local")
    path = start(make_ctx(local), "feat/x", no_setup=True)
    commit(path, "x.txt", message="feat: add x")
    commit(path, "gone.txt", message="feat: add a file to delete")
    add_executable_and_symlink(path)
    git(path, "rm", "-q", "gone.txt")
    git(path, "commit", "-q", "-m", "refactor: drop gone.txt")
    dev_sha = advance_dev(clone, "other", "dev.txt")  # so publish merges origin/dev too
    local_commits = git(path, "rev-list", "HEAD", "--not", "--remotes").split()

    ctx = make_ctx(path)
    done = publish(ctx)

    head = git(path, "rev-parse", "HEAD")
    merged_tree = git(path, "rev-parse", f"{local_commits[0]}^{{tree}}")  # before the dev merge
    assert remote_sha(local, "feat/x") == head
    assert done.published and done.branch == "feat/x" and done.base == "dev"
    assert len(done.commits) == 5  # four of the session's, and the merge of origin/dev
    assert contains(path, dev_sha, head)
    for old in local_commits:
        assert not contains(path, old, head)  # re-created, not pushed
    assert git(path, "status", "--porcelain") == ""
    # The session's last commit, re-created, has the tree it had here.
    assert git(path, "rev-parse", "HEAD^1^{tree}") == merged_tree
    modes = git(path, "ls-tree", "HEAD", "run.sh", "link-to-x")
    assert "100755 blob" in modes and "120000 blob" in modes
    assert "gone.txt" not in git(path, "ls-tree", "--name-only", "HEAD")
    # Signed as the App, with the session's author kept as a trailer.
    authors = set(git(path, "log", "--format=%an", f"{dev_sha}..HEAD").splitlines())
    assert authors == {"gth-release-bot[bot]"}
    assert all("Co-authored-by: " in message for message in github.commit_messages)
    assert all(c.verified for c in done.commits)
    assert git(path, "rev-parse", "--abbrev-ref", "feat/x@{upstream}") == "origin/feat/x"
    assert ctx.changed[-2:] == [
        "published 5 commit(s) to origin/feat/x through the GitHub API",
        "moved feat/x to the published commits",
    ]


def test_publish_moves_an_existing_branch_fast_forward(clone, make_ctx, github):
    local = clone("local")
    path = start(make_ctx(local), "feat/x", no_setup=True)
    commit(path, "x.txt", message="feat: add x")
    sync(make_ctx(path))  # origin/feat/x exists
    before = remote_sha(local, "feat/x")
    commit(path, "y.txt", message="feat: add y")

    done = publish(make_ctx(path))

    assert len(done.commits) == 1
    assert contains(path, before, remote_sha(local, "feat/x"))
    assert github.ref_updates == [("feat/x", git(path, "rev-parse", "HEAD"))]


def test_nothing_new_publishes_nothing(clone, make_ctx, github):
    local = clone("local")
    path = start(make_ctx(local), "feat/x", no_setup=True)
    commit(path, "x.txt", message="feat: add x")
    publish(make_ctx(path))
    github.ref_updates.clear()

    done = publish(make_ctx(path))

    assert not done.published and done.commits == ()
    assert github.ref_updates == []


def test_origin_moving_mid_publish_is_refused_and_changes_nothing_here(clone, make_ctx, github):
    local = clone("local")
    path = start(make_ctx(local), "feat/x", no_setup=True)
    commit(path, "x.txt", message="feat: add x")
    publish(make_ctx(path))
    commit(path, "y.txt", message="feat: add y")
    head = git(path, "rev-parse", "HEAD")

    def someone_pushes(branch):
        other = clone("racer")
        git(other, "switch", "-q", branch)
        commit(other, "z.txt", message="feat: add z")
        git(other, "push", "-q", "origin", branch)
        github.before_ref_update = None

    github.before_ref_update = someone_pushes
    with pytest.raises(RkError) as err:
        publish(make_ctx(path))

    assert err.value.code == "publish_rejected"
    assert git(path, "rev-parse", "HEAD") == head


def test_a_blob_over_the_limit_is_refused_before_anything_is_written(
    clone, make_ctx, github, monkeypatch
):
    monkeypatch.setattr(publish_mod, "MAX_BLOB", 10)
    local = clone("local")
    path = start(make_ctx(local), "feat/x", no_setup=True)
    commit(path, "big.bin", "more than ten bytes\n", "feat: add a big file")

    with pytest.raises(RkError) as err:
        publish(make_ctx(path))

    assert err.value.code == "blob_too_large"
    assert "big.bin" in str(err.value)
    assert github.blobs == [] and github.commit_messages == []
    assert remote_sha(local, "feat/x") is None


def test_no_token_refuses_before_any_merge(clone, make_ctx, monkeypatch):
    monkeypatch.delenv("GH_TOKEN")
    local = clone("local")
    path = start(make_ctx(local), "feat/x", no_setup=True)
    commit(path, "x.txt", message="feat: add x")
    advance_dev(clone, "other", "dev.txt")
    head = git(path, "rev-parse", "HEAD")

    with pytest.raises(RkError) as err:
        publish(make_ctx(path))

    assert err.value.code == "no_token" and err.value.exit_code == 3
    assert git(path, "rev-parse", "HEAD") == head


def test_unsigned_commits_are_published_and_flagged(clone, make_ctx, github):
    github.signs = False
    local = clone("local")
    path = start(make_ctx(local), "feat/x", no_setup=True)
    commit(path, "x.txt", message="feat: add x")
    ctx = make_ctx(path)
    said: list[str] = []
    ctx.say = said.append

    done = publish(ctx)

    assert done.published and not done.commits[0].verified
    assert any("didn't sign 1 of the 1" in line for line in said)


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        ("feat: x\n", "feat: x\n\nCo-authored-by: A <a@x>\n"),
        ("feat: x\n\nBody.\n", "feat: x\n\nBody.\n\nCo-authored-by: A <a@x>\n"),
        (
            "feat: x\n\nCo-authored-by: B <b@x>\n",
            "feat: x\n\nCo-authored-by: B <b@x>\nCo-authored-by: A <a@x>\n",
        ),
        ("feat: x\n\nco-authored-by: A <a@x>\n", "feat: x\n\nco-authored-by: A <a@x>\n"),
    ],
)
def test_co_author_trailer(message, expected):
    assert with_co_author(message, "A", "a@x") == expected
