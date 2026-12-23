"""`rk wt start / sync / done / list`: one branch = one worktree = one Claude session.

See docs/worktrees.md. Merge only: nothing here rebases or force-pushes.

Every command takes a `Context`, built once from the current directory. The CLI builds one that
talks to GitHub through `gh`; scenario tests build one around a fake PR store. Each command
records what it changed in `ctx.changed`, which the CLI prints at the end, success or not.
"""

from __future__ import annotations

import hashlib
import os
import re
import shlex
import shutil
import stat
import subprocess
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

from repo_kit import git, lock, unattended
from repo_kit import publish as publish_mod
from repo_kit.checks import TYPES
from repo_kit.config import (
    RepoConfig,
    UserConfig,
    load_repo_config,
    load_user_config,
)
from repo_kit.errors import EnvironmentProblem, Problem, RkError
from repo_kit.github import GhCliGitHub, GitHub, NoGitHub, PullRequest

if TYPE_CHECKING:
    from repo_kit import tasks  # imported inside the functions that use it: tasks imports this

BRANCH_TYPES = TYPES  # a branch is named for the kind of commit it holds
SLUG_MAX = 40
LOCAL_CONFIG_NAME = ".repo-kit.local.toml"
BASE_CONFIG_KEY = "rkBase"  # git config branch.<name>.rkBase: the base `wt start` used

_SEGMENT = r"[A-Za-z0-9][A-Za-z0-9._-]*"
_BRANCH = re.compile(rf"^(?P<type>[a-z]+)/{_SEGMENT}(?:/{_SEGMENT})*$")


# --- pure helpers --------------------------------------------------------------------------


def validate_branch(name: str) -> None:
    """Refuse anything that isn't `<type>/<description>` with a Conventional Commits type."""
    match = _BRANCH.match(name)
    types = ", ".join(BRANCH_TYPES)
    if not match:
        raise RkError(
            f"invalid branch name {name!r}: use <type>/<description>, such as feat/api-v2 "
            f"(letters, digits, '.', '_', '-', and '/' between parts)",
            code="invalid_branch",
        )
    if match["type"] not in BRANCH_TYPES:
        raise RkError(
            f"invalid branch type {match['type']!r} in {name!r}: use one of {types}",
            code="invalid_branch",
        )
    if ".." in name or name.endswith((".", ".lock")) or "/." in name or ".lock/" in name:
        raise RkError(f"invalid branch name {name!r}: Git doesn't allow it", code="invalid_branch")


def slug(branch: str) -> str:
    """The branch name with unsafe characters replaced by `-`, cut to 40 characters."""
    text = re.sub(r"[^A-Za-z0-9._-]+", "-", branch)
    text = re.sub(r"-{2,}", "-", text).strip("-.")
    return text[:SLUG_MAX].rstrip("-.")


def hash6(branch: str) -> str:
    """First 6 hex characters of SHA-1 of the full branch name: keeps equal slugs apart."""
    return hashlib.sha1(branch.encode("utf-8"), usedforsecurity=False).hexdigest()[:6]


def repo_dir(root: Path, owner: str, repo: str) -> Path:
    return root / f"{owner}-{repo}"


def worktree_path(root: Path, owner: str, repo: str, branch: str) -> Path:
    return repo_dir(root, owner, repo) / f"{slug(branch)}-{hash6(branch)}"


def parse_links(links: Sequence[str]) -> dict[str, str]:
    """`["pkg=feat/x", ...]` -> {"pkg": "feat/x"}."""
    result: dict[str, str] = {}
    for link in links:
        pkg, sep, branch = link.partition("=")
        if not sep or not pkg or not branch:
            raise RkError(f"invalid --link {link!r}: use <pkg>=<branch>", code="invalid_link")
        if pkg in result:
            raise RkError(f"--link {pkg} given twice", code="invalid_link")
        result[pkg] = branch
    return result


def bash() -> str:
    """The bash to run `.sh` scripts with. On Windows that's Git Bash: a bare `bash` would reach
    `System32\\bash.exe` (WSL) first, because Windows searches System32 before PATH."""
    if os.name != "nt":
        return "bash"
    git_exe = shutil.which("git")
    if git_exe:
        # <Git>/cmd/git.exe or <Git>/mingw64/bin/git.exe -> <Git>/bin/bash.exe
        for parent in Path(git_exe).resolve().parents:
            candidate = parent / "bin" / "bash.exe"
            if candidate.is_file():
                return str(candidate)
    found = shutil.which("bash")
    windir = Path(os.environ.get("SYSTEMROOT", r"C:\Windows")).resolve()
    if found and not Path(found).resolve().is_relative_to(windir):
        return found
    raise EnvironmentProblem(
        "Git Bash not found: install Git for Windows to run .sh scripts", code="bash_missing"
    )


def command_args(command: str) -> list[str]:
    """A `[worktree]` setup/check string as an argument list. A `.sh` script runs through `bash`
    (Git Bash on Windows); on Windows other programs are resolved on PATH so `.exe`/`.cmd` work."""
    args = shlex.split(command)
    if not args:
        raise RkError(f"empty command in [worktree]: {command!r}")
    if args[0].endswith(".sh"):
        return [bash(), *args]
    if os.name == "nt":
        found = shutil.which(args[0])
        if found:
            args[0] = found
    return args


