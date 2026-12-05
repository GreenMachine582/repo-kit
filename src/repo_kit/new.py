"""`rk new`: a new GitHub repo from a starter, bootstrapped. See docs/starters.md.

The steps, each safe to run again because each looks at what is already there:

1. render the starter into a local folder and `git init -b main`;
2. create the GitHub repo (empty) and point `origin` at it;
3. `uv lock`, and the first commit on `main`, pushed;
4. on `chore/adopt-repo-kit`: install (or bootstrap), which creates `dev` from `main`, commit what
   it wrote, push, and open the first PR into `dev`.

`rk github apply` is never run here: it is a person's step, and the last line says so.
"""

from __future__ import annotations

import subprocess
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from repo_kit import git, starters
from repo_kit.errors import EnvironmentProblem, RkError
from repo_kit.github import GhCliRepoCreator, GitHub, RepoCreator

FIRST_BRANCH = "main"
ADOPT_BRANCH = "chore/adopt-repo-kit"
FIRST_COMMIT = "chore: initial commit from the starter"
ADOPT_COMMIT = "chore: adopt repo-kit"
ADOPT_TITLE = "Adopt repo-kit"

LockDeps = Callable[[Path], None]


class UvMissing(EnvironmentProblem):
    """`uv` isn't installed, so the starter's lock file can't be made."""


def run_uv_lock(dest: Path) -> None:
    """`uv lock` in `dest`, so the first commit carries a lock file."""
    try:
        proc = subprocess.run(
            ["uv", "lock"], cwd=dest, capture_output=True, text=True, encoding="utf-8"
        )
    except FileNotFoundError as exc:
        raise UvMissing(
            "uv is not on PATH: install uv to lock the starter", code="uv_missing"
        ) from exc
    if proc.returncode != 0:
        raise RkError(f"`uv lock` failed in {dest}:\n{(proc.stderr or proc.stdout).strip()}")


@dataclass
class NewResult:
    owner: str
    name: str
    starter: str
    path: Path
    url: str
    pr: int | None = None
    configured: bool = False
    next_steps: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, object]:
        return {
            "owner": self.owner,
            "name": self.name,
            "starter": self.starter,
            "path": str(self.path),
            "url": self.url,
            "pr": self.pr,
            "configured": self.configured,
            "next_steps": list(self.next_steps),
        }


def _is_empty(path: Path) -> bool:
    return not path.exists() or (path.is_dir() and not any(path.iterdir()))


def _has_commit(dest: Path) -> bool:
    return git.ref_exists(dest, "HEAD")


def _remote_has(dest: Path, branch: str, url: str) -> bool:
    proc = git.run(["ls-remote", "--exit-code", "--heads", url, branch], dest, check=False)
    return proc.returncode == 0


def _commit_all(dest: Path, message: str) -> bool:
    """Commit every change in `dest`; False when there was nothing to commit."""
    git.run(["add", "-A"], dest)
    if not git.status_porcelain(dest):
        return False
    git.run(["commit", "-q", "-m", message], dest)
    return True


def _push(dest: Path, branch: str) -> None:
    result = git.push(dest, branch)
    if not result.ok:
        raise RkError(f"pushing `{branch}` was refused (rk never forces):\n{result.detail}")


