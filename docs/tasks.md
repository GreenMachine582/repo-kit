[← Back to README](../README.md)

# 📋 Tasks: `tasks.toml` and `rk tasks`

A repo's open work as a file rk validates, so an agent can ask "what is next?" and get one answer, offline, with no
token. This page covers what has shipped (part 1). `rk tasks render`, the `pr-checks` `tasks` job, `wt start --task`
and converting repo-kit's own `TODO.md` are **coming in part 2**.

## Why a file, not Issues

The file is versioned with the code, reviewed in PRs, and read with no network, no token and no rate limit. It fits
rk's rules: standard library only (`tomllib`), and unknown keys are errors. An issue is an optional *link*
(`issue = 123`), for a bug reported from outside. rk never writes the task file: people, or the lead session, edit it.
Workers don't edit it either, so parallel branches never conflict over it. The lead marks tasks `done` after merges.

## Where it lives

`tasks.toml` at the repo root, or the path in `[tasks].file` ([configuration.md](configuration.md#tasks)).

- No `[tasks]` table and no file: every `rk tasks` command says "no task file" and exits 0.
- A `[tasks]` table that points at a missing file is an error (`task_file_missing`).
- `[tasks].render` is validated (a plain relative path, never the task file, `CHANGELOG.md` or `.repo-kit.toml`) but
  **not written yet**: part 2 adds `rk tasks render`.

## Format

```toml
schema = 1

# Optional, ordered groups. Order decides which task comes next before priority does.
[phases.p2]
title = "Pilot on photo-ledger"
order = 2
done_when = "Every check below holds."

[phases.future]
title = "Future"
order = 99
parked = true                       # tasks here are never picked by `next`

[[tasks]]
id = "json-envelope"                # stable slug; becomes the branch name
title = "--json envelope on wt and fleet commands"
type = "feat"                       # a Conventional Commits type: the branch prefix
phase = "p2"
owner = "lead"                      # "lead" (a Claude session can do it) | "you" (the owner only) | "any"
priority = 2                        # 1 (highest) .. 4; default 3
status = "open"                     # "open" | "blocked" | "done" | "dropped"; default "open"
size = "m"                          # "s" | "m" | "l"; optional
depends_on = ["unattended-mode"]
issue = 0                           # optional GitHub issue number; 0 or absent = none
paths = ["src/repo_kit/cli.py"]     # optional hint: where the work is
summary = """
Markdown, as long as it needs to be.
"""
acceptance = [                      # done-when; required for open tasks owned by lead or any
  "wt start|sync|done|list and fleet list accept --json",
]
  [tasks.meta]                      # free-form, never read by rk; passed through in --json
  budget_pct = 15
```

| Key | Type | Required | Rule |
|---|---|---|---|
| `schema` | int | yes | Must be `1`. A newer schema makes rk refuse with "upgrade rk" |
| `phases.<key>` | table | | The key is a slug (1 to 40 characters of `a-z`, `0-9`, `-`). `title` (str) and `order` (int, unique) are required; `done_when` (str) and `parked` (bool) are optional |
| `tasks[].id` | str | yes | `^[a-z0-9][a-z0-9-]{1,38}[a-z0-9]$` (3 to 40 characters), unique in the file |
| `title` | str | yes | 1 to 72 characters, one line, no trailing `.` |
| `type` | str | yes | One of the Conventional Commits types (`checks.TYPES`). `<type>/<id>` must be a valid branch name |
| `phase` | str | | Must name a defined phase |
| `owner` | str | | `lead`, `you` or `any`; default `any` |
| `priority` | int | | 1 to 4; default 3 |
| `status` | str | | `open`, `blocked`, `done` or `dropped`; default `open` |
| `blocked_reason` | str | | Required when `status = "blocked"` and `depends_on` is empty; not allowed otherwise |
| `size` | str | | `s`, `m` or `l` |
| `depends_on` | list of str | | Each an existing id, not the task itself, with no cycles |
| `issue` | int | | 0 or more |
| `paths` | list of str | | Plain relative paths (the rule `[worktree].env_dirs` uses: no `..`, absolute path or pattern). A path that doesn't exist is a warning |
| `summary` | str | | Markdown |
| `acceptance` | list of str | | Non-empty when `status = "open"` and `owner` is `lead` or `any` |
| `meta` | table | | Anything. rk doesn't look inside it, and passes it through in `--json` |

Any other key, at any level outside `meta`, is an error, as in `.repo-kit.toml`.

## Derived state

rk never stores what is happening. It works it out from git and GitHub on every run, the same "reconcile, don't
replay" rule as `update-prs`. A task's branch is `<type>/<id>`; a local branch with `branch.<name>.rkTask` set to the
task's id counts as well.

| State | When |
|---|---|
| `in_progress` | `open`, and a local or `origin` branch for it exists, or an open PR has that head |
| `shipped` | `open` in the file, but a PR for that branch is merged. `rk tasks check` warns to mark it done |
| `ready` | `open`, every `depends_on` is `done` or `dropped`, not in a parked phase, and no claim above |
| `waiting` | `open`, and some dependency isn't `done` or `dropped` |
| `parked` | `open` and ready otherwise, but its phase is `parked` |
| `blocked`, `done`, `dropped` | As stored |

A claim beats waiting: a branch that exists is in progress whatever its dependencies say. An open PR beats a merged
one, and a merged PR beats a bare branch.

PR-based states need GitHub. With no GitHub origin, no network, a lookup failure, or `--offline`, rk reads git only:
`list` shows a `?` after the state, and `--json` sets `pr_known` false on each open task and `prs_known` false overall,
with a `note`. A merged PR can't be seen then, so a shipped task shows as `ready`.

## Commands

All read-only. Each takes `--json` (one `rk/1` envelope, see [api.md](api.md)) and `--offline`.

| Command | Does |
|---|---|
| `rk tasks check` | Validates the file and reports every problem at once, then warns about `shipped` tasks. Exit 1 on any error |
| `rk tasks list [--status S] [--owner O] [--phase P] [--ready]` | Every task with its derived state. `--status` matches the stored status or the derived state |
| `rk tasks show <id>` | One task, its dependencies and its derived state |
| `rk tasks next [--owner lead]` | The one ready task to take, or exit 0 with a null task when none is ready |

`--owner lead` means `lead` or `any`; `you` and `any` match exactly. `next` defaults to `lead`, so `you` tasks are
never returned by default: `rk tasks list --owner you --ready` is the list of what waits on the owner.

### How `next` picks

1. Candidates: derived state `ready`, and the owner matches.
2. Sort by phase `order`, then `priority`, then position in the file. A task with no phase comes after every phased
   task. Ties keep file order. Parked phases never reach this step.
3. Return the first, with its branch name and the command to start it. Until part 2 adds `wt start --task`, that is
   `rk wt start <type>/<id>`.

## Errors and warnings

Every error carries its code and its key path, such as `tasks.toml: tasks[3].depends_on[0]: no task has the id 'x'`.
Codes are stable and listed in [api.md](api.md#error-codes).

| Code | Raised when |
|---|---|
| `schema_version` | `schema` is missing, not `1`, or newer than this rk reads |
| `bad_toml` | The file isn't valid TOML |
| `unknown_key` | A key rk doesn't know, outside `meta` |
| `bad_type` | A value of the wrong type, or outside its allowed values (including a `type` that isn't a Conventional Commits type), or a required field that is missing |
| `bad_id` | An id or phase key that doesn't match its pattern, or a branch name Git refuses |
| `duplicate_id`, `duplicate_phase_order` | An id or phase `order` used twice |
| `unknown_phase` | A task's `phase`, or `list --phase`, names no phase |
| `unknown_dependency`, `self_dependency`, `dependency_cycle` | A bad `depends_on` entry. A cycle is listed, such as `a -> b -> a` |
| `missing_acceptance` | An open `lead` or `any` task with no acceptance lines |
| `blocked_reason` | A blocked task with no dependencies and no reason, or a reason where it isn't allowed |
| `bad_path` | A `paths` entry that isn't a plain relative path |
| `task_file_missing` | `[tasks].file` points at a file that isn't there |
| `unknown_task` | `rk tasks show` for an id the file doesn't have |

Warnings (never fail a command): `shipped_not_marked`, `path_missing`, `depends_on_dropped`. In `--json` they are in
`result.warnings`, as `code` and `message`.

## Coming in part 2

- `rk tasks render [--check]`: write `[tasks].render` (such as `TODO.md`) from the task file, so people still read
  Markdown and it can never drift from the file. It writes that one file and nothing else.
- A `tasks` job in `pr-checks` that runs `rk tasks check` and `rk tasks render --check`.
- `rk wt start --task <id>`: use the task's branch, refuse unless it is ready, and record `branch.<name>.rkTask`.
  With `--if-missing` it reuses the caller's own worktree for that branch, so a retry after a crash still works.
- Converting repo-kit's own `TODO.md` to `tasks.toml`.