# --- context -------------------------------------------------------------------------------


@dataclass
class Context:
    cwd: Path
    main: Path  # the main checkout
    owner: str
    repo: str
    repo_config: RepoConfig
    user_config: UserConfig
    github: GitHub
    changed: list[str] = field(default_factory=list)
    say: Callable[[str], None] = field(default=lambda msg: print(msg, flush=True))
    child_to_stderr: bool = False  # `--json`: setup/check output must not reach stdout

    @classmethod
    def load(
        cls,
        cwd: Path,
        github: GitHub | None = None,
        user_config: UserConfig | None = None,
    ) -> Context:
        git.require_version(cwd)
        main = git.main_checkout(cwd)
        url = git.remote_url(main)
        owner, repo = git.parse_owner_repo(url)
        if github is None:
            github = GhCliGitHub(owner, repo) if git.is_github_url(url) else NoGitHub()
        return cls(
            cwd=cwd,
            main=main,
            owner=owner,
            repo=repo,
            repo_config=load_repo_config(main),
            user_config=user_config or load_user_config(),
            github=github,
        )

    @property
    def repo_root_dir(self) -> Path:
        return repo_dir(self.user_config.worktree_root, self.owner, self.repo)

    def path_for(self, branch: str) -> Path:
        return worktree_path(self.user_config.worktree_root, self.owner, self.repo, branch)


def _run_configured(command: str, cwd: Path, what: str, to_stderr: bool = False) -> None:
    args = command_args(command)
    name = f"{what}_failed"
    stdin = subprocess.DEVNULL if unattended.enabled() else None
    try:
        if to_stderr:
            piped = subprocess.run(
                args, cwd=cwd, stdin=stdin, stdout=subprocess.PIPE, text=True, errors="replace"
            )
            sys.stderr.write(piped.stdout)
            sys.stderr.flush()
            code = piped.returncode
        else:
            code = subprocess.run(args, cwd=cwd, stdin=stdin).returncode
    except FileNotFoundError:
        raise RkError(f"{what} `{command}`: {args[0]} not found on PATH", code=name) from None
    if code != 0:
        raise RkError(f"{what} `{command}` failed (exit {code}) in {cwd}", code=name)


def _resolve_branch(ctx: Context, branch: str | None) -> str:
    if branch:
        return branch
    current = git.current_branch(ctx.cwd)
    if not current:
        raise RkError(
            "not on a branch: name the branch, or run this inside its worktree",
            code="not_on_branch",
        )
    return current


def _inside(path: Path, parent: Path) -> bool:
    return path.resolve().is_relative_to(parent.resolve())


# --- wt start ------------------------------------------------------------------------------


@dataclass(frozen=True)
class StartResult:
    branch: str
    path: Path
    base: str
    start_point: str
    existed: bool = False
    setup: str = "skipped"  # "ran", "skipped" (--no-setup) or "already_done"
    setup_changed: tuple[str, ...] = ()  # untracked or modified files setup left behind
    setup_ignored: tuple[str, ...] = ()  # ignored files outside the env dirs that block `wt done`
    task: str | None = None  # the task id, when started with `--task`


_SETUP_MARKER = "rk-setup-done"


def _resolve_links(ctx: Context, wanted_links: dict[str, str]) -> dict[str, Path]:
    link_paths: dict[str, Path] = {}
    for pkg, pkg_branch in wanted_links.items():
        target = worktree_path(ctx.user_config.worktree_root, ctx.owner, pkg, pkg_branch)
        if not target.is_dir():
            raise RkError(
                f"--link {pkg}={pkg_branch}: no worktree at {target}. "
                f"Run `rk wt start {pkg_branch}` in {pkg} first.",
                code="link_missing",
            )
        link_paths[pkg] = target
    return link_paths


def _reuse_worktree(
    ctx: Context, branch: str, path: Path, from_branch: str | None, wanted_links: dict[str, str]
) -> tuple[str, str]:
    """`wt start --if-missing` on a branch whose worktree already exists: repair, don't replay.
    Returns the base and start point."""
    key = f"branch.{branch}.{BASE_CONFIG_KEY}"
    recorded = git.config_get(ctx.main, key)
    if recorded and from_branch and from_branch != recorded:
        raise RkError(
            f"{branch} was started from {recorded}, not {from_branch}: drop --from, or pick "
            f"another branch name",
            code="base_mismatch",
        )
    base = recorded or from_branch or ctx.repo_config.default_base
    if not recorded:
        git.config_set(ctx.main, key, base)
        ctx.changed.append(f"repaired {key} = {base}")
    if wanted_links:
        _write_links(ctx, path, _resolve_links(ctx, wanted_links))
    start_point = f"origin/{base}" if git.remote_branch_exists(ctx.main, base) else base
    return base, start_point