def new_repo(
    parent: Path,
    name: str,
    starter: str,
    *,
    owner: str | None,
    private: bool,
    creator: RepoCreator,
    github_for: Callable[[str, str], GitHub],
    adopt: Callable[[Path, str, str, GitHub], bool],
    changed: list[str],
    say: Callable[[str], None] = print,
    lock_deps: LockDeps | None = None,
) -> NewResult:
    """Create `parent/name` and its GitHub repo. Safe to re-run: only what is missing is done.

    `adopt` runs install or bootstrap in the new checkout and says whether the repo was also
    configured (the Apps enrolled). `github_for` gives the PR client for the new repo.
    """
    if not starters.NAME_RE.fullmatch(name):
        raise RkError(f"invalid name {name!r}: use lowercase letters, digits and hyphens")
    if starter not in starters.kinds():
        raise RkError(f"unknown starter {starter!r}; available: {', '.join(starters.kinds())}")
    git.require_version(parent if parent.is_dir() else parent.parent)
    owner = owner or creator.default_owner()
    url = creator.clone_url(owner, name)
    dest = parent / name
    result = NewResult(owner, name, starter, dest, url)

    # 1. The local folder.
    if _is_empty(dest):
        if creator.repo_exists(owner, name):
            raise RkError(
                f"{owner}/{name} already exists on GitHub and {dest} has no checkout of it: "
                "pick another name, or clone it and use `rk install`",
                code="repo_exists",
            )
        starters.render_starter(starter, dest, name=name)
        git.run(["init", "-q", "-b", FIRST_BRANCH], dest)
        changed.append(f"rendered the {starter} starter into {dest}")
    elif (dest / ".git").exists() and git.run(
        ["remote", "get-url", "origin"], dest, check=False
    ).stdout.strip() in ("", url):
        say(f"{dest} is already a checkout of {owner}/{name}: carrying on")
    else:
        raise RkError(f"{dest} is not empty and is not a checkout of {url}", code="dest_not_empty")

    # 2. The GitHub repo.
    if not creator.repo_exists(owner, name):
        creator.create_repo(owner, name, private=private)
        changed.append(f"created {'private' if private else 'public'} repo {owner}/{name}")
    if git.run(["remote", "get-url", "origin"], dest, check=False).returncode != 0:
        git.run(["remote", "add", "origin", url], dest)
        changed.append(f"set origin to {url}")

    # 3. The lock file and the first commit.
    if not (dest / "uv.lock").is_file():
        (lock_deps or run_uv_lock)(dest)
        changed.append("locked the dependencies (uv.lock)")
    if not _has_commit(dest):
        _commit_all(dest, FIRST_COMMIT)
        changed.append(f"made the first commit on `{FIRST_BRANCH}`")
    if not _remote_has(dest, FIRST_BRANCH, url):
        _push(dest, FIRST_BRANCH)
        changed.append(f"pushed `{FIRST_BRANCH}`")

    # 4. repo-kit's files, on their own branch, and the first PR.
    if git.local_branch_exists(dest, ADOPT_BRANCH):
        git.run(["switch", "-q", ADOPT_BRANCH], dest)
    else:
        git.run(["switch", "-q", "-c", ADOPT_BRANCH, FIRST_BRANCH], dest)
    github = github_for(owner, name)
    result.configured = adopt(dest, owner, name, github)
    if _commit_all(dest, ADOPT_COMMIT):
        changed.append(f"committed repo-kit's files on `{ADOPT_BRANCH}`")
    if not _remote_has(dest, ADOPT_BRANCH, url):
        _push(dest, ADOPT_BRANCH)
        changed.append(f"pushed `{ADOPT_BRANCH}`")
    pr = github.pr_for_branch(ADOPT_BRANCH)
    if pr is None:
        body = (
            "repo-kit's shared files, from `rk new`. CI runs on this PR; merge it when it is green."
        )
        pr = github.create_pr(ADOPT_BRANCH, "dev", ADOPT_TITLE, body)
        changed.append(f"opened PR #{pr.number} into `dev`")
    result.pr = pr.number

    result.next_steps = [
        f"merge PR #{pr.number} once CI is green",
        *([] if result.configured else ["rk configure   # enrol the repo for the Apps"]),
        "rk github diff   # then rk github apply: rulesets and repo settings, always yours to run",
    ]
    return result


def run_new(
    parent: Path,
    name: str,
    starter: str,
    *,
    owner: str | None,
    private: bool,
    changed: list[str],
    say: Callable[[str], None] = print,
) -> NewResult:
    """The command. With a person at the keyboard the new repo is bootstrapped (the Apps are
    enrolled too); unattended, only installed, since `configure` handles credentials."""
    from repo_kit import bootstrap, unattended
    from repo_kit.config import load_user_config, user_config_path
    from repo_kit.credentials import SopsCli
    from repo_kit.github import GhCliGitHub

    attended = not unattended.enabled()

    def adopt(dest: Path, repo_owner: str, repo: str, github: GitHub) -> bool:
        if attended:
            client = GhCliGitHub(repo_owner, repo)
            bootstrap.bootstrap(
                dest, repo_owner, repo, client, client, load_user_config(), SopsCli(),
                source=user_config_path(), profile="dev-main", changed=changed, say=say,
                resolve_sha=git.resolve_release_sha,
            )  # fmt: skip
        else:
            bootstrap.install(
                dest, repo_owner, repo, github, profile="dev-main", changed=changed, say=say,
                resolve_sha=git.resolve_release_sha,
            )  # fmt: skip
        return attended

    return new_repo(
        parent, name, starter, owner=owner, private=private, creator=GhCliRepoCreator(),
        github_for=GhCliGitHub, adopt=adopt, changed=changed, say=say,
    )  # fmt: skip
