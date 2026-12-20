"""`tasks.toml` and `rk tasks`: parse, validate, derive state, report. See docs/tasks.md.

The file says what a task *is*; git and GitHub say what is *happening* to it, and that is worked
out on every run (reconcile, don't replay). This module only reads: rk never writes the task file.

Four parts: parse and validate (pure, every problem at once), derive state (git, then PRs behind the
`GitHub` protocol), pick the next task, and the `run_*` entry points the CLI calls.
"""

from __future__ import annotations

import difflib
import re
import shutil
import sys
import tomllib
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

from repo_kit import files, git, lock, output
from repo_kit.checks import TYPES, parse_header
from repo_kit.config import (
    TasksConfig,
    has_repo_config_table,
    load_repo_config,
    plain_relative_path,
)
from repo_kit.errors import Problem, RkError
from repo_kit.github import GhCliGitHub, GitHub, NoGitHub, PullRequest
from repo_kit.worktree import pr_state, validate_branch

SCHEMA_VERSION = 1
RK_TASK_KEY = "rkTask"  # git config branch.<name>.rkTask: the task a branch was started for

ID_PATTERN = re.compile(r"^[a-z0-9][a-z0-9-]{1,38}[a-z0-9]$")
# A phase key is the same slug, but may be shorter (`p2`), as the spec's examples are.
PHASE_KEY_PATTERN = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,38}[a-z0-9])?$")
TITLE_MAX = 72
OWNERS = ("lead", "you", "any")
STATUSES = ("open", "blocked", "done", "dropped")
SIZES = ("s", "m", "l")
PRIORITIES = (1, 4)  # lowest and highest number allowed: 1 is the highest priority

# Derived states: the stored statuses, plus what git and GitHub add for an open task.
STATES = ("ready", "waiting", "parked", "in_progress", "shipped", "blocked", "done", "dropped")

_TOP_KEYS = ("schema", "phases", "tasks")
_PHASE_KEYS = ("title", "order", "summary", "done_when", "parked")
_TASK_KEYS = (
    "id",
    "title",
    "type",
    "phase",
    "owner",
    "priority",
    "status",
    "blocked_reason",
    "size",
    "depends_on",
    "issue",
    "paths",
    "summary",
    "acceptance",
    "meta",
)


# --- the file as data ------------------------------------------------------------------------


@dataclass(frozen=True)
class Phase:
    key: str
    title: str
    order: int
    done_when: str = ""
    parked: bool = False
    summary: str = ""


@dataclass(frozen=True)
class Task:
    id: str
    title: str
    type: str
    index: int  # position in the file: the last tie-break for `next`
    phase: str | None = None
    owner: str = "any"
    priority: int = 3
    status: str = "open"
    blocked_reason: str = ""
    size: str | None = None
    depends_on: tuple[str, ...] = ()
    issue: int = 0
    paths: tuple[str, ...] = ()
    summary: str = ""
    acceptance: tuple[str, ...] = ()
    meta: Mapping[str, Any] = field(default_factory=dict)

    @property
    def branch(self) -> str:
        """The branch this task is worked on, `<type>/<id>`."""
        return f"{self.type}/{self.id}"


@dataclass(frozen=True)
class TaskFile:
    phases: Mapping[str, Phase]
    tasks: tuple[Task, ...]

    def by_id(self) -> dict[str, Task]:
        return {t.id: t for t in self.tasks}


@dataclass(frozen=True)
class Warn:
    """A warning: the same shape as an error, with no override. `task` is the id it is about."""

    code: str
    message: str
    task: str | None = None

    def as_dict(self) -> dict[str, str]:
        return {"code": self.code, "message": self.message}


@dataclass(frozen=True)
class Validation:
    """What validating a task file found. `file` is set only when there are no errors."""

    file: TaskFile | None
    errors: tuple[Problem, ...]
    warnings: tuple[Warn, ...]


# --- validation (pure) -----------------------------------------------------------------------


class _Checker:
    """Collects every problem under `source`, naming each by its key path."""

    def __init__(self, source: str, exists: Callable[[str], bool] | None) -> None:
        self.source = source
        self.exists = exists
        self.errors: list[Problem] = []
        self.warnings: list[Warn] = []

    def error(self, code: str, path: str, text: str) -> None:
        self.errors.append(Problem(code, f"{self.source}: {path}: {text}"))

    def warn(self, code: str, path: str, text: str, task: str | None) -> None:
        self.warnings.append(Warn(code, f"{self.source}: {path}: {text}", task))

    def unknown_keys(self, table: Mapping[str, Any], allowed: Sequence[str], path: str) -> None:
        for key in table:
            if key not in allowed:
                where = f"{path}.{key}" if path else key
                self.error("unknown_key", where, f"unknown key `{key}`")

    def string(self, table: Mapping[str, Any], key: str, path: str) -> str | None:
        """The string at `key`, or None when it is absent or the wrong type (an error)."""
        if key not in table:
            return None
        value = table[key]
        if not isinstance(value, str):
            self.error("bad_type", f"{path}.{key}", f"must be a string, got {value!r}")
            return None
        return value

    def integer(self, table: Mapping[str, Any], key: str, path: str) -> int | None:
        if key not in table:
            return None
        value = table[key]
        if isinstance(value, bool) or not isinstance(value, int):
            self.error("bad_type", f"{path}.{key}", f"must be an integer, got {value!r}")
            return None
        return value

    def choice(
        self, table: Mapping[str, Any], key: str, allowed: Sequence[str], path: str
    ) -> str | None:
        value = self.string(table, key, path)
        if value is not None and value not in allowed:
            self.error(
                "bad_type", f"{path}.{key}", f"{value!r} must be one of {', '.join(allowed)}"
            )
            return None
        return value

    def string_list(self, table: Mapping[str, Any], key: str, path: str) -> list[str] | None:
        if key not in table:
            return None
        value = table[key]
        if not isinstance(value, list):
            self.error("bad_type", f"{path}.{key}", f"must be a list of strings, got {value!r}")
            return None
        items: list[str] = []
        for i, item in enumerate(value):
            if isinstance(item, str):
                items.append(item)
            else:
                self.error("bad_type", f"{path}.{key}[{i}]", f"must be a string, got {item!r}")
        return items