def _read_task(
    ctx: Context, task_id: str, from_branch: str | None
) -> tuple[tasks.Task, tasks.TaskFile]:
    """The task `task_id` as the task file is on `origin/<base>`, read with `git show`: a stale
    main checkout can't decide. Needs the fetch to have run."""
    from repo_kit import tasks

    base = from_branch or ctx.repo_config.default_base
    if not git.remote_branch_exists(ctx.main, base):
        raise RkError(f"base branch {base} not found on origin", code="base_missing")
    rel = ctx.repo_config.tasks.file.replace("\\", "/")
    shown = git.run(["show", f"origin/{base}:{rel}"], ctx.main, check=False)
    if shown.returncode != 0:
        raise RkError(
            f"{rel} isn't on origin/{base}: merge the task file there first",
            code="task_file_missing",
        )
    result = tasks.parse_text(shown.stdout, rel)
    if result.file is None:
        raise RkError(
            f"{rel} on origin/{base} isn't valid: run `rk tasks check`",
            problems=list(result.errors),
        )
    task = result.file.by_id().get(task_id)
    if task is None:
        raise RkError(
            f"no task has the id {task_id!r} in {rel} on origin/{base}", code="unknown_task"
        )
    return task, result.file


def _waiting_why(ctx: Context, task: tasks.Task, file: tasks.TaskFile) -> str:
    """What a waiting task waits on, naming a dependency whose PR already merged: it's only the
    task file that lags, and the lead marks it done."""
    from repo_kit import tasks

    shipped = tasks.shipped_dependencies(ctx.main, file, task, ctx.github)
    parts = [
        f"{d} (PR #{shipped[d]} is merged but the task is not marked done)" if d in shipped else d
        for d in tasks.waiting_on(task, file)
    ]
    text = "it waits on " + ", ".join(parts)
    if shipped:
        text += ". Check with `rk tasks check --merged`; the lead marks them done"
    return text


def _require_ready(ctx: Context, task: tasks.Task, file: tasks.TaskFile) -> None:
    """Refuse with `task_not_ready` unless the task's derived state is `ready`."""
    from repo_kit import tasks

    state = tasks.snapshot(ctx.main, file, ctx.github, only={task.id}).states[task.id]
    if state == "ready":
        return
    why = {
        "in_progress": f"someone already has it: a branch or PR for {task.branch} exists",
        "shipped": "its PR is merged: the lead marks it done in the task file",
        "waiting": _waiting_why(ctx, task, file),
        "done": "it is done",
        "parked": "its phase is parked",
        "blocked": "it is blocked" + (f": {task.blocked_reason}" if task.blocked_reason else ""),
    }.get(state, f"its status is {state}")
    raise RkError(f"task {task.id} is {state}, not ready: {why}", code="task_not_ready")


def _record_task(ctx: Context, branch: str, task_id: str, reused: bool) -> None:
    from repo_kit import tasks

    key = f"branch.{branch}.{tasks.RK_TASK_KEY}"
    if git.config_get(ctx.main, key) != task_id:
        git.config_set(ctx.main, key, task_id)
        ctx.changed.append(f"{'repaired' if reused else 'recorded'} {key} = {task_id}")


def start_worktree(
    ctx: Context,
    branch: str | None,
    from_branch: str | None = None,
    links: Sequence[str] = (),
    no_setup: bool = False,
    if_missing: bool = False,
    task: str | None = None,
) -> StartResult:
    """Start `branch`, or the branch of task `task` (`<type>/<id>`): exactly one of the two."""
    if (branch is None) == (task is None):
        raise RkError("give either a branch or a task, not both", code="usage")
    wanted_links = parse_links(links)
    if branch is not None:
        validate_branch(branch)
    existed = False

    with lock.repo_lock(ctx.main, command="wt start", say=ctx.say):
        claimed: tasks.Task | None = None
        file: tasks.TaskFile | None = None
        if task is not None:
            git.fetch(ctx.main)
            claimed, file = _read_task(ctx, task, from_branch)
            branch = claimed.branch
        if branch is None:  # unreachable: the guard above needs a branch or a task
            raise RkError("no branch to start", code="usage")
        path = ctx.path_for(branch)
        existing = git.worktree_for_branch(ctx.main, branch) if if_missing else None
        if existing is not None and existing.path.resolve() == path.resolve():
            # A retry after a crash finds the task `in_progress`, because the claim is its own
            # branch: rk's own worktree for it is reused before the task's state counts.
            existed = True
            base, start_point = _reuse_worktree(ctx, branch, path, from_branch, wanted_links)
        else:
            if claimed is not None and file is not None:
                _require_ready(ctx, claimed, file)
            base, start_point = _create_worktree(
                ctx, branch, path, from_branch, wanted_links, fetch=task is None
            )
        if task is not None:
            _record_task(ctx, branch, task, existed)

    setup = "skipped"
    left_changed: list[str] = []
    left_ignored: list[str] = []
    if not no_setup:
        marker = git.git_path(path, _SETUP_MARKER)
        if existed and marker.exists():
            setup = "already_done"
        else:
            setup = "ran"
            config = load_repo_config(path)
            for command in config.worktree.setup:
                _run_configured(command, path, "setup", ctx.child_to_stderr)
                ctx.changed.append(f"ran setup `{command}`")
            marker.parent.mkdir(parents=True, exist_ok=True)
            marker.write_text("done\n", encoding="utf-8")
            env_dirs = config.worktree.env_dirs
            left_changed = git.status_porcelain(path, exclude=env_dirs)
            left_ignored = _ignored_outside(git.ignored_paths(path), env_dirs)
            if left_changed or left_ignored:
                ctx.say("Warning: setup left files that look like your own work:")
                for line in left_changed:
                    ctx.say(f"  {line}")
                for name in left_ignored:
                    ctx.say(f"  {name} (ignored)")
                ctx.say(
                    "  They make `wt sync` and `wt done` refuse. Commit or gitignore them, or add "
                    "the folder to [worktree].env_dirs."
                )

    if existed:
        ctx.say(f"Worktree already exists: {path}")
    else:
        ctx.say(f"Worktree ready: {path}")
    ctx.say("Start Claude in it:")
    ctx.say(f'  cd "{path}"')
    ctx.say("  claude")
    return StartResult(
        branch,
        path,
        base,
        start_point,
        existed,
        setup,
        tuple(left_changed),
        tuple(left_ignored),
        task,
    )


