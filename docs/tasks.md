[← Back to README](../README.md)

# 📋 Tasks: `tasks.toml` and `rk tasks`

A repo's open work as a file rk validates, so an agent can ask "what is next?" and get one answer, offline, with no
token. `TODO.md` can be a generated view of it (`rk tasks render`), and `rk wt start --task <id>` starts the work.
repo-kit itself runs on this: its `TODO.md` is rendered from its own `tasks.toml`.

## Why a file, not Issues

The file is versioned with the code, reviewed in PRs, and read with no network, no token and no rate limit. It fits
rk's rules: standard library only (`tomllib`), and unknown keys are errors. An issue is an optional *link*
(`issue = 123`), for a bug reported from outside. rk never writes the task file: people, or the lead session, edit it.
Workers don't edit it either, so parallel branches never conflict over it. The lead marks tasks `done` after merges
([Lifecycle](#lifecycle)).

## Where it lives

`tasks.toml` at the repo root, or the path in `[tasks].file` ([configuration.md](configuration.md#tasks)).

- No `[tasks]` table and no file: every `rk tasks` command says "no task file" and exits 0.
- A `[tasks]` table that points at a missing file is an error (`task_file_missing`).
- `[tasks].render` names the one file `rk tasks render` writes (a plain relative path, never the task file,
  `CHANGELOG.md` or `.repo-kit.toml`). The default `""` renders nothing. See [Rendering](#rendering).

## Format

```toml
schema = 1

# Optional, ordered groups. Order decides which task comes next before priority does.
[phases.p2]
title = "Pilot on photo-ledger"
order = 2
summary = "Markdown prose, shown under the heading."
done_when = "every check below holds."     # rendered as "Done when <text>"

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
| `phases.<key>` | table | | The key is a slug (1 to 40 characters of `a-z`, `0-9`, `-`). `title` (str) and `order` (int, unique) are required; `summary` (str, Markdown, rendered under the heading), `done_when` (str, the text that follows "Done when ") and `parked` (bool) are optional |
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
| `shipped` | `open` in the file, but a PR for that branch is merged. `rk tasks check` warns to mark it done, and `rk tasks check --merged` lists them. A task is found by the branch `wt start --task` makes (`<type>/<id>`) or a branch whose `rkTask` config names it; a PR from any other hand-named branch isn't matched |
| `ready` | `open`, every `depends_on` is `done` or `dropped`, not in a parked phase, and no claim above |
| `waiting` | `open`, and some dependency isn't `done` or `dropped` |
| `parked` | `open` and ready otherwise, but its phase is `parked` |
| `blocked`, `done`, `dropped` | As stored |

A claim beats waiting: a branch that exists is in progress whatever its dependencies say. An open PR beats a merged
one, and a merged PR beats a bare branch.

PR-based states need GitHub. With no GitHub origin, no network, a lookup failure, or `--offline`, rk reads git only:
`list` shows a `?` after the state, and `--json` sets `pr_known` false on each open task and `prs_known` false overall,
with a `note`. A merged PR can't be seen then, so a shipped task shows as `ready`.

## Lifecycle

The same for every repo on rk, so a lead session behaves the same in each:

1. **Add:** the lead adds a task (or a person does), in its phase, with its acceptance lines.
2. **Work:** a worker starts it with `rk wt start --task <id>` and ships one PR. Workers never edit the task file.
3. **Mark:** once the PR merges, the lead sets `status = "done"` (or `"dropped"` for work abandoned), edits any later
   task the result changes, and runs `rk tasks render`. `shipped_not_marked` points at merged tasks still open.
4. **Prune:** after a release is cut, the lead removes the `done` and `dropped` tasks that release shipped, and any
   phase left empty. A task another one still `depends_on` stays until that one goes too. `prune_after_release`
   points at the rest. The CHANGELOG, the merged PRs and git history keep the record. A `live` repo cuts no
   releases: a task is pruned once it's marked done on `main` (`prune_after_merge`), and the merged PRs and `main`'s
   history keep the record.

Done tasks stay in the file until the release, so `depends_on` keeps resolving and the release PR shows what it
ships. Between releases the rendered view already holds open work only.

**Release tasks** put releases in the plan. Each is `type = "chore"` and `owner = "you"`, sits in the phase it
closes, and `depends_on` the tasks it ships. `rk tasks next` never hands it to a lead, and it becomes `ready` exactly
when its batch is done, so `rk tasks list --owner you --ready` shows when to cut it.

**When to add one** isn't a judgement call. `rk tasks check` warns `release_due` once the `feat` and `fix` commits
since the latest tag reach `[tasks].release_every` (default 5, `0` turns it off).

- It counts non-merge commits from `HEAD` back to the tag (`git describe --tags`), or from the first commit if there's
  no tag. It reads each type with the same parser as `rk check commits`.
- When it fires, the lead adds a release task: a `chore` for `you`, in the current phase, whose `depends_on` lists the
  tasks it will ship.
- While such a task is open, the warning stays quiet, so it fires once a cycle.
- Like the other warnings, it never fails `rk tasks check` or CI. In CI's shallow checkout there's no tag to count
  from, so it stays quiet there.
- A `live` repo never gets it: nothing is released there, and `release_every` isn't a key it may set.

## Staleness

Dates aren't stored in the task file: rk reads them from git on every run, so they can't drift or be forgotten.

| Date | From | `--json` |
|---|---|---|
| When a task was last edited | The newest commit, by `git blame`, among the task's lines: from its `[[tasks]]` to the next task or phase, comments and blank lines left out. An uncommitted edit counts as today | `touched` |
| When its branch last moved | The newest of the branch's tip commit (local and on `origin`) and the local branch's last ref update, so a branch made today on an old commit isn't idle | `claim.last_commit` |

Two warnings use them, each with a `[tasks]` setting ([configuration.md](configuration.md#tasks)); `0` turns one off:

- `stale_task`: an open (`ready` or `waiting`) or `blocked` task not edited for `stale_days` (default 90). Touch it,
  park it or drop it. Tasks in a parked phase are expected to wait, and never warn.
- `idle_claim`: an `in_progress` task whose branch hasn't moved for `idle_claim_days` (default 14).

`prune_after_release` is the third: a `done` or `dropped` task whose `status` line was committed before the latest
tag reachable from `HEAD` (`git describe --tags`), and that no open or blocked task depends on. With no tags it never
fires.

In a `live` repo, which cuts no releases (a hand tag changes nothing here), `prune_after_merge` takes its place: the same task, once its `status` commit is
on `main` (`origin/main` as last fetched, else the local `main`; nothing is fetched). A task marked done on a branch
whose PR hasn't merged doesn't warn yet. The two codes never change meaning, so a reader of `--json` can tell them
apart.

All three are warnings: they never fail `rk tasks check` or CI. In a shallow clone, as in CI, `git blame` dates the
oldest lines to the clone's boundary commit, so the worst case is a missing warning, never a false one.

## Commands

Each takes `--json` (one `rk/1` envelope, see [api.md](api.md)). All are read-only except `render`, and all but
`render` take `--offline`.

| Command | Does |
|---|---|
| `rk tasks check --merged` | Instead of validating, lists the open tasks whose PR has merged (id, PR number, head branch), as `result.merged` with `--json`. Writes nothing and never fails for it: offline, or an origin that isn't on GitHub, it prints a note and lists nothing. The lead still marks them done |
| `rk tasks check` | Validates the file and reports every problem at once, then warns about `shipped` tasks and checks that the `render` file is in sync. Exit 1 on any error |
| `rk tasks list [--status S] [--owner O] [--phase P] [--ready]` | Every task with its derived state. `--status` matches the stored status or the derived state |
| `rk tasks show <id>` | One task, its dependencies and its derived state |
| `rk tasks next [--owner lead]` | The one ready task to take, or exit 0 with a null task when none is ready |
| `rk tasks render [--check]` | Writes the tasks block of the `[tasks].render` file. `--check` writes nothing |
| `rk wt start --task <id>` | Starts the task on its own branch ([below](#starting-a-task)) |

`--owner lead` means `lead` or `any`; `you` and `any` match exactly. `next` defaults to `lead`, so `you` tasks are
never returned by default: `rk tasks list --owner you --ready` is the list of what waits on the owner.

### How `next` picks

1. Candidates: derived state `ready`, and the owner matches.
2. Sort by phase `order`, then `priority`, then position in the file. A task with no phase comes after every phased
   task. Ties keep file order. Parked phases never reach this step.
3. Return the first, with its branch name and the command to start it: `rk wt start --task <id>`.

## Rendering

`rk tasks render` keeps a generated view of the open work in the file named by `[tasks].render`, such as `TODO.md`, so
people still read Markdown and it can never drift from `tasks.toml`.

```toml
[tasks]
render = "TODO.md"
```

It writes **only a block**, between `<!-- >>> repo-kit: tasks -->` and `<!-- <<< repo-kit: tasks -->` (the markers
`rk sync` uses for blocks). Whatever is outside them, such as an intro or a "Decided" list, stays hand-written.

- **No file yet:** rk creates it, holding only the block.
- **A file with no markers, or broken ones:** rk refuses with `render_no_markers` and writes nothing. Add the two marker
  lines where the tasks should go, then run it again. rk never overwrites a file it has no block in.
- **The block holds**, in phase `order`: each phase's `## <title>`, its `summary`, "Done when <done_when>", and its open
  and blocked tasks in file order as `- [ ] **(owner)** title`. A blocked task adds ` (blocked: <reason>)`, or
  `waiting on <ids>` when it only has `depends_on`; a task with an `issue` ends with `#<issue>`. Tasks with no phase
  follow under `## Other`. A parked phase is a plain bulleted list, with no checkboxes.
- **Left out:** `done` and `dropped` tasks, and phases with no open or blocked task, since the file holds open work
  only. A task's `summary` and `acceptance` stay in `tasks.toml`.
- **A write** takes the repo's write lock, backs up the file it replaces in the Git dir, keeps its line endings, and
  ends with a `Changed:` list. Running it again changes nothing.
- **`--check`** writes nothing. It prints a unified diff and fails with `render_out_of_sync` when the file differs.
  `rk tasks check` reports the same, so a PR that edits `tasks.toml` and forgets to render fails.
- **At commit time**, the `pre-commit` hook from `rk install --hooks` catches the same thing before it's pushed. It
  compares the staged task file with the staged render file, and refuses with `render_out_of_sync`, naming
  `rk tasks render` and the `git add` to follow it ([checks-and-release.md](checks-and-release.md#the-hooks)).

`rk install` seeds a first `tasks.toml` (one placeholder task, and a header that states the lifecycle) and the
`TODO.md` block when the repo has none ([adoption.md](adoption.md#install-step-by-step)).

Workers leave `tasks.toml` and the rendered file alone. The lead edits `tasks.toml` after merges and runs
`rk tasks render` ([Lifecycle](#lifecycle)).

## Starting a task

`rk wt start --task <id>` replaces the branch argument (the two can't be combined: that is a usage error, exit 2).

1. Under the repo lock, after the fetch, rk reads the task file **as it is on `origin/<base>`** with `git show`, where
   `<base>` is `--from` or the profile's default. A stale main checkout can't decide. A file that isn't there is
   `task_file_missing`, an invalid one fails with its own errors, and an unknown id is `unknown_task`.
2. The branch is `<type>/<id>`. The task must be `ready`, or rk refuses with `task_not_ready` and creates nothing, and
   the message says why (waiting on, parked, blocked, already in progress, shipped, done). A dependency that still waits in the file but whose PR has merged is named with its PR number, and the message points to `rk tasks check --merged`: it doesn't make the task ready, because the lead marks it done first.
3. The worktree is made as for any `wt start`, and rk records `branch.<name>.rkTask = <id>`.
   `rk tasks` and the PR skills use that to tie a branch back to its task.

**Retries:** the claim on a task is its own branch, so a retry after a crash finds the task `in_progress`. With
`--if-missing`, when the existing worktree is rk's own worktree for `<type>/<id>`, rk reuses it instead, and repairs
`rkTask` if it is missing. Any other claim (a bare branch, someone's PR) still refuses with `task_not_ready`.

The JSON result has a `task` field: the id, or null for a plain branch. `--task` isn't an unattended override: it only
selects what to start. Claims are per machine: two sessions on one machine can't take the same task, but across
machines the branch is only a claim once pushed.

## The `tasks` CI job

`pr-checks` has a `tasks` job that runs `rk tasks check --offline`, then `rk tasks render --check`, on the PR merged into
its base. With no task file it prints "no task file" and passes, so callers need no new input and consumer files don't
change. A `shipped` warning doesn't fail it. The ruleset requires `pr-checks / tasks` only when `.repo-kit.toml` has a
`[tasks]` table ([rulesets.md](rulesets.md)); after adding one, run `rk github apply`.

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
| `unknown_task` | `rk tasks show` or `rk wt start --task` for an id the file doesn't have |
| `render_no_markers` | `rk tasks render` (or `check`) for a `[tasks].render` file with no tasks block, or broken markers |
| `render_out_of_sync` | `rk tasks render --check` or `rk tasks check`, when the `[tasks].render` file differs from the task file |
| `task_not_ready` | `rk wt start --task` for a task that isn't `ready` |

Warnings (never fail a command): `shipped_not_marked`, `path_missing`, `depends_on_dropped`, and from git
([Staleness](#staleness)) `stale_task`, `idle_claim` and `prune_after_release`, and `release_due` from
`rk tasks check` ([Lifecycle](#lifecycle)). In `--json` they are in
`result.warnings`, as `code` and `message`.