def _validate_phases(chk: _Checker, raw: object) -> dict[str, Phase]:
    phases: dict[str, Phase] = {}
    if raw is None:
        return phases
    if not isinstance(raw, dict):
        chk.error("bad_type", "phases", "must be a table of phases")
        return phases
    seen_orders: dict[int, str] = {}
    for key, table in raw.items():
        path = f"phases.{key}"
        if not PHASE_KEY_PATTERN.match(key):
            chk.error("bad_id", path, f"phase key {key!r} must match {PHASE_KEY_PATTERN.pattern}")
        if not isinstance(table, dict):
            chk.error("bad_type", path, "must be a table")
            continue
        chk.unknown_keys(table, _PHASE_KEYS, path)
        title = chk.string(table, "title", path)
        if "title" not in table:
            chk.error("bad_type", f"{path}.title", "is required")
        order = chk.integer(table, "order", path)
        if "order" not in table:
            chk.error("bad_type", f"{path}.order", "is required")
        summary = chk.string(table, "summary", path) or ""
        done_when = chk.string(table, "done_when", path) or ""
        parked = table.get("parked", False)
        if not isinstance(parked, bool):
            chk.error("bad_type", f"{path}.parked", f"must be true or false, got {parked!r}")
            parked = False
        if order is not None:
            if order in seen_orders:
                chk.error(
                    "duplicate_phase_order",
                    f"{path}.order",
                    f"order {order} is already used by phase `{seen_orders[order]}`",
                )
            else:
                seen_orders[order] = key
        if title is not None and order is not None:
            phases[key] = Phase(key, title, order, done_when, parked, summary)
    return phases


def _check_title(chk: _Checker, title: str, path: str) -> None:
    if not title.strip() or len(title) > TITLE_MAX:
        chk.error("bad_type", path, f"must be 1 to {TITLE_MAX} characters, got {len(title)}")
    elif "\n" in title or "\r" in title:
        chk.error("bad_type", path, "must be one line")
    elif title.rstrip().endswith("."):
        chk.error("bad_type", path, "must not end with `.`")


def _validate_task(
    chk: _Checker, index: int, table: Mapping[str, Any], phases: Mapping[str, Phase]
) -> Task | None:
    path = f"tasks[{index}]"
    before = len(chk.errors)
    chk.unknown_keys(table, _TASK_KEYS, path)

    task_id = chk.string(table, "id", path)
    if "id" not in table:
        chk.error("bad_id", f"{path}.id", "is required")
    elif task_id is not None and not ID_PATTERN.match(task_id):
        chk.error("bad_id", f"{path}.id", f"{task_id!r} must match {ID_PATTERN.pattern}")
        task_id = None

    title = chk.string(table, "title", path)
    if "title" not in table:
        chk.error("bad_type", f"{path}.title", "is required")
    elif title is not None:
        _check_title(chk, title, f"{path}.title")

    kind = chk.choice(table, "type", TYPES, path)
    if "type" not in table:
        chk.error("bad_type", f"{path}.type", "is required")
    if kind and task_id:
        try:
            validate_branch(f"{kind}/{task_id}")
        except RkError as exc:
            chk.error("bad_id", f"{path}.id", str(exc))

    phase = chk.string(table, "phase", path)
    if phase is not None and phase not in phases:
        known = ", ".join(phases) or "none defined"
        chk.error("unknown_phase", f"{path}.phase", f"{phase!r} is not a defined phase ({known})")
    owner = chk.choice(table, "owner", OWNERS, path) or "any"
    status = chk.choice(table, "status", STATUSES, path) or "open"
    size = chk.choice(table, "size", SIZES, path)

    priority = chk.integer(table, "priority", path)
    if priority is not None and not PRIORITIES[0] <= priority <= PRIORITIES[1]:
        chk.error("bad_type", f"{path}.priority", f"{priority} must be 1 to 4")
        priority = None
    issue = chk.integer(table, "issue", path)
    if issue is not None and issue < 0:
        chk.error("bad_type", f"{path}.issue", f"{issue} must be 0 or more")
        issue = None

    depends_on = chk.string_list(table, "depends_on", path) or []
    blocked_reason = chk.string(table, "blocked_reason", path) or ""
    if status == "blocked" and not depends_on and not blocked_reason.strip():
        chk.error(
            "blocked_reason",
            f"{path}.blocked_reason",
            "is required when a task is blocked and has no `depends_on`",
        )
    elif "blocked_reason" in table and (status != "blocked" or depends_on):
        chk.error(
            "blocked_reason",
            f"{path}.blocked_reason",
            "is only allowed on a blocked task with no `depends_on`",
        )

    paths = chk.string_list(table, "paths", path) or []
    for i, entry in enumerate(paths):
        if not plain_relative_path(entry):
            chk.error(
                "bad_path",
                f"{path}.paths[{i}]",
                f"{entry!r} must be a plain relative path: no `..`, absolute path or pattern",
            )
        elif chk.exists is not None and not chk.exists(entry):
            chk.warn("path_missing", f"{path}.paths[{i}]", f"{entry!r} doesn't exist", task_id)

    summary = chk.string(table, "summary", path) or ""
    acceptance = chk.string_list(table, "acceptance", path)
    if status == "open" and owner in ("lead", "any") and not acceptance:
        chk.error(
            "missing_acceptance",
            f"{path}.acceptance",
            "an open task owned by `lead` or `any` needs at least one acceptance line",
        )
    meta = table.get("meta", {})
    if not isinstance(meta, dict):
        chk.error("bad_type", f"{path}.meta", "must be a table")
        meta = {}

    if len(chk.errors) > before or kind is None or title is None or task_id is None:
        return None
    return Task(
        id=task_id,
        title=title,
        type=kind,
        index=index,
        phase=phase,
        owner=owner,
        priority=priority or 3,
        status=status,
        blocked_reason=blocked_reason,
        size=size,
        depends_on=tuple(depends_on),
        issue=issue or 0,
        paths=tuple(paths),
        summary=summary,
        acceptance=tuple(acceptance or ()),
        meta=dict(meta),
    )


def find_cycle(graph: Mapping[str, Sequence[str]]) -> list[str] | None:
    """One dependency cycle in `graph` (id -> ids), as `[a, b, a]`, or None. Visits ids in the
    order given, so the report is stable."""
    done: set[str] = set()

    def visit(node: str, stack: list[str]) -> list[str] | None:
        if node in stack:
            return [*stack[stack.index(node) :], node]
        if node in done:
            return None
        for dep in graph.get(node, ()):
            if dep in graph and dep != node:
                found = visit(dep, [*stack, node])
                if found:
                    return found
        done.add(node)
        return None

    for start in graph:
        found = visit(start, [])
        if found:
            return found
    return None


def _check_dependencies(chk: _Checker, raw_tasks: list[tuple[int, Mapping[str, Any]]]) -> None:
    """Dependency errors need every id, so they run after each task has been read."""
    ids: dict[str, str] = {}  # id -> status
    for _, table in raw_tasks:
        task_id = table.get("id")
        if isinstance(task_id, str) and task_id not in ids:
            status = table.get("status", "open")
            ids[task_id] = status if isinstance(status, str) else "open"
    graph: dict[str, list[str]] = {}
    where: dict[tuple[str, str], str] = {}  # (task, dep) -> key path
    for index, table in raw_tasks:
        task_id = table.get("id")
        deps = table.get("depends_on")
        if not isinstance(task_id, str) or not isinstance(deps, list) or task_id in graph:
            continue
        graph[task_id] = []
        for j, dep in enumerate(deps):
            if not isinstance(dep, str):
                continue
            path = f"tasks[{index}].depends_on[{j}]"
            where[(task_id, dep)] = path
            if dep == task_id:
                chk.error("self_dependency", path, f"`{task_id}` depends on itself")
            elif dep not in ids:
                chk.error("unknown_dependency", path, f"no task has the id {dep!r}")
            else:
                graph[task_id].append(dep)
                if ids[dep] == "dropped" and ids[task_id] in ("open", "blocked"):
                    chk.warn(
                        "depends_on_dropped", path, f"`{dep}` was dropped: drop this link", task_id
                    )
    for node in list(graph):
        graph.setdefault(node, [])
    cycle = find_cycle(graph)
    if cycle:
        path = where.get((cycle[-2], cycle[-1]), f"tasks.{cycle[0]}")
        chk.error("dependency_cycle", path, "dependency cycle: " + " -> ".join(cycle))