def _create_worktree(
    ctx: Context,
    branch: str,
    path: Path,
    from_branch: str | None,
    wanted_links: dict[str, str],
    fetch: bool = True,
) -> tuple[str, str]:
    """The first run of `wt start`, under the repo lock. Returns the base and start point."""
    if fetch:
        git.fetch(ctx.main)
    if git.local_branch_exists(ctx.main, branch) or git.remote_branch_exists(ctx.main, branch):
        raise RkError(
            f"branch {branch} already exists: use its worktree, or pick another name",
            code="branch_exists",
        )
    if path.exists():
        raise RkError(
            f"{path} already exists: remove it or pick another branch name", code="path_exists"
        )

    base = from_branch or ctx.repo_config.default_base
    if git.remote_branch_exists(ctx.main, base):
        start_point = f"origin/{base}"
    elif from_branch and git.local_branch_exists(ctx.main, base):
        start_point = base  # chaining on a branch that isn't pushed yet
    else:
        raise RkError(f"base branch {base} not found on origin", code="base_missing")

    # Resolve every link before creating anything, so a bad link leaves nothing behind.
    link_paths = _resolve_links(ctx, wanted_links)

    path.parent.mkdir(parents=True, exist_ok=True)
    git.worktree_add(ctx.main, path, branch, start_point)
    ctx.changed.append(f"created branch {branch} from {start_point}")
    ctx.changed.append(f"added worktree {path}")
    git.config_set(ctx.main, f"branch.{branch}.{BASE_CONFIG_KEY}", base)

    if link_paths:
        _write_links(ctx, path, link_paths)
    return base, start_point


def start(
    ctx: Context,
    branch: str,
    from_branch: str | None = None,
    links: Sequence[str] = (),
    no_setup: bool = False,
) -> Path:
    """`start_worktree`, returning only the new worktree's path."""
    return start_worktree(ctx, branch, from_branch, links, no_setup).path


def _write_links(ctx: Context, path: Path, link_paths: dict[str, Path]) -> None:
    lines = [
        "# Written by `rk wt start --link`. Local to this worktree; `rk wt done` removes it.",
        "[links]",
        *(f'"{pkg}" = "{target.as_posix()}"' for pkg, target in link_paths.items()),
    ]
    (path / LOCAL_CONFIG_NAME).write_text("\n".join(lines) + "\n", encoding="utf-8")
    ctx.changed.append(f"wrote {LOCAL_CONFIG_NAME} linking {', '.join(link_paths)}")
    if not git.is_ignored(path, LOCAL_CONFIG_NAME):
        exclude = git.common_dir(path) / "info" / "exclude"
        exclude.parent.mkdir(parents=True, exist_ok=True)
        existing = exclude.read_text(encoding="utf-8") if exclude.exists() else ""
        prefix = "" if not existing or existing.endswith("\n") else "\n"
        with exclude.open("a", encoding="utf-8") as f:
            f.write(f"{prefix}{LOCAL_CONFIG_NAME}\n")
        ctx.changed.append(f"added {LOCAL_CONFIG_NAME} to {exclude}")


# --- wt sync -------------------------------------------------------------------------------


def _worktree_of(ctx: Context, branch: str) -> git.Worktree:
    wt = git.worktree_for_branch(ctx.main, branch)
    if wt is None:
        raise RkError(
            f"{branch} isn't checked out in any worktree of {ctx.owner}/{ctx.repo}",
            code="no_worktree",
        )
    return wt


def _merge(ctx: Context, cwd: Path, branch: str, ref: str, command: str = "wt sync") -> None:
    result = git.merge(cwd, ref)
    if result.conflicts:
        files = "\n".join(f"  {name}" for name in result.conflicts)
        raise RkError(
            f"merging {ref} into {branch} conflicted in:\n{files}\n"
            f"Resolve each file, commit the merge, then run `rk {command}` again. "
            "Nothing was pushed.",
            code="merge_conflict",
        )
    if not result.up_to_date:
        ctx.changed.append(f"merged {ref} into {branch}")


