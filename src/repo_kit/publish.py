"""`rk wt publish`: re-create a branch's local commits on GitHub through the Git Data API.

Agents hold no signing key. GitHub signs a commit an App makes through the API, so the commits
land Verified, but only when the request names no author or committer: the App is the author, and
the local author is kept as a `Co-authored-by:` trailer. Trees are re-created file by file and
must come back with the local tree's SHA, so the content and modes are byte-for-byte the same.
The branch only ever moves fast-forward, once, after every commit exists; then the local branch is
moved onto the published commits, which carry the same trees, so the worktree doesn't change.
"""

from __future__ import annotations

import os
import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from repo_kit import git
from repo_kit.errors import EnvironmentProblem, RkError
from repo_kit.github import GitHub, TreeEntry

# The Git Data API took a 40 MiB blob and refused 45 MiB (wt-publish-spike, 2026-12-09).
MAX_BLOB = 40 * 1024 * 1024

_SUBMODULE_MODE = "160000"


@dataclass(frozen=True)
class PublishedCommit:
    local: str
    published: str
    verified: bool


@dataclass(frozen=True)
class Published:
    head: str  # the branch's head after publishing (unchanged if there was nothing to publish)
    commits: tuple[PublishedCommit, ...]
    moved_ref: bool  # whether origin's branch was created or moved


def require_token() -> None:
    """The token comes only from GH_TOKEN: rk mints nothing."""
    if not os.environ.get("GH_TOKEN", "").strip():
        raise EnvironmentProblem(
            "`rk wt publish` needs a GitHub App installation token in GH_TOKEN, so GitHub signs "
            "the commits it makes. Nothing was merged or published.",
            code="no_token",
        )


def with_co_author(message: str, name: str, email: str) -> str:
    """`message` with a `Co-authored-by:` trailer for the local author, unless it has one."""
    if re.search(rf"^co-authored-by:.*<{re.escape(email)}>\s*$", message, re.IGNORECASE | re.M):
        return message
    body = message.rstrip("\n")
    last = body.rsplit("\n\n", 1)
    trailers = len(last) == 2 and all(
        re.match(r"^[\w-]+: \S", line) for line in last[1].splitlines()
    )
    separator = "\n" if trailers else "\n\n"  # join an existing trailer block, else start one
    return f"{body}{separator}Co-authored-by: {name} <{email}>\n"


def _entry(change: git.TreeChange) -> TreeEntry:
    kind = "commit" if change.mode == _SUBMODULE_MODE else "blob"
    return TreeEntry(change.path, change.mode, change.sha, kind)


def _size(n: int) -> str:
    return f"{n / (1024 * 1024):.1f} MiB"


def publish_branch(
    github: GitHub,
    cwd: Path,
    branch: str,
    *,
    remote_has_branch: bool,
    say: Callable[[str], None],
    changed: list[str],
) -> Published:
    head = git.out(["rev-parse", "HEAD"], cwd)
    commits = git.commits_to_publish(cwd, head)
    if not commits and remote_has_branch:
        return Published(head, (), moved_ref=False)

    blobs = git.new_blobs(cwd, head)
    too_big = [b for b in blobs if b.size > MAX_BLOB]
    if too_big:
        listing = "\n".join(f"  {b.path or b.sha} ({_size(b.size)})" for b in too_big)
        raise RkError(
            f"GitHub's API takes files up to {_size(MAX_BLOB)}, and these are bigger:\n{listing}\n"
            "Nothing was published. Keep large files out of the branch "
            "(Git LFS, or a release asset).",
            code="blob_too_large",
        )

    for blob in blobs:
        stored = github.create_blob(git.blob_bytes(cwd, blob.sha))
        if stored != blob.sha:
            raise RkError(
                f"GitHub stored {blob.path} as {stored}, not {blob.sha}. Nothing was published.",
                code="tree_mismatch",
            )

    mapping: dict[str, str] = {}
    published: list[PublishedCommit] = []
    for commit in commits:
        parents = git.commit_parents(cwd, commit)
        local_tree = git.tree_sha(cwd, commit)
        if parents:
            base_tree = git.tree_sha(cwd, parents[0])
            changes = git.tree_changes(cwd, parents[0], commit)
            tree = (
                github.create_tree(base_tree, [_entry(c) for c in changes])
                if changes
                else base_tree
            )
        else:
            tree = github.create_tree(
                None, [_entry(c) for c in git.tree_changes(cwd, None, commit)]
            )
        if tree != local_tree:
            raise RkError(
                f"GitHub built tree {tree} for {commit[:12]}, but its local tree is {local_tree}. "
                f"origin/{branch} was not moved.",
                code="tree_mismatch",
            )
        name, email = git.commit_author(cwd, commit)
        message = with_co_author(git.commit_message(cwd, commit), name, email)
        made = github.create_commit(message, tree, [mapping.get(p, p) for p in parents])
        mapping[commit] = made.sha
        published.append(PublishedCommit(commit, made.sha, made.verified))

    new_head = mapping.get(head, head)
    moved = (
        github.update_ref(branch, new_head)
        if remote_has_branch
        else github.create_ref(branch, new_head)
    )
    if not moved:
        raise RkError(
            f"origin/{branch} moved while publishing, so it wasn't updated (fast-forward only). "
            f"Run `rk wt publish` again. {branch} is unchanged here.",
            code="publish_rejected",
        )
    changed.append(
        f"published {len(published)} commit(s) to origin/{branch} through the GitHub API"
        if published
        else f"created origin/{branch} through the GitHub API"
    )
    unsigned = [c for c in published if not c.verified]
    if unsigned:
        say(
            f"warning: GitHub didn't sign {len(unsigned)} of the {len(published)} published "
            "commit(s): GH_TOKEN is likely not an App installation token, and signed-commit "
            "rules will block them"
        )

    git.fetch(cwd)
    remote_head = git.out(["rev-parse", f"refs/remotes/origin/{branch}"], cwd)
    if remote_head != new_head or git.tree_sha(cwd, remote_head) != git.tree_sha(cwd, head):
        raise RkError(
            f"origin/{branch} is {remote_head} after publishing, not {new_head} with HEAD's tree: "
            f"{branch} was left as it was here. Check origin/{branch} before going on.",
            code="tree_mismatch",
        )
    if new_head != head:
        git.run(["update-ref", f"refs/heads/{branch}", new_head, head], cwd)
        changed.append(f"moved {branch} to the published commits")
    git.run(["branch", f"--set-upstream-to=origin/{branch}", branch], cwd)
    return Published(new_head, tuple(published), moved_ref=True)