def validate(
    data: Mapping[str, Any], source: str, exists: Callable[[str], bool] | None = None
) -> Validation:
    """Check parsed `tasks.toml` data. Returns every problem at once, with its code and key path.
    `exists(path)` answers whether a `paths` entry is there; None skips that warning."""
    chk = _Checker(source, exists)
    schema = data.get("schema")
    if isinstance(schema, bool) or not isinstance(schema, int):
        chk.error("schema_version", "schema", f"must be {SCHEMA_VERSION}, got {schema!r}")
        return Validation(None, tuple(chk.errors), ())
    if schema > SCHEMA_VERSION:
        chk.error(
            "schema_version",
            "schema",
            f"schema {schema} is newer than this rk reads ({SCHEMA_VERSION}): upgrade rk",
        )
        return Validation(None, tuple(chk.errors), ())
    if schema != SCHEMA_VERSION:
        chk.error("schema_version", "schema", f"must be {SCHEMA_VERSION}, got {schema}")
        return Validation(None, tuple(chk.errors), ())

    chk.unknown_keys(data, _TOP_KEYS, "")
    phases = _validate_phases(chk, data.get("phases"))

    raw = data.get("tasks", [])
    tasks: list[Task] = []
    if not isinstance(raw, list) or not all(isinstance(t, dict) for t in raw):
        chk.error("bad_type", "tasks", "must be an array of tables, `[[tasks]]`")
    else:
        seen: set[str] = set()
        for index, table in enumerate(raw):
            task = _validate_task(chk, index, table, phases)
            task_id = table.get("id")
            if isinstance(task_id, str) and ID_PATTERN.match(task_id):
                if task_id in seen:
                    chk.error("duplicate_id", f"tasks[{index}].id", f"id {task_id!r} is used twice")
                    task = None
                seen.add(task_id)
            if task is not None:
                tasks.append(task)
        _check_dependencies(chk, list(enumerate(raw)))

    if chk.errors:
        return Validation(None, tuple(chk.errors), tuple(chk.warnings))
    return Validation(TaskFile(phases, tuple(tasks)), (), tuple(chk.warnings))


def parse_text(text: str, source: str, exists: Callable[[str], bool] | None = None) -> Validation:
    """Parse and validate `tasks.toml` text. A syntax error is a `bad_toml` error."""
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        return Validation(None, (Problem("bad_toml", f"{source}: {exc}"),), ())
    return validate(data, source, exists)


# --- derived state ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Claim:
    """What git and GitHub show about one task's branch."""

    local: bool = False
    remote: bool = False
    pr: PullRequest | None = None  # the open PR, else the merged one
    pr_known: bool = True  # False: the PR lookup wasn't possible (offline, no GitHub, error)
    # The branch's latest activity: its tip commit, or the local branch's last ref update.
    last_commit: date | None = None


def derive_state(task: Task, file: TaskFile, claim: Claim) -> str:
    """The task's derived state (docs/tasks.md): stored status, then claims, then dependencies."""
    if task.status != "open":
        return task.status
    pr = claim.pr
    if pr is not None and pr.state == "open":
        return "in_progress"
    if pr is not None and pr.merged:
        return "shipped"
    if claim.local or claim.remote:
        return "in_progress"
    by_id = file.by_id()
    if any(by_id[d].status not in ("done", "dropped") for d in task.depends_on):
        return "waiting"
    if task.phase and file.phases[task.phase].parked:
        return "parked"
    return "ready"


def waiting_on(task: Task, file: TaskFile) -> list[str]:
    by_id = file.by_id()
    return [d for d in task.depends_on if by_id[d].status not in ("done", "dropped")]


def _rk_task_branches(root: Path) -> dict[str, list[str]]:
    """Task id -> the local branches whose `branch.<name>.rkTask` names it."""
    proc = git.run(["config", "--get-regexp", r"^branch\..*\.rktask$"], root, check=False)
    found: dict[str, list[str]] = {}
    for line in proc.stdout.splitlines():
        match = re.match(r"^branch\.(.+)\.rktask (.+)$", line.strip(), re.IGNORECASE)
        if match:
            found.setdefault(match[2].strip(), []).append(match[1])
    return found


def default_github(root: Path, offline: bool = False) -> GitHub:
    """GitHub for `root`'s origin, or `NoGitHub` when offline or the origin isn't on GitHub."""
    if offline:
        return NoGitHub()
    try:
        url = git.remote_url(root)
        if not git.is_github_url(url):
            return NoGitHub()
        owner, repo = git.parse_owner_repo(url)
    except RkError:
        return NoGitHub()
    return GhCliGitHub(owner, repo)


@dataclass(frozen=True)
class Snapshot:
    """Every task's derived state at one moment."""

    file: TaskFile
    states: dict[str, str]
    claims: dict[str, Claim]
    prs_known: bool
    note: str
    # From `git blame` of the task file, filled by `_snap`: when each task was last edited, and the
    # commit that last set a task's `status` line.
    touched: dict[str, date] = field(default_factory=dict)
    status_commits: dict[str, str] = field(default_factory=dict)


def snapshot(root: Path, file: TaskFile, github: GitHub, only: set[str] | None = None) -> Snapshot:
    """Derive the state of each task (just `only`, if given). Reads git, then the PRs through
    `github`; if the PRs can't be read, `prs_known` is False and the PR-based states fall back to
    what git alone shows."""
    claims: dict[str, Claim] = {}
    note = ""
    prs_ok = not isinstance(github, NoGitHub)
    if not prs_ok:
        note = "PRs unknown: origin isn't on GitHub, or --offline"
    extra_branches = _rk_task_branches(root)
    for task in file.tasks:
        if task.status != "open" or (only is not None and task.id not in only):
            continue
        branches = [task.branch, *(b for b in extra_branches.get(task.id, []) if b != task.branch)]
        local = any(git.local_branch_exists(root, b) for b in branches)
        remote = any(git.remote_branch_exists(root, b) for b in branches)
        pr: PullRequest | None = None
        known = prs_ok
        if prs_ok:
            try:
                prs = [p for b in branches for p in github.prs_for_branch(b)]
            except RkError as exc:
                prs_ok = known = False
                note = f"PRs unknown: can't look them up\n{exc}"
            else:
                pr = next((p for p in prs if p.state == "open"), None) or next(
                    (p for p in prs if p.merged), None
                )
        last = branch_activity(root, branches) if local or remote else None
        claims[task.id] = Claim(local, remote, pr, known, last)
    states = {
        t.id: derive_state(t, file, claims.get(t.id, Claim()))
        for t in file.tasks
        if _wanted(t, only)
    }
    if not prs_ok and not note:
        note = "PRs unknown"
    return Snapshot(file, states, claims, prs_ok, note)