@dataclass(frozen=True)
class SyncResult:
    branch: str
    base: str
    pushed: bool


@dataclass(frozen=True)
class PublishResult:
    branch: str
    base: str
    published: bool  # whether origin's branch was created or moved
    commits: tuple[publish_mod.PublishedCommit, ...]


def sync(ctx: Context, branch: str | None = None) -> SyncResult:
    synced, _published = _sync(ctx, branch, publish=False)
    return synced


def publish(ctx: Context, branch: str | None = None) -> PublishResult:
    """`wt sync`, publishing through the GitHub API instead of `git push` (see publish.py)."""
    publish_mod.require_token()
    synced, published = _sync(ctx, branch, publish=True)
    if published is None:  # _sync always publishes when asked to
        raise RkError("wt publish finished without publishing: this is a bug in rk")
    return PublishResult(synced.branch, synced.base, published.moved_ref, published.commits)


def _sync(
    ctx: Context, branch: str | None, *, publish: bool
) -> tuple[SyncResult, publish_mod.Published | None]:
    command = "wt publish" if publish else "wt sync"
    branch = _resolve_branch(ctx, branch)
    wt = _worktree_of(ctx, branch)
    config = load_repo_config(wt.path)

    dirty = git.status_porcelain(wt.path, exclude=config.worktree.env_dirs)
    if dirty or git.merge_in_progress(wt.path):
        listing = "\n".join(f"  {line}" for line in dirty[:20]) or "  (a merge is in progress)"
        raise RkError(
            f"{branch} has uncommitted or untracked changes; commit them first:\n{listing}",
            code="dirty_worktree",
        )

    with lock.repo_lock(wt.path, command=command, say=ctx.say):
        git.fetch(wt.path)
        pr = ctx.github.pr_for_branch(branch)
        if (
            pr
            and git.config_get(wt.path, f"branch.{branch}.merge")
            and not git.remote_branch_exists(wt.path, branch)
            and _pr_finishes(wt.path, branch, pr)
        ):
            raise RkError(
                f"origin/{branch} is gone and PR #{pr.number} is {pr_state(pr)}, so {branch} is "
                f"finished: not pushing it back. Run `rk wt done {branch}` to remove it.",
                code="branch_finished",
            )
        remote_before = (
            git.out(["rev-parse", f"origin/{branch}"], wt.path)
            if git.remote_branch_exists(wt.path, branch)
            else None
        )
        if remote_before:
            _merge(ctx, wt.path, branch, f"origin/{branch}", command)

        if pr and pr.state == "open":
            base, why = pr.base_ref, f"the base of PR #{pr.number}"
        elif recorded := git.config_get(wt.path, f"branch.{branch}.{BASE_CONFIG_KEY}"):
            base, why = recorded, "the base it was started from (no open PR)"
        else:
            base, why = config.default_base, f"the {config.profile} default (no open PR)"
        if not git.remote_branch_exists(wt.path, base):
            raise RkError(f"base branch {base} ({why}) not found on origin", code="base_missing")
        ctx.say(f"Merging origin/{base}: {why}")
        _merge(ctx, wt.path, branch, f"origin/{base}", command)

    if config.worktree.check:
        try:
            _run_configured(config.worktree.check, wt.path, "check", ctx.child_to_stderr)
        except RkError as exc:
            # A worktree started with --no-setup, or before [worktree].setup existed, has no env:
            # the check fails for that reason, not because of the merge.
            missing = [d for d in config.worktree.env_dirs if not (wt.path / d).is_dir()]
            if not (config.worktree.setup and missing):
                raise
            steps = ", ".join(f"`{step}`" for step in config.worktree.setup)
            raise RkError(
                f"{exc}.\n{missing[0]} is missing, so this worktree was likely started without "
                f"its setup. Run it in {wt.path}: {steps}, then `rk {command}` again. "
                "Nothing was pushed.",
                code=exc.code,
            ) from None

    published: publish_mod.Published | None = None
    with lock.repo_lock(wt.path, command=command, say=ctx.say):
        head = git.out(["rev-parse", "HEAD"], wt.path)
        pushed = head != remote_before
        if publish:
            published = publish_mod.publish_branch(
                ctx.github,
                wt.path,
                branch,
                remote_has_branch=remote_before is not None,
                say=ctx.say,
                changed=ctx.changed,
            )
            pushed = published.moved_ref
        elif pushed:
            result = git.push(wt.path, branch)
            if not result.ok:
                raise RkError(
                    f"push of {branch} was rejected (origin/{branch} moved). "
                    f"Run `rk wt sync` again.\n{result.detail}",
                    code="push_rejected",
                )
            ctx.changed.append(f"pushed {branch} to origin")

        label = config.update_prs.conflict_label
        if pr and pr.state == "open" and label in pr.labels:
            ctx.github.remove_label(pr.number, label)
            ctx.changed.append(f"removed {label} from PR #{pr.number}")
    ctx.say(f"{branch} is in sync with origin/{base}")
    return SyncResult(branch, base, pushed), published


