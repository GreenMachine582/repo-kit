"""Thin wrappers over the `git` CLI.

List-argument `subprocess` calls and `pathlib` paths only, so they behave the same on Windows.
Nothing here rebases or force-pushes: there is deliberately no wrapper that could.
"""

from __future__ import annotations

import os
import re
import subprocess
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from repo_kit.errors import EnvironmentProblem, RkError

# The oldest Git rk supports. Everything rk runs (`worktree add -b`, `worktree list --porcelain`,
# `merge --no-edit`, `rev-list --not --remotes`, `push -u`) works well before this; 2.38 is the
# floor we test against and `doctor` reports.
MIN_GIT = (2, 38)


# Where repo-kit's releases are published: `rk upgrade` resolves a tag's commit here.
REPO_KIT_REMOTE = "https://github.com/GreenMachine582/repo-kit.git"
_SHA = re.compile(r"[0-9a-f]{40}")


class GitError(RkError):
    """A git command failed."""


class GitEnvironmentError(GitError, EnvironmentProblem):
    """Git itself is missing, or the remote can't be reached (exit 3)."""

    exit_code = 3


def run(
    args: list[str], cwd: Path, check: bool = True, *, input: str | None = None
) -> subprocess.CompletedProcess[str]:
    """Run `git <args>` in `cwd` and capture its output."""
    proc = subprocess.run(
        ["git", *args],
        cwd=cwd,
        input=input,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if check and proc.returncode != 0:
        detail = (proc.stderr or proc.stdout).strip()
        raise GitError(f"`git {' '.join(args)}` failed in {cwd}:\n{detail}")
    return proc


def out(args: list[str], cwd: Path) -> str:
    return run(args, cwd).stdout.strip()


# --- version -------------------------------------------------------------------------------


def parse_version(text: str) -> tuple[int, int]:
    """`git version 2.47.1.windows.1` -> (2, 47)."""
    match = re.search(r"(\d+)\.(\d+)", text)
    if not match:
        raise GitError(f"can't read the Git version from {text!r}")
    return int(match[1]), int(match[2])


def version(cwd: Path) -> tuple[int, int]:
    try:
        return parse_version(out(["--version"], cwd))
    except FileNotFoundError as exc:
        raise GitEnvironmentError("git is not on PATH", code="git_missing") from exc


def require_version(cwd: Path) -> None:
    found = version(cwd)
    if found < MIN_GIT:
        need = ".".join(map(str, MIN_GIT))
        have = ".".join(map(str, found))
        raise GitError(f"rk needs Git {need} or newer; found {have}")


def is_sha(text: str) -> bool:
    return _SHA.fullmatch(text) is not None


def resolve_release_sha(version: str, remote: str = REPO_KIT_REMOTE) -> str:
    """The commit `v<version>` points at on `remote`, from `git ls-remote`: no clone, no token.
    An annotated tag is followed to its commit. Raises RkError if the tag isn't there or the
    remote can't be reached."""
    tag = f"refs/tags/v{version}"
    try:
        proc = subprocess.run(
            ["git", "ls-remote", "--tags", remote, tag, f"{tag}^{{}}"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
            env={**os.environ, "GIT_TERMINAL_PROMPT": "0"},
        )
    except FileNotFoundError as exc:
        raise GitEnvironmentError("git is not on PATH", code="git_missing") from exc
    except subprocess.TimeoutExpired:
        raise GitEnvironmentError(
            f"`git ls-remote {remote}` timed out", code="remote_unreachable"
        ) from None
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout).strip()
        raise GitError(f"can't reach {remote} to resolve v{version}:\n{detail}")
    found: dict[str, str] = {}
    for line in proc.stdout.splitlines():
        sha, _tab, ref = line.partition("\t")
        found[ref.strip()] = sha.strip()
    sha = found.get(f"{tag}^{{}}") or found.get(tag) or ""  # the peeled line is the commit
    if not is_sha(sha):
        raise GitError(f"{remote} has no tag v{version}")
    return sha


# --- repository ----------------------------------------------------------------------------


def toplevel(cwd: Path) -> Path:
    return Path(out(["rev-parse", "--show-toplevel"], cwd))


def common_dir(cwd: Path) -> Path:
    """The shared `.git` directory, the same from the main checkout and every worktree."""
    return Path(out(["rev-parse", "--path-format=absolute", "--git-common-dir"], cwd))


def main_checkout(cwd: Path) -> Path:
    return common_dir(cwd).parent


def current_branch(cwd: Path) -> str | None:
    proc = run(["symbolic-ref", "--quiet", "--short", "HEAD"], cwd, check=False)
    return proc.stdout.strip() or None


def remote_url(cwd: Path, remote: str = "origin") -> str:
    return out(["remote", "get-url", remote], cwd)


_GITHUB_URL = re.compile(r"github\.com[:/]+(?P<owner>[^/]+)/(?P<repo>[^/]+?)(?:\.git)?/?$")


def is_github_url(url: str) -> bool:
    return _GITHUB_URL.search(url) is not None


def parse_owner_repo(url: str) -> tuple[str, str]:
    """`https://github.com/o/r.git` or `git@github.com:o/r.git` -> ("o", "r").

    Anything else (a local path, as in the scenario tests) is owner `local` and the last path
    component, without `.git`.
    """
    match = _GITHUB_URL.search(url)
    if match:
        return match["owner"], match["repo"]
    name = re.split(r"[\\/]", url.rstrip("/\\"))[-1]
    return "local", name.removesuffix(".git")


def fetch(cwd: Path, remote: str = "origin") -> None:
    try:
        run(["fetch", "--prune", remote], cwd)
    except GitEnvironmentError:
        raise
    except GitError as exc:
        raise GitEnvironmentError(str(exc), code="fetch_failed") from exc


def ref_exists(cwd: Path, ref: str) -> bool:
    proc = run(["rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}"], cwd, check=False)
    return proc.returncode == 0


def local_branch_exists(cwd: Path, branch: str) -> bool:
    return ref_exists(cwd, f"refs/heads/{branch}")


def remote_branch_exists(cwd: Path, branch: str, remote: str = "origin") -> bool:
    return ref_exists(cwd, f"refs/remotes/{remote}/{branch}")


def remote_has_branch(cwd: Path, branch: str, remote: str = "origin") -> bool | None:
    """Whether `remote` has `branch` right now, from `git ls-remote`. None when it can't be
    asked (offline, no access): the caller falls back to the last fetch."""
    proc = run(["ls-remote", "--exit-code", "--heads", remote, branch], cwd, check=False)
    if proc.returncode == 0:
        return True
    return False if proc.returncode == 2 else None


def create_remote_branch(cwd: Path, branch: str, start_ref: str, remote: str = "origin") -> None:
    """Create `branch` on the remote at `start_ref`. A plain push, so it never moves a branch
    that is already there."""
    if (
        run(["ls-remote", "--exit-code", "--heads", remote, branch], cwd, check=False).returncode
        == 0
    ):
        raise GitError(f"{remote} already has a `{branch}` branch")
    run(["push", remote, f"{start_ref}:refs/heads/{branch}"], cwd)


def config_get(cwd: Path, key: str) -> str | None:
    proc = run(["config", "--get", key], cwd, check=False)
    return proc.stdout.strip() or None


def config_set(cwd: Path, key: str, value: str) -> None:
    run(["config", key, value], cwd)


def is_ignored(cwd: Path, path: str) -> bool:
    return run(["check-ignore", "--quiet", "--no-index", path], cwd, check=False).returncode == 0


# --- worktrees -----------------------------------------------------------------------------


@dataclass(frozen=True)
class Worktree:
    path: Path
    branch: str | None  # None for a detached HEAD
    bare: bool = False


def worktree_list(cwd: Path) -> list[Worktree]:
    result: list[Worktree] = []
    path: Path | None = None
    branch: str | None = None
    bare = False
    for line in [*out(["worktree", "list", "--porcelain"], cwd).splitlines(), ""]:
        if line.startswith("worktree "):
            path = Path(line.removeprefix("worktree "))
        elif line.startswith("branch "):
            branch = line.removeprefix("branch ").removeprefix("refs/heads/")
        elif line == "bare":
            bare = True
        elif not line and path is not None:
            result.append(Worktree(path, branch, bare))
            path, branch, bare = None, None, False
    return result


def worktree_for_branch(cwd: Path, branch: str) -> Worktree | None:
    return next((wt for wt in worktree_list(cwd) if wt.branch == branch), None)


def worktree_add(cwd: Path, path: Path, branch: str, start_point: str) -> None:
    # --no-track: the new branch must not track its base, or a plain `git push` would push to it.
    run(["worktree", "add", "--no-track", "-b", branch, str(path), start_point], cwd)


def worktree_remove(cwd: Path, path: Path, force: bool = False) -> None:
    run(["worktree", "remove", *(["--force"] if force else []), str(path)], cwd)


def worktree_prune(cwd: Path) -> None:
    run(["worktree", "prune"], cwd)


def branch_delete(cwd: Path, branch: str, force: bool = False) -> None:
    run(["branch", "-D" if force else "-d", branch], cwd)


# --- working tree state --------------------------------------------------------------------


def status_porcelain(cwd: Path, exclude: tuple[str, ...] = ()) -> list[str]:
    """Uncommitted and untracked changes, one line each. Ignored files and the `exclude` paths
    (such as `[worktree].env_dirs`) don't count."""
    pathspecs = ["--", ".", *(f":(exclude){path}" for path in exclude)] if exclude else []
    proc = run(["status", "--porcelain", *pathspecs], cwd)
    return [line for line in proc.stdout.splitlines() if line]


def tracked_files(cwd: Path, path: str) -> list[str]:
    """Files Git tracks under `path` (a literal path, not a pattern)."""
    proc = run(["ls-files", "-z", "--", f":(literal){path}"], cwd)
    return [name for name in proc.stdout.split("\0") if name]


def ignored_paths(cwd: Path) -> list[str]:
    """Ignored files and folders (a whole ignored folder is one `dir/`), relative to `cwd`."""
    proc = run(["status", "--porcelain", "--ignored", "-z"], cwd)
    return [e[3:] for e in proc.stdout.split("\0") if e.startswith("!! ")]


def staged_paths(cwd: Path) -> list[str]:
    """Paths the next commit changes (added, modified, deleted or renamed), relative to the top."""
    proc = run(["diff", "--cached", "--name-only", "-z", "--no-renames"], cwd)
    return [name for name in proc.stdout.split("\0") if name]


def index_text(cwd: Path, path: str) -> str | None:
    """The staged content of `path` (relative to the top), or None if it isn't in the index."""
    proc = run(["show", f":{path}"], cwd, check=False)
    return proc.stdout if proc.returncode == 0 else None


def merge_in_progress(cwd: Path) -> bool:
    return ref_exists(cwd, "MERGE_HEAD")


def log_subjects(cwd: Path, revisions: str) -> list[tuple[str, str]]:
    """(short sha, first line) of each non-merge commit in `revisions`, newest first."""
    proc = run(["log", "--no-merges", "--format=%h%x00%s", revisions, "--"], cwd)
    return [
        (sha, subject)
        for sha, _, subject in (line.partition("\x00") for line in proc.stdout.splitlines() if line)
    ]


def git_path(cwd: Path, name: str) -> Path:
    """Where Git keeps `name` (such as `hooks/commit-msg`), honouring `core.hooksPath`."""
    path = Path(out(["rev-parse", "--git-path", name], cwd))
    return path if path.is_absolute() else cwd / path


def unpushed_commits(cwd: Path, branch: str, also_not: Sequence[str] = ()) -> list[str]:
    """Commits on `branch` that no remote-tracking ref contains, as `<sha> <subject>`. Commits
    reachable from any of `also_not` (full ref names) don't count either."""
    # refs/heads/ and `--`: a branch named like a path or a tag can't be read as either.
    proc = run(
        ["log", "--format=%h %s", f"refs/heads/{branch}", "--not", "--remotes", *also_not, "--"],
        cwd,
    )
    return [line for line in proc.stdout.splitlines() if line]


@dataclass(frozen=True)
class MergeResult:
    merged: bool
    conflicts: tuple[str, ...] = ()
    up_to_date: bool = False


def merge(cwd: Path, ref: str) -> MergeResult:
    """Merge `ref` into the current branch with a merge commit. On a conflict the merge is left in
    progress, for the person (or Claude) to resolve."""
    before = out(["rev-parse", "HEAD"], cwd)
    proc = run(["merge", "--no-edit", ref], cwd, check=False)
    if proc.returncode == 0:
        return MergeResult(merged=True, up_to_date=out(["rev-parse", "HEAD"], cwd) == before)
    conflicts = tuple(
        line for line in out(["diff", "--name-only", "--diff-filter=U"], cwd).splitlines() if line
    )
    if not conflicts:
        detail = (proc.stderr or proc.stdout).strip()
        raise GitError(f"`git merge {ref}` failed in {cwd}:\n{detail}")
    return MergeResult(merged=False, conflicts=conflicts)


@dataclass(frozen=True)
class PushResult:
    ok: bool
    detail: str = ""


def local_branches(cwd: Path) -> list[str]:
    return out(["for-each-ref", "--format=%(refname:short)", "refs/heads"], cwd).splitlines()


def remote_branches(cwd: Path, remote: str = "origin") -> list[str]:
    """The remote's branches as of the last fetch, without the `<remote>/` prefix or `HEAD`."""
    refs = out(["for-each-ref", "--format=%(refname)", f"refs/remotes/{remote}"], cwd)
    prefix = f"refs/remotes/{remote}/"
    return [r.removeprefix(prefix) for r in refs.splitlines() if r != f"{prefix}HEAD"]


def is_ancestor(cwd: Path, ancestor: str, descendant: str) -> bool:
    """Whether `ancestor` is in `descendant`'s history. A commit that isn't here counts as no."""
    proc = run(["merge-base", "--is-ancestor", ancestor, descendant], cwd, check=False)
    return proc.returncode == 0


def delete_remote_branch(cwd: Path, branch: str, remote: str = "origin") -> PushResult:
    """Delete `branch` on the remote: a plain push, never forced. A refusal is a result."""
    proc = run(["push", remote, "--delete", branch], cwd, check=False)
    return PushResult(proc.returncode == 0, (proc.stderr or proc.stdout).strip())


def push(cwd: Path, branch: str, remote: str = "origin") -> PushResult:
    """Push without force. A rejection (the remote moved) is a result, not an error."""
    proc = run(["push", "-u", remote, f"{branch}:{branch}"], cwd, check=False)
    return PushResult(proc.returncode == 0, (proc.stderr or proc.stdout).strip())


# --- reading commits for `wt publish` ------------------------------------------------------

_NULL_SHA = "0" * 40


def blob_bytes(cwd: Path, sha: str) -> bytes:
    """A blob's exact bytes (`run` decodes text, which would change them)."""
    proc = subprocess.run(["git", "cat-file", "blob", sha], cwd=cwd, capture_output=True)
    if proc.returncode != 0:
        detail = proc.stderr.decode("utf-8", "replace").strip()
        raise GitError(f"`git cat-file blob {sha}` failed in {cwd}:\n{detail}")
    return proc.stdout


def commits_to_publish(cwd: Path, head: str, remote: str = "origin") -> list[str]:
    """Commits in `head` that no `remote` branch has, oldest first (parents before children)."""
    args = ["rev-list", "--reverse", "--topo-order", head, "--not", f"--remotes={remote}"]
    return out(args, cwd).split()


def commit_parents(cwd: Path, sha: str) -> list[str]:
    return out(["rev-list", "--parents", "-n", "1", sha], cwd).split()[1:]


def commit_message(cwd: Path, sha: str) -> str:
    """The full message, as written."""
    return run(["log", "-1", "--format=%B", sha], cwd).stdout.rstrip("\n") + "\n"


def commit_author(cwd: Path, sha: str) -> tuple[str, str]:
    """(name, email) of the commit's author."""
    name, _, email = out(["log", "-1", "--format=%an%x00%ae", sha], cwd).partition("\x00")
    return name, email


def tree_sha(cwd: Path, commit: str) -> str:
    return out(["rev-parse", f"{commit}^{{tree}}"], cwd)


@dataclass(frozen=True)
class TreeChange:
    """A path a commit sets (`sha` given) or deletes (`sha` None), with its mode. A deletion keeps
    the mode the file had: the Git Data API refuses a tree entry without a real one."""

    path: str
    mode: str
    sha: str | None


def tree_changes(cwd: Path, parent: str | None, commit: str) -> list[TreeChange]:
    """What `commit` changes against `parent`, file by file; every file when `parent` is None."""
    changes = []
    if parent is None:
        listing = run(["ls-tree", "-r", "-z", "--full-tree", commit], cwd).stdout
        for item in filter(None, listing.split("\0")):
            meta, _, path = item.partition("\t")
            mode, _type, sha = meta.split()
            changes.append(TreeChange(path, mode, sha))
        return changes
    args = ["diff-tree", "-r", "-z", "--no-renames", "--no-commit-id", parent, commit]
    fields = run(args, cwd).stdout.split("\0")
    # -z: ":<old mode> <new mode> <old sha> <new sha> <status>" NUL "<path>" NUL, repeated.
    for meta, path in zip(fields[0::2], fields[1::2], strict=False):
        if not meta.startswith(":"):
            continue
        old_mode, new_mode, _old_sha, new_sha, _status = meta[1:].split()
        deleted = new_sha == _NULL_SHA
        changes.append(
            TreeChange(path, old_mode if deleted else new_mode, None if deleted else new_sha)
        )
    return changes


@dataclass(frozen=True)
class NewBlob:
    sha: str
    size: int
    path: str


def new_blobs(cwd: Path, head: str, remote: str = "origin") -> list[NewBlob]:
    """Blobs in `head`'s history that no `remote` branch has: what GitHub doesn't hold yet."""
    listing = out(["rev-list", "--objects", head, "--not", f"--remotes={remote}"], cwd)
    paths: dict[str, str] = {}
    for line in listing.splitlines():
        sha, _, path = line.partition(" ")
        paths.setdefault(sha, path)
    if not paths:
        return []
    fmt = "--batch-check=%(objectname) %(objecttype) %(objectsize)"
    checked = run(["cat-file", fmt], cwd, input="\n".join(paths) + "\n").stdout
    blobs = []
    for line in checked.splitlines():
        sha, kind, size = line.split()
        if kind == "blob":
            blobs.append(NewBlob(sha, int(size), paths[sha]))
    return blobs