def _wanted(task: Task, only: set[str] | None) -> bool:
    return only is None or task.id in only


def shipped_warnings(snap: Snapshot) -> list[Warn]:
    return [
        Warn(
            "shipped_not_marked",
            f"task `{t.id}` has a merged PR but the file still says open: mark it done",
            t.id,
        )
        for t in snap.file.tasks
        if snap.states.get(t.id) == "shipped"
    ]


def shipped_prs(snap: Snapshot) -> list[tuple[Task, PullRequest]]:
    """The open tasks whose claim PR is merged, with that PR."""
    found = []
    for t in snap.file.tasks:
        pr = snap.claims[t.id].pr if t.id in snap.claims else None
        if snap.states.get(t.id) == "shipped" and pr is not None:
            found.append((t, pr))
    return found


def shipped_dependencies(root: Path, file: TaskFile, task: Task, github: GitHub) -> dict[str, int]:
    """Dependencies of `task` that still wait in the file but whose PR is merged: id -> PR number.
    They don't make `task` ready: the lead marks them done."""
    pending = {d for d in waiting_on(task, file) if file.by_id()[d].status == "open"}
    if not pending:
        return {}
    snap = snapshot(root, file, github, only=pending)
    return {t.id: pr.number for t, pr in shipped_prs(snap)}


# --- staleness and the lifecycle, from git ---------------------------------------------------
# Nothing here is stored in the task file: dates come from `git blame` of the file and from the
# task branches, on every run (docs/tasks.md#staleness).

_ZERO_SHA = "0" * 40
_BLOCK_END = re.compile(r"^\s*\[\[tasks\]\]\s*(#.*)?$|^\s*\[phases\.")
_ID_LINE = re.compile(r"""^\s*id\s*=\s*["']([^"']+)["']""")
_STATUS_LINE = re.compile(r"^\s*status\s*=")


@dataclass(frozen=True)
class BlameLine:
    text: str
    sha: str  # all zeros for a line that isn't committed yet
    when: date


def task_blocks(lines: Sequence[str]) -> dict[str, list[int]]:
    """Task id -> the indexes of its meaningful lines. A block runs from `[[tasks]]` to the next
    `[[tasks]]` or `[phases.` table; blank and comment lines aren't part of it, so a section
    comment between tasks never dates the task above it."""
    blocks: dict[str, list[int]] = {}
    current: list[int] | None = None
    task_id: str | None = None
    for index, line in enumerate(lines):
        if _BLOCK_END.match(line):
            if current is not None and task_id is not None:
                blocks[task_id] = current
            current, task_id = (
                ([index], None) if line.strip().startswith("[[tasks]]") else (None, None)
            )
            continue
        if current is None:
            continue
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        current.append(index)
        match = _ID_LINE.match(line)
        if match and task_id is None:
            task_id = match[1]
    if current is not None and task_id is not None:
        blocks[task_id] = current
    return blocks


def parse_blame(porcelain: str) -> list[BlameLine]:
    """`git blame --line-porcelain` output as one entry per line of the file."""
    result: list[BlameLine] = []
    sha = ""
    when = date.min
    for raw in porcelain.split("\n"):
        if raw.startswith("\t"):
            result.append(BlameLine(raw[1:], sha, when))
        elif raw.startswith("committer-time "):
            when = datetime.fromtimestamp(int(raw.split()[1]), UTC).date()
        elif re.match(r"^[0-9a-f]{40} \d+ \d+", raw):
            sha = raw[:40]
    return result


def blame(root: Path, rel: str) -> list[BlameLine]:
    """The task file's lines with the commit that last changed each, or [] when git can't say
    (no commits yet, the file never committed). Uncommitted lines are dated today."""
    proc = git.run(["blame", "--line-porcelain", "--", rel], root, check=False)
    return parse_blame(proc.stdout) if proc.returncode == 0 else []


def touched_dates(lines: Sequence[BlameLine]) -> dict[str, date]:
    """Task id -> the newest date among its lines: when the task was last edited."""
    texts = [line.text for line in lines]
    return {
        task_id: max(lines[i].when for i in indexes)
        for task_id, indexes in task_blocks(texts).items()
    }


def status_commits(lines: Sequence[BlameLine]) -> dict[str, str]:
    """Task id -> the commit that last set its `status` line, for tasks that have one."""
    texts = [line.text for line in lines]
    found: dict[str, str] = {}
    for task_id, indexes in task_blocks(texts).items():
        for i in indexes:
            if _STATUS_LINE.match(texts[i]):
                found[task_id] = lines[i].sha
    return found


def _unix_date(text: str) -> date | None:
    text = text.strip()
    return datetime.fromtimestamp(int(text), UTC).date() if text.isdigit() else None


def branch_activity(root: Path, branches: Sequence[str]) -> date | None:
    """The newest sign of work on any of `branches`: a tip commit (local or on origin), or the
    local branch's last ref update, so a branch made today with no commits yet isn't idle."""
    found: list[date] = []
    for branch in branches:
        for ref in (f"refs/heads/{branch}", f"refs/remotes/origin/{branch}"):
            proc = git.run(["log", "-1", "--format=%ct", ref, "--"], root, check=False)
            if proc.returncode == 0 and (when := _unix_date(proc.stdout)):
                found.append(when)
        proc = git.run(
            ["reflog", "show", "-n1", "--date=unix", "--format=%gd", f"refs/heads/{branch}", "--"],
            root,
            check=False,
        )
        match = re.search(r"@\{(\d+)\}", proc.stdout) if proc.returncode == 0 else None
        if match and (when := _unix_date(match[1])):
            found.append(when)
    return max(found) if found else None


def latest_tag(root: Path) -> str | None:
    """The newest tag reachable from HEAD: the latest release, for `prune_after_release`."""
    proc = git.run(["describe", "--tags", "--abbrev=0", "HEAD"], root, check=False)
    if proc.returncode != 0:
        return None
    return proc.stdout.strip() or None


def merged_ref(root: Path, branch: str) -> str | None:
    """Where `branch` is, for `prune_after_merge`: `origin/<branch>` as last fetched, else the
    local branch, else None. Nothing is fetched."""
    for ref in (f"refs/remotes/origin/{branch}", f"refs/heads/{branch}"):
        proc = git.run(["rev-parse", "--verify", "--quiet", ref], root, check=False)
        if proc.returncode == 0:
            return ref
    return None


# The commit types that make a release worth cutting: what release-please lists for users.
RELEASE_TYPES = ("feat", "fix")