# --- wt done -------------------------------------------------------------------------------


def _force_remove_readonly(func: Callable[[str], object], path: str, _exc: object) -> None:
    # Windows: Git objects and some venv files are read-only, which stops rmtree.
    Path(path).chmod(stat.S_IWRITE)
    func(path)


def _rmtree(path: Path) -> None:
    shutil.rmtree(path, onexc=_force_remove_readonly)


# Regenerable tool caches: ignored by Git, but not work worth refusing `wt done` over.
_CACHE_DIRS = frozenset({"__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache"})
_REMOVING_MARKER = "rk-removing"


def _pr_finishes(cwd: Path, branch: str, pr: PullRequest) -> bool:
    """Whether `pr` (merged or closed) finished this `branch`: the branch's current head must be
    in the PR's head, or an old PR of a reused branch name would count for new work."""
    return (
        pr.finished
        and bool(pr.head_sha)
        and git.is_ancestor(cwd, f"refs/heads/{branch}", pr.head_sha)
    )


def _nothing_beyond_base(cwd: Path, branch: str, config: RepoConfig) -> bool:
    """Whether `branch` has no commits of its own: its head is already in origin's copy or the
    local copy of the base it was started from (or the profile's default). Such a branch needs no
    PR to be finished, since removing it loses no commit."""
    return any(
        git.ref_exists(cwd, ref) and git.is_ancestor(cwd, f"refs/heads/{branch}", ref)
        for ref in _base_refs(cwd, branch, config)
    )


def _base_refs(cwd: Path, branch: str, config: RepoConfig) -> list[str]:
    """The refs of the base `branch` was started from (or the profile's default): origin's copy
    and the local branch, which `wt start --from` may have used without ever pushing it."""
    base = git.config_get(cwd, f"branch.{branch}.{BASE_CONFIG_KEY}") or config.default_base
    return [f"refs/remotes/origin/{base}", f"refs/heads/{base}"]


def _ignored_outside(ignored: Sequence[str], env_dirs: Sequence[str]) -> list[str]:
    """The ignored paths that rk wouldn't remove anyway: not in an env dir, a cache or its own
    links file."""
    envs = [name.replace("\\", "/").strip("/") for name in env_dirs]
    kept = []
    for path in ignored:
        bare = path.rstrip("/")
        parts = bare.split("/")
        if bare == LOCAL_CONFIG_NAME or any(
            p in _CACHE_DIRS or p.endswith(".egg-info") for p in parts
        ):
            continue
        if any(bare == env or bare.startswith(env + "/") for env in envs):
            continue
        kept.append(path)
    return kept


def _remove_env_dir(env_dir: Path) -> None:
    try:
        _rmtree(env_dir)
    except OSError as exc:
        locked = exc.filename or env_dir
        raise RkError(
            f"couldn't remove {locked}: {exc.strerror or exc}.\n"
            f"Close whatever is using {env_dir} (a terminal, editor or running Python), then run "
            "`rk wt done` again. Nothing else was removed.",
            code="remove_failed",
        ) from exc


@dataclass(frozen=True)
class DoneResult:
    branch: str
    removed_path: Path | None  # None: the directory was already gone


def _main_checkout_message(main: Path, branch: str) -> str:
    """The `main_checkout` refusal, with the plain git steps that finish the branch by hand."""
    message = f"{branch} is checked out in the main checkout ({main}), which rk never removes"
    try:
        base = load_repo_config(main).default_base
    except RkError:
        return message
    if branch == base:
        return message
    return (
        f"{message}. To finish it there, switch back with `git switch {base}`, "
        f"then delete it with `git branch -d {branch}`"
    )