def feat_fix_since(root: Path, tag: str | None) -> int:
    """How many non-merge feat and fix commits HEAD has past `tag`; all of history when None."""
    subjects = git.log_subjects(root, f"{tag}..HEAD" if tag else "HEAD")
    return sum(
        1
        for _, subject in subjects
        if (header := parse_header(subject)) and header.type in RELEASE_TYPES
    )


def planned_release(file: TaskFile) -> bool:
    """Whether a release task is already planned: an open chore for `you` that `depends_on` the
    tasks it ships (docs/tasks.md#lifecycle). A `blocked` task can't have `depends_on`."""
    return any(
        t.status == "open" and t.type == "chore" and t.owner == "you" and t.depends_on
        for t in file.tasks
    )


def release_due_warning(count: int, every: int, planned: bool, tag: str | None) -> Warn | None:
    """`release_due` once `count` feat/fix commits reach `every`, unless it's off (0) or a release
    task is already planned."""
    if every <= 0 or planned or count < every:
        return None
    since = tag or "the first commit"
    return Warn(
        "release_due",
        f"{count} feat/fix commits since {since} (release_every = {every}): add a release task "
        "(docs/tasks.md#lifecycle)",
    )


def release_warnings(loaded: Loaded, file: TaskFile) -> list[Warn]:
    """`release_due` for the repo. Asks git nothing when it's off, a release is planned, or the
    profile cuts no releases (live)."""
    every = loaded.config.release_every
    if not loaded.releases or every <= 0 or planned_release(file):
        return []
    tag = latest_tag(loaded.root)
    warn = release_due_warning(feat_fix_since(loaded.root, tag), every, False, tag)
    return [warn] if warn else []


def _released(root: Path, sha: str, tag: str) -> bool:
    if sha == _ZERO_SHA:
        return False
    proc = git.run(["merge-base", "--is-ancestor", sha, tag], root, check=False)
    return proc.returncode == 0


def _older_than(when: date | None, days: int, today: date) -> int | None:
    """How many days old `when` is, if that is past `days`; None when it isn't, or `days` is 0."""
    if when is None or days <= 0:
        return None
    age = (today - when).days
    return age if age > days else None


def _prunable(snap: Snapshot, released: Callable[[str], bool]) -> set[str]:
    """The done or dropped, shipped tasks that can be removed together. A task stays out while
    any task outside the set depends on it, so removing the set never leaves an unknown
    dependency. A fixed point: drop such members, then look again."""
    file = snap.file
    prunable = {
        t.id for t in file.tasks if snap.states.get(t.id) in ("done", "dropped") and released(t.id)
    }
    while True:
        held = {d for t in file.tasks if t.id not in prunable for d in t.depends_on}
        if not prunable & held:
            return prunable
        prunable -= held


def stale_warnings(
    snap: Snapshot,
    config: TasksConfig,
    today: date,
    released: Callable[[str], bool],
    on_branch: str = "",
) -> list[Warn]:
    """`stale_task`, `idle_claim`, and `prune_after_release` or `prune_after_merge`.
    `released(task_id)` answers whether the commit that set a done or dropped task's status has
    shipped: in the latest release, or, with `on_branch` (a repo without releases), on that
    branch. Each code keeps one meaning, so a reader of `--json` never has to ask which."""
    file = snap.file
    prunable = _prunable(snap, released)
    warns: list[Warn] = []
    for task in file.tasks:
        state = snap.states.get(task.id)
        if state is None:
            continue
        if state in ("ready", "waiting", "blocked"):
            age = _older_than(snap.touched.get(task.id), config.stale_days, today)
            if age is not None:
                warns.append(
                    Warn(
                        "stale_task",
                        f"task `{task.id}` hasn't been edited in {age} days: still wanted? "
                        "Update it, park it or drop it",
                        task.id,
                    )
                )
        elif state == "in_progress":
            claim = snap.claims.get(task.id, Claim())
            age = _older_than(claim.last_commit, config.idle_claim_days, today)
            if age is not None:
                warns.append(
                    Warn(
                        "idle_claim",
                        f"task `{task.id}` is in progress, but `{task.branch}` has had no "
                        f"activity in {age} days",
                        task.id,
                    )
                )
        elif task.id in prunable:
            if on_branch:
                warns.append(
                    Warn(
                        "prune_after_merge",
                        f"task `{task.id}` is {state} and that is merged to {on_branch}: remove it "
                        "from the task file",
                        task.id,
                    )
                )
            else:
                warns.append(
                    Warn(
                        "prune_after_release",
                        f"task `{task.id}` is {state} and a release has shipped it: remove it "
                        "from the task file",
                        task.id,
                    )
                )
    return warns


# --- picking the next task -------------------------------------------------------------------


def owner_matches(task_owner: str, wanted: str) -> bool:
    """`lead` means a Claude session can do it: `lead` or `any`. Other values match exactly."""
    return task_owner in ("lead", "any") if wanted == "lead" else task_owner == wanted


def order_key(task: Task, file: TaskFile) -> tuple[int, int, int, int]:
    """Phase order, then priority, then file position. Tasks with no phase come after every
    phased task."""
    if task.phase is None:
        return (1, 0, task.priority, task.index)
    return (0, file.phases[task.phase].order, task.priority, task.index)


def ready_tasks(snap: Snapshot, owner: str = "lead") -> list[Task]:
    """The `ready` tasks for `owner`, in the order `next` takes them."""
    ready = [
        t
        for t in snap.file.tasks
        if snap.states.get(t.id) == "ready" and owner_matches(t.owner, owner)
    ]
    return sorted(ready, key=lambda t: order_key(t, snap.file))


def pick_next(snap: Snapshot, owner: str = "lead") -> Task | None:
    picked = ready_tasks(snap, owner)
    return picked[0] if picked else None


# --- render ----------------------------------------------------------------------------------

RENDER_BLOCK = (
    "tasks"  # the block name in the `[tasks].render` file: `<!-- >>> repo-kit: tasks -->`
)


def _task_line(task: Task, parked: bool) -> str:
    text = f"**({task.owner})** {task.title}"
    if task.status == "blocked":
        reason = " ".join(task.blocked_reason.split()) or "waiting on " + ", ".join(task.depends_on)
        text += f" (blocked: {reason})"
    if task.issue:
        text += f" #{task.issue}"
    return f"- {text}" if parked else f"- [ ] {text}"


def render_block(file: TaskFile) -> str:
    """The Markdown held between the block markers: open and blocked tasks only, phases in order
    (heading, summary, "Done when"), then the tasks with no phase under "Other"."""
    visible = [t for t in file.tasks if t.status in ("open", "blocked")]
    sections: list[str] = []
    for phase in sorted(file.phases.values(), key=lambda p: p.order):
        mine = [t for t in visible if t.phase == phase.key]
        if not mine:
            continue
        parts = [f"## {phase.title}"]
        if phase.summary.strip():
            parts.append(phase.summary.strip())
        if phase.done_when.strip():
            parts.append(f"Done when {phase.done_when.strip()}")
        parts.append("\n".join(_task_line(t, phase.parked) for t in mine))
        sections.append("\n\n".join(parts))
    other = [t for t in visible if t.phase is None]
    if other:
        sections.append("## Other\n\n" + "\n".join(_task_line(t, False) for t in other))
    return "\n\n".join(sections) + "\n" if sections else ""


@dataclass(frozen=True)
class RenderPlan:
    """What `render` would leave in the file: `current` is None when the file doesn't exist."""

    rel: str
    path: Path
    current: str | None  # LF text
    wanted: str  # LF text
    crlf: bool

    @property
    def in_sync(self) -> bool:
        return self.current == self.wanted

    @property
    def state(self) -> str:
        if self.current is None:
            return "created"
        return "in_sync" if self.in_sync else "updated"

    def diff(self) -> str:
        return "".join(
            difflib.unified_diff(
                (self.current or "").splitlines(keepends=True),
                self.wanted.splitlines(keepends=True),
                fromfile=f"{self.rel} (now)",
                tofile=f"{self.rel} (rendered)",
            )
        )


def plan_render(loaded: Loaded) -> RenderPlan:
    """Work out the render file's wanted text. Raises `render_no_markers` for an existing file with
    no block, or with broken markers: rk never overwrites a file it doesn't have a block in."""
    rel = loaded.config.render
    path = loaded.root / rel
    raw = path.read_bytes().decode("utf-8") if path.is_file() else None
    return plan_render_text(loaded.file, rel, path, raw)


def plan_render_text(file: TaskFile, rel: str, path: Path, raw: str | None) -> RenderPlan:
    """`plan_render` for given text: `raw` is the render file's content, None if it doesn't exist.
    The pre-commit check passes the staged content, `render` the working tree's."""
    body = render_block(file)
    if raw is None:
        wanted = files.with_block("", rel, RENDER_BLOCK, body, None)
        return RenderPlan(rel, path, None, wanted, False)
    text = files.lf(raw)
    try:
        span = files.find_block(text, rel, RENDER_BLOCK)
    except RkError as exc:
        raise RkError(str(exc), code="render_no_markers") from exc
    if span is None:
        start, end = files.markers(rel, RENDER_BLOCK)
        raise RkError(
            f"{rel} has no `{RENDER_BLOCK}` block, so rk won't write to it. Add these two lines "
            f"where the tasks go, then run `rk tasks render`:\n  {start}\n  {end}",
            code="render_no_markers",
        )
    wanted = files.with_block(text, rel, RENDER_BLOCK, body, span)
    return RenderPlan(rel, path, text, wanted, "\r\n" in raw)


def render_problem(plan: RenderPlan) -> Problem:
    return Problem(
        "render_out_of_sync",
        f"{plan.rel} is out of sync with the task file: run `rk tasks render`, commit the result",
    )


def render(cwd: Path, check_only: bool) -> Outcome:
    loaded = load(cwd)
    if loaded.errors:
        return _failed(loaded)
    if not loaded.present:
        return _no_file(loaded, {"render": "", "state": "disabled", "diff": ""})
    base = {**_base_result(loaded), "warnings": [w.as_dict() for w in _warnings(loaded)]}
    if not loaded.config.render:
        result = {**base, "render": "", "state": "disabled", "diff": ""}
        return Outcome(result, ["no render file: set `[tasks].render` in .repo-kit.toml"])
    if check_only:
        try:
            plan = plan_render(loaded)
        except RkError as exc:
            return Outcome(None, errors=exc.errors)
        result = {**base, "render": plan.rel, "state": plan.state, "diff": plan.diff()}
        if plan.in_sync:
            return Outcome(result, [f"{plan.rel}: in sync"])
        return Outcome(result, plan.diff().splitlines(), errors=[render_problem(plan)])
    changed: list[str] = []
    with lock.repo_lock(loaded.root, command="tasks render"):
        try:
            plan = plan_render(loaded)
        except RkError as exc:
            return Outcome(None, errors=exc.errors)
        if not plan.in_sync:
            if plan.current is not None:
                backup = files.new_backup_root(loaded.root) / plan.rel
                backup.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(plan.path, backup)
            plan.path.parent.mkdir(parents=True, exist_ok=True)
            text = plan.wanted.replace("\n", "\r\n") if plan.crlf else plan.wanted
            plan.path.write_bytes(text.encode("utf-8"))
            changed.append(f"{'created' if plan.current is None else 'updated'} {plan.rel}")
    result = {**base, "render": plan.rel, "state": plan.state, "diff": ""}
    lines = ["Changed:", *(f"  - {c}" for c in changed)] if changed else ["Changed: nothing"]
    return Outcome(result, lines, changed=changed)


def staged_render(cwd: Path) -> Outcome:
    """The pre-commit check: the staged task file against the staged render file, so a commit can't
    carry one without the other. It reads the index only: it never writes, stages or takes the lock.

    Silent when there's nothing to check: no `[tasks]` table, no render file, or neither staged.
    """
    root = git.toplevel(cwd)
    config = load_repo_config(root).tasks
    nothing = Outcome({"checked": False})
    if not has_repo_config_table(root, "tasks") or not config.render:
        return nothing
    if not {config.file, config.render} & set(git.staged_paths(root)):
        return nothing
    text = git.index_text(root, config.file)
    if text is None:
        return nothing  # the task file is being removed: `pr-checks / tasks` judges that

    def exists(entry: str) -> bool:
        return (root / entry).exists()

    validation = parse_text(text, config.file, exists)
    if validation.file is None:
        hint = f"{config.file} as staged isn't valid: fix it (see `rk tasks check`), then stage it"
        return Outcome({"checked": True}, [hint], errors=list(validation.errors))
    staged = git.index_text(root, config.render)
    try:
        plan = plan_render_text(validation.file, config.render, root / config.render, staged)
    except RkError as exc:
        return Outcome({"checked": True}, errors=exc.errors)
    if plan.in_sync:
        return Outcome({"checked": True})
    problem = Problem(
        "render_out_of_sync",
        f"{plan.rel} as staged is out of sync with {config.file}: run `rk tasks render`, then "
        f"`git add {plan.rel}`",
    )
    return Outcome({"checked": True}, plan.diff().splitlines(), errors=[problem])


# --- loading and reporting -------------------------------------------------------------------


@dataclass(frozen=True)
class Loaded:
    root: Path
    config: TasksConfig
    path: Path
    present: bool
    validation: Validation | None
    errors: tuple[Problem, ...]
    # From the profile: whether the repo cuts releases, and the branch a merge lands on. Without
    # releases (live), a done task ships when it's on that branch, not in a tag.
    releases: bool = True
    default_base: str = "dev"

    @property
    def file(self) -> TaskFile:
        """The valid task file. Only for callers that checked `present` and `errors` first."""
        if self.validation is None or self.validation.file is None:
            raise RuntimeError("the task file isn't valid")
        return self.validation.file