def done(
    ctx: Context,
    branch: str | None = None,
    allow_unmerged: bool = False,
    discard_changes: bool = False,
    delete_unpushed: bool = False,
) -> DoneResult:
    branch = _resolve_branch(ctx, branch)
    with lock.repo_lock(ctx.main, command="wt done", say=ctx.say):
        wt = git.worktree_for_branch(ctx.main, branch)
        if wt is None:
            raise RkError(
                f"{branch} has no worktree in {ctx.owner}/{ctx.repo}: nothing to remove",
                code="no_worktree",
            )
        if wt.path.resolve() == ctx.main.resolve():
            raise RkError(_main_checkout_message(ctx.main, branch), code="main_checkout")
        if not _inside(wt.path, ctx.repo_root_dir):
            raise RkError(
                f"the worktree for {branch} ({wt.path}) isn't under {ctx.repo_root_dir}, so rk "
                "didn't create it for this repo. Remove it with `git worktree remove` if intended.",
                code="outside_worktree_root",
            )
        if _inside(ctx.cwd, wt.path):
            raise RkError(
                f"run `rk wt done` from outside the worktree being removed, "
                f"such as the main checkout: {ctx.main}",
                code="inside_target",
            )

        git.fetch(ctx.main)
        problems: list[Problem] = []
        pr = ctx.github.pr_for_branch(branch)
        config = load_repo_config(wt.path)
        # Only a branch that finished on its own merits loses its remote copy: no override, and
        # its PR merged or its head already in the base.
        delete_remote = (
            not (allow_unmerged or discard_changes or delete_unpushed)
            and branch not in (config.default_base, *config.long_lived_branches)
            and bool(
                (pr and pr.merged and _pr_finishes(ctx.main, branch, pr))
                or _nothing_beyond_base(ctx.main, branch, config)
            )
        )
        if (
            not allow_unmerged
            and not (pr and _pr_finishes(ctx.main, branch, pr))
            and not _nothing_beyond_base(ctx.main, branch, config)
        ):
            if pr is None:
                what = "no PR was found"
            elif pr.finished:
                what = (
                    f"PR #{pr.number} is {pr_state(pr)} but doesn't contain the latest commit of "
                    f"{branch} (an older PR of the same branch name?)"
                )
            else:
                what = f"PR #{pr.number} is still open"
            problems.append(
                Problem(
                    "unmerged", f"{what} (--allow-unmerged removes it anyway)", "--allow-unmerged"
                )
            )
        # The base's own commits (a local base never pushed) aren't this branch's to lose.
        bases = [r for r in _base_refs(ctx.main, branch, config) if git.ref_exists(ctx.main, r)]
        unpushed = git.unpushed_commits(ctx.main, branch, also_not=bases)
        if unpushed and not delete_unpushed:
            problems.append(
                Problem(
                    "unpushed",
                    f"{len(unpushed)} unpushed commit(s) (--delete-unpushed loses them):\n"
                    + "\n".join(f"      {line}" for line in unpushed[:20]),
                    "--delete-unpushed",
                )
            )

        # A directory already gone means an earlier run got that far: only Git's record is left.
        present = wt.path.is_dir()
        if present:
            for name in config.worktree.env_dirs:
                tracked = git.tracked_files(wt.path, name.replace("\\", "/").strip("/"))
                if tracked:
                    raise RkError(
                        f"refusing to remove {branch}: `[worktree].env_dirs` entry {name!r} holds "
                        f"{len(tracked)} file(s) Git tracks (such as {tracked[0]}), and rk deletes "
                        "env dirs. Take it out of env_dirs in .repo-kit.toml.",
                        code="env_dir_tracked",
                    )
            # The env dirs are rk's to remove: an untracked .venv is not work that could be lost.
            dirty = git.status_porcelain(wt.path, exclude=config.worktree.env_dirs)
            if git.git_path(wt.path, _REMOVING_MARKER).exists():
                # An earlier run started removing and stopped: the files it deleted show as deleted.
                dirty = [line for line in dirty if not line.startswith((" D", "D "))]
            if dirty and not discard_changes:
                problems.append(
                    Problem(
                        "dirty_worktree",
                        f"{len(dirty)} uncommitted or untracked change(s) (--discard-changes loses "
                        "them):\n" + "\n".join(f"      {line}" for line in dirty[:20]),
                        "--discard-changes",
                    )
                )
            ignored = _ignored_outside(git.ignored_paths(wt.path), config.worktree.env_dirs)
            if ignored:
                problems.append(
                    Problem(
                        "ignored_files",
                        f"{len(ignored)} ignored file(s) that removing the worktree would delete "
                        "(move or delete them first; there is no override):\n"
                        + "\n".join(f"      {line}" for line in ignored[:20]),
                    )
                )
        if problems:
            listing = "\n".join(f"  - {p.message}" for p in problems)
            raise RkError(f"refusing to remove {branch}:\n{listing}", problems=problems)

        # Every check has passed. Remove the parts that fail on Windows file locks first, and
        # leave a marker before the step that deletes tracked files, so a rerun after a failure
        # there is clean.
        if present:
            links = wt.path / LOCAL_CONFIG_NAME
            if links.exists():
                links.unlink()
                ctx.changed.append(f"removed links ({LOCAL_CONFIG_NAME})")
            for name in config.worktree.env_dirs:
                env_dir = wt.path / name
                if env_dir.is_dir() and _inside(env_dir, wt.path):
                    _remove_env_dir(env_dir)
                    ctx.changed.append(f"removed {env_dir}")
            git.git_path(wt.path, _REMOVING_MARKER).write_text("removing\n", encoding="utf-8")
            try:
                git.worktree_remove(ctx.main, wt.path, force=True)
            except git.GitError as exc:
                raise RkError(
                    f"couldn't remove the worktree {wt.path}; something may be using a file in it "
                    "(an editor, terminal or running program). Close it, then run "
                    "`rk wt done` again; "
                    f"files already deleted from it are expected.\n{exc}",
                    code="remove_failed",
                ) from exc
            ctx.changed.append(f"removed worktree {wt.path}")
        git.worktree_prune(ctx.main)
        # -D, not -d: whether the work is safe was checked above against every remote ref (a merged
        # PR's commits live on its base), which `-d` can't see from the main checkout's HEAD.
        git.branch_delete(ctx.main, branch, force=True)
        ctx.changed.append(f"deleted local branch {branch}")
        if delete_remote and git.remote_branch_exists(ctx.main, branch):
            gone = git.delete_remote_branch(ctx.main, branch)
            if gone.ok:
                ctx.changed.append(f"deleted origin/{branch}")
            else:
                ctx.say(f"note: origin/{branch} wasn't deleted (already gone?): {gone.detail}")
    return DoneResult(branch, wt.path if present else None)