def load(cwd: Path) -> Loaded:
    """Find and validate the task file for the repo at `cwd`. With no `[tasks]` table and no file,
    `present` is False and nothing is wrong; a `[tasks]` table that points at a missing file is."""
    root = git.toplevel(cwd)
    repo_config = load_repo_config(root)
    config = repo_config.tasks
    path = root / config.file

    def loaded(present: bool, validation: Validation | None, errors: tuple[Problem, ...]) -> Loaded:
        return Loaded(
            root,
            config,
            path,
            present,
            validation,
            errors,
            releases=repo_config.releases,
            default_base=repo_config.default_base,
        )

    if not path.is_file():
        if has_repo_config_table(root, "tasks"):
            problem = Problem(
                "task_file_missing", f"`[tasks].file` points at {config.file}, which doesn't exist"
            )
            return loaded(False, None, (problem,))
        return loaded(False, None, ())
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        return loaded(True, None, (Problem("bad_toml", f"{config.file}: {exc}"),))

    def exists(entry: str) -> bool:
        return (root / entry).exists()

    result = parse_text(text, config.file, exists)
    return loaded(True, result, result.errors)


def task_dict(task: Task, snap: Snapshot) -> dict[str, Any]:
    """One task as the JSON of `rk tasks list|show|next`: the file's fields plus derived state."""
    claim = snap.claims.get(task.id, Claim())
    pr = {"number": claim.pr.number, "state": pr_state(claim.pr)} if claim.pr else None
    return {
        "id": task.id,
        "title": task.title,
        "type": task.type,
        "phase": task.phase,
        "owner": task.owner,
        "priority": task.priority,
        "status": task.status,
        "blocked_reason": task.blocked_reason or None,
        "size": task.size,
        "depends_on": list(task.depends_on),
        "issue": task.issue or None,
        "paths": list(task.paths),
        "summary": task.summary,
        "acceptance": list(task.acceptance),
        "meta": dict(task.meta),
        "branch": task.branch,
        "state": snap.states[task.id],
        "waiting_on": waiting_on(task, snap.file),
        "pr_known": claim.pr_known,
        "touched": _iso(snap.touched.get(task.id)),
        "claim": {
            "local": claim.local,
            "remote": claim.remote,
            "pr": pr,
            "last_commit": _iso(claim.last_commit),
        },
    }


def _iso(when: date | None) -> str | None:
    return when.isoformat() if when else None


def _base_result(loaded: Loaded) -> dict[str, Any]:
    return {"file": loaded.config.file, "present": loaded.present, "warnings": []}


def _warnings(loaded: Loaded, extra: Sequence[Warn] = ()) -> list[Warn]:
    own = loaded.validation.warnings if loaded.validation else ()
    return [*own, *extra]


def _flag(claim: Claim) -> str:
    return "" if claim.pr_known else "?"


def _row(task: Task, snap: Snapshot) -> str:
    state = snap.states[task.id] + _flag(snap.claims.get(task.id, Claim()))
    phase = task.phase or "-"
    return f"{task.id:<30} {state:<12} {task.owner:<5} p{task.priority}  {phase:<10} {task.title}"


@dataclass
class Outcome:
    """What a command found: the JSON `result`, the lines for a person, and any errors."""

    result: dict[str, Any] | None
    lines: list[str] = field(default_factory=list)
    errors: list[Problem] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)  # stderr, for a person only
    changed: list[str] = field(default_factory=list)  # what a write changed: the envelope's list


def _finish(command: str, as_json: bool, outcome: Outcome) -> int:
    if as_json:
        for err in outcome.errors:
            print(f"rk: {err.message}", file=sys.stderr)
        output.emit(
            output.envelope(
                command, not outcome.errors, outcome.changed, outcome.result, outcome.errors
            )
        )
        return 1 if outcome.errors else 0
    for line in outcome.lines:
        print(line)
    for note in outcome.notes:
        print(note, file=sys.stderr)
    for err in outcome.errors:
        print(f"rk: [{err.code}] {err.message}", file=sys.stderr)
    return 1 if outcome.errors else 0


def _guard(command: str, as_json: bool, work: Callable[[], Outcome]) -> int:
    """Run `work`; an `RkError` becomes an error document with `--json`, else propagates."""
    try:
        outcome = work()
    except RkError as exc:
        if not as_json:
            raise
        print(f"rk: {exc}", file=sys.stderr)
        output.emit(output.envelope(command, False, [], None, exc.errors))
        return exc.exit_code
    return _finish(command, as_json, outcome)


def _no_file(loaded: Loaded, extra: dict[str, Any]) -> Outcome:
    result = {**_base_result(loaded), **extra}
    return Outcome(result, [f"no task file ({loaded.config.file})"])


def _failed(loaded: Loaded) -> Outcome:
    warnings = [w.as_dict() for w in _warnings(loaded)]
    result = {**_base_result(loaded), "warnings": warnings}
    return Outcome(result, errors=list(loaded.errors))


def _snap(loaded: Loaded, offline: bool, only: set[str] | None = None) -> tuple[Snapshot, TaskFile]:
    file = loaded.file
    github = default_github(loaded.root, offline)
    snap = snapshot(loaded.root, file, github, only)
    lines = blame(loaded.root, loaded.config.file)
    snap = replace(snap, touched=touched_dates(lines), status_commits=status_commits(lines))
    return snap, file


def _derived_warnings(loaded: Loaded, snap: Snapshot, today: date | None = None) -> list[Warn]:
    """The warnings git and GitHub give: shipped but not marked done, stale, idle, or prunable."""
    # What a status commit must be in to have shipped: the latest tag, or, in a repo that cuts no
    # releases (live), the branch merges land on. Looked up once, and only if a task needs it.
    ref: list[str | None] = []
    on_branch = "" if loaded.releases else loaded.default_base

    def released(task_id: str) -> bool:
        sha = snap.status_commits.get(task_id)
        if sha is None:
            return False
        if not ref:
            ref.append(merged_ref(loaded.root, on_branch) if on_branch else latest_tag(loaded.root))
        return ref[0] is not None and _released(loaded.root, sha, ref[0])

    today = today or datetime.now(UTC).date()
    stale = stale_warnings(snap, loaded.config, today, released, on_branch)
    return [*shipped_warnings(snap), *stale]


def _prs_fields(snap: Snapshot) -> dict[str, Any]:
    return {"prs_known": snap.prs_known, "note": snap.note}


def check_merged(loaded: Loaded, offline: bool) -> Outcome:
    """`rk tasks check --merged`: the open tasks whose PR is merged. Reads only; writes nothing."""
    snap, file = _snap(loaded, offline)
    merged = [{"id": t.id, "pr": pr.number, "branch": pr.head_ref} for t, pr in shipped_prs(snap)]
    result = {
        **_base_result(loaded),
        "tasks": len(file.tasks),
        "phases": len(file.phases),
        **_prs_fields(snap),
        "merged": merged,
    }
    lines = [
        f"{m['id']}  PR #{m['pr']}  {m['branch']}  (merged, still open in {loaded.config.file})"
        for m in merged
    ] or ["no open task has a merged PR"]
    return Outcome(result, lines, notes=[snap.note] if snap.note else [])


def check(cwd: Path, offline: bool = False, merged: bool = False) -> Outcome:
    loaded = load(cwd)
    if loaded.errors:
        return _failed(loaded)
    if not loaded.present:
        return _no_file(loaded, {"tasks": 0, "phases": 0})
    if merged:
        return check_merged(loaded, offline)
    snap, file = _snap(loaded, offline)
    derived = [*_derived_warnings(loaded, snap), *release_warnings(loaded, file)]
    warnings = _warnings(loaded, derived)
    result = {
        **_base_result(loaded),
        "tasks": len(file.tasks),
        "phases": len(file.phases),
        "warnings": [w.as_dict() for w in warnings],
    }
    lines = [f"{loaded.config.file}: {len(file.tasks)} tasks in {len(file.phases)} phases, ok"]
    notes = [f"warning [{w.code}] {w.message}" for w in warnings]
    errors: list[Problem] = []
    if loaded.config.render:
        try:
            plan = plan_render(loaded)
        except RkError as exc:
            errors = exc.errors
        else:
            if not plan.in_sync:
                errors = [render_problem(plan)]
                notes.append(plan.diff().rstrip("\n"))
    return Outcome(result, lines, notes=notes, errors=errors)


def _matches(
    task: Task, state: str, status: str | None, owner: str | None, phase: str | None
) -> bool:
    return (
        (status is None or status in (task.status, state))
        and (owner is None or owner_matches(task.owner, owner))
        and (phase is None or task.phase == phase)
    )


def listing(
    cwd: Path,
    offline: bool = False,
    status: str | None = None,
    owner: str | None = None,
    phase: str | None = None,
    ready: bool = False,
) -> Outcome:
    loaded = load(cwd)
    if loaded.errors:
        return _failed(loaded)
    if not loaded.present:
        return _no_file(loaded, {"prs_known": False, "note": "", "tasks": []})
    phases = loaded.file.phases
    if phase is not None and phase not in phases:
        known = ", ".join(phases) or "none"
        error = Problem("unknown_phase", f"--phase {phase!r}: not a defined phase ({known})")
        return Outcome(None, errors=[error])
    snap, file = _snap(loaded, offline)
    shown = [
        t
        for t in file.tasks
        if _matches(t, snap.states[t.id], status, owner, phase)
        and (not ready or snap.states[t.id] == "ready")
    ]
    warnings = _warnings(loaded, _derived_warnings(loaded, snap))
    result = {
        **_base_result(loaded),
        **_prs_fields(snap),
        "tasks": [task_dict(t, snap) for t in shown],
        "warnings": [w.as_dict() for w in warnings],
    }
    lines = [_row(t, snap) for t in shown] or ["no matching tasks"]
    notes = [snap.note] if snap.note else []
    return Outcome(result, lines, notes=notes)


def show(cwd: Path, task_id: str, offline: bool = False) -> Outcome:
    loaded = load(cwd)
    if loaded.errors:
        return _failed(loaded)
    if not loaded.present:
        return _no_file(loaded, {"prs_known": False, "note": "", "task": None, "dependencies": []})
    by_id = loaded.file.by_id()
    task = by_id.get(task_id)
    if task is None:
        error = Problem("unknown_task", f"no task has the id {task_id!r} in {loaded.config.file}")
        return Outcome(None, errors=[error])
    snap, file = _snap(loaded, offline, only={task.id, *task.depends_on})
    warnings = [
        w for w in _warnings(loaded, _derived_warnings(loaded, snap)) if w.task in (None, task.id)
    ]
    deps = [
        {"id": d, "title": by_id[d].title, "status": by_id[d].status, "state": snap.states[d]}
        for d in task.depends_on
    ]
    result = {
        **_base_result(loaded),
        **_prs_fields(snap),
        "task": task_dict(task, snap),
        "dependencies": deps,
        "warnings": [w.as_dict() for w in warnings],
    }
    claim = snap.claims.get(task.id, Claim())
    lines = [
        f"{task.id}: {task.title}",
        f"  state: {snap.states[task.id]}{_flag(claim)}  status: {task.status}  owner: {task.owner}"
        f"  priority: {task.priority}  type: {task.type}  phase: {task.phase or '-'}",
        f"  branch: {task.branch}",
    ]
    if task.blocked_reason:
        lines.append(f"  blocked: {task.blocked_reason}")
    for dep in deps:
        lines.append(f"  depends on {dep['id']} ({dep['state']}): {dep['title']}")
    if task.summary.strip():
        lines += ["", task.summary.strip()]
    if task.acceptance:
        lines += ["", "Acceptance:", *(f"  - {a}" for a in task.acceptance)]
    notes = [snap.note] if snap.note else []
    return Outcome(result, lines, notes=notes)


def next_task(cwd: Path, owner: str = "lead", offline: bool = False) -> Outcome:
    loaded = load(cwd)
    if loaded.errors:
        return _failed(loaded)
    if not loaded.present:
        extra = {
            "prs_known": False,
            "note": "",
            "task": None,
            "branch": None,
            "start_command": None,
        }
        return _no_file(loaded, extra)
    snap, _ = _snap(loaded, offline)
    task = pick_next(snap, owner)
    warnings = _warnings(loaded, _derived_warnings(loaded, snap))
    result: dict[str, Any] = {
        **_base_result(loaded),
        **_prs_fields(snap),
        "task": task_dict(task, snap) if task else None,
        "branch": task.branch if task else None,
        "start_command": f"rk wt start --task {task.id}" if task else None,
        "warnings": [w.as_dict() for w in warnings],
    }
    if task is None:
        return Outcome(result, ["no task is ready"], notes=[snap.note] if snap.note else [])
    lines = [
        f"{task.id}: {task.title}",
        f"  branch: {task.branch}",
        f"  start: rk wt start --task {task.id}",
    ]
    return Outcome(result, lines, notes=[snap.note] if snap.note else [])


def run_render(cwd: Path, as_json: bool, check_only: bool) -> int:
    return _guard("tasks render", as_json, lambda: render(cwd, check_only))


def run_pre_commit(cwd: Path, as_json: bool = False) -> int:
    """`rk check pre-commit`, as the `pre-commit` hook runs it. Returns the exit code."""
    return _guard("check pre-commit", as_json, lambda: staged_render(cwd))


def run_check(cwd: Path, as_json: bool, offline: bool, merged: bool = False) -> int:
    return _guard("tasks check", as_json, lambda: check(cwd, offline, merged))


def run_list(
    cwd: Path,
    as_json: bool,
    offline: bool,
    status: str | None,
    owner: str | None,
    phase: str | None,
    ready: bool,
) -> int:
    return _guard("tasks list", as_json, lambda: listing(cwd, offline, status, owner, phase, ready))


def run_show(cwd: Path, task_id: str, as_json: bool, offline: bool) -> int:
    return _guard("tasks show", as_json, lambda: show(cwd, task_id, offline))


def run_next(cwd: Path, owner: str, as_json: bool, offline: bool) -> int:
    return _guard("tasks next", as_json, lambda: next_task(cwd, owner, offline))