# --- wt list (and `rk doctor`'s stale worktrees) -------------------------------------------


def rk_worktrees(cwd: Path, root: Path) -> list[tuple[Path, str]]:
    """(path, branch) of each worktree of the repo at `cwd` that is under `root` (this repo's
    `<worktree_root>/<owner>-<repo>`) and on a branch. The main checkout is never under it."""
    root = root.resolve()
    return [
        (wt.path, wt.branch)
        for wt in git.worktree_list(cwd)
        if wt.branch and wt.path.resolve().is_relative_to(root)
    ]


def prs_for(branches: Sequence[str], github: GitHub) -> list[PullRequest | None]:
    """Each branch's PR (the open one, else the most recent), in order. Raises `RkError` on the
    first lookup that fails."""
    return [github.pr_for_branch(branch) for branch in branches]


def pr_state(pr: PullRequest | None) -> str:
    """open, draft, merged, closed, or none."""
    if pr is None:
        return "none"
    if pr.merged:
        return "merged"
    if pr.state == "closed":
        return "closed"
    return "draft" if pr.draft else "open"


@dataclass(frozen=True)
class WorktreeStatus:
    path: Path
    branch: str
    pr: PullRequest | None
    uncommitted: int | None  # None: the directory is gone
    unpushed: int


def _uncommitted(ctx: Context, path: Path) -> int | None:
    if not path.is_dir():
        return None
    try:
        env_dirs = load_repo_config(path).worktree.env_dirs
    except RkError:
        env_dirs = ctx.repo_config.worktree.env_dirs
    return len(git.status_porcelain(path, exclude=env_dirs))


def worktree_statuses(ctx: Context) -> tuple[list[WorktreeStatus], str]:
    """Every worktree of this repo under its worktree root, and a note when the PRs are unknown
    (empty when they're known). Reads only: nothing is written or fetched."""
    ours = rk_worktrees(ctx.main, ctx.repo_root_dir)
    note = ""
    prs: list[PullRequest | None] = [None] * len(ours)
    if isinstance(ctx.github, NoGitHub):
        note = "PRs unknown: origin isn't on GitHub"
    else:
        try:
            prs = prs_for([branch for _, branch in ours], ctx.github)
        except RkError as exc:
            note = f"PRs unknown: can't look them up\n{exc}"
    statuses = [
        WorktreeStatus(
            path=path,
            branch=branch,
            pr=pr,
            uncommitted=_uncommitted(ctx, path),
            unpushed=len(git.unpushed_commits(ctx.main, branch)),
        )
        for (path, branch), pr in zip(ours, prs, strict=True)
    ]
    return statuses, note


def worktree_dict(st: WorktreeStatus, prs_known: bool) -> dict[str, object]:
    """One worktree as the JSON of `rk wt list` and `rk status`."""
    pr = {"number": st.pr.number, "state": pr_state(st.pr)} if st.pr is not None else None
    return {
        "branch": st.branch,
        "path": str(st.path),
        "pr": pr,
        "pr_known": prs_known,
        "uncommitted": st.uncommitted,  # null: the directory is gone
        "unpushed": st.unpushed,
    }


def list_result(statuses: Sequence[WorktreeStatus], note: str) -> dict[str, object]:
    """The `result` of `rk wt list --json`."""
    known = not note
    return {
        "worktrees": [worktree_dict(st, known) for st in statuses],
        "prs_known": known,
        "note": note,
    }


def render_list(statuses: Sequence[WorktreeStatus], prs_known: bool) -> list[str]:
    """One aligned line per worktree, under a header."""
    rows = [("BRANCH", "PR", "LOCAL", "PATH")]
    for st in statuses:
        if st.pr is not None:
            pr = f"#{st.pr.number} {pr_state(st.pr)}"
        else:
            pr = "none" if prs_known else "?"
        flags = [
            "directory missing" if st.uncommitted is None else "",
            f"{st.uncommitted} uncommitted" if st.uncommitted else "",
            f"{st.unpushed} unpushed" if st.unpushed else "",
        ]
        local = ", ".join(f for f in flags if f) or "clean"
        rows.append((st.branch, pr, local, str(st.path)))
    widths = [max(len(row[i]) for row in rows) for i in range(3)]
    return [
        "  ".join(
            [*(cell.ljust(width) for cell, width in zip(row[:3], widths, strict=True)), row[3]]
        )
        for row in rows
    ]


def list_worktrees(ctx: Context) -> int:
    """The command: print this repo's worktrees. Always exits 0."""
    statuses, note = worktree_statuses(ctx)
    if not statuses:
        ctx.say(f"No worktrees under {ctx.repo_root_dir}")
    else:
        for line in render_list(statuses, prs_known=not note):
            ctx.say(line)
    for line in note.splitlines():
        ctx.say(line)
    return 0
