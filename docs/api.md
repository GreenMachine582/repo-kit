[← Back to README](../README.md)

# 🔌 The rk API

What a tool (such as Mission Control) can rely on when it drives `rk`: one JSON envelope, stable error codes and a fixed
exit-code contract. Nothing needs scraping from text.

> **Frozen for 1.0.** From 1.0 this page is the contract: the envelope, the `result` schemas, the error codes, the
> exit codes and the commands that take `--json` change only as [Deprecation](#deprecation) says. Until then, changes
> stay additive (see [Stability](#stability)), with any break named in a `BREAKING CHANGE:` commit footer.

## Which commands

`--json` prints one `rk/1` document on stdout and nothing else. Progress text, and the output of `[worktree].setup` and
`check` commands, goes to stderr. The `Changed:` list is the document's `changed`.

| Command | `result` schema |
|---|---|
| `rk wt start --json` | [wt-start.json](../src/repo_kit/schemas/wt-start.json) |
| `rk wt sync --json` | [wt-sync.json](../src/repo_kit/schemas/wt-sync.json) |
| `rk wt publish --json` | [wt-publish.json](../src/repo_kit/schemas/wt-publish.json) |
| `rk wt done --json` | [wt-done.json](../src/repo_kit/schemas/wt-done.json) |
| `rk wt list --json` | [wt-list.json](../src/repo_kit/schemas/wt-list.json) |
| `rk fleet list --json` | [fleet-list.json](../src/repo_kit/schemas/fleet-list.json) |
| `rk tasks check [--merged] --json` | [tasks-check.json](../src/repo_kit/schemas/tasks-check.json) |
| `rk tasks list --json` | [tasks-list.json](../src/repo_kit/schemas/tasks-list.json) |
| `rk tasks show <id> --json` | [tasks-show.json](../src/repo_kit/schemas/tasks-show.json) |
| `rk tasks next --json` | [tasks-next.json](../src/repo_kit/schemas/tasks-next.json) |
| `rk tasks render [--check] --json` | [tasks-render.json](../src/repo_kit/schemas/tasks-render.json) |
| `rk fleet doctor\|sync --check\|upgrade [--apply] --json` | [fleet-run.json](../src/repo_kit/schemas/fleet-run.json) |
| `rk doctor --json` | [doctor.json](../src/repo_kit/schemas/doctor.json) |
| `rk status --json` | [status.json](../src/repo_kit/schemas/status.json) |
| `rk sync --check --json` | [sync-check.json](../src/repo_kit/schemas/sync-check.json) |
| `rk github diff --json` | [github-diff.json](../src/repo_kit/schemas/github-diff.json) |
| `rk branches prune [--apply] --json` | [branches-prune.json](../src/repo_kit/schemas/branches-prune.json) |
| `rk check commits <range> --json` | [check-commits.json](../src/repo_kit/schemas/check-commits.json) |
| `rk check commit-msg <file> --json` | [check-commit-msg.json](../src/repo_kit/schemas/check-commit-msg.json) |
| `rk check pr-title <title> --json` | [check-pr-title.json](../src/repo_kit/schemas/check-pr-title.json) |
| `rk check pre-commit --json` | [check-pre-commit.json](../src/repo_kit/schemas/check-pre-commit.json) |
| `rk new <name> --starter <kind> --json` | [new.json](../src/repo_kit/schemas/new.json) |
| `rk memory show --json` | [memory-show.json](../src/repo_kit/schemas/memory-show.json) |
| `rk memory check --json` | [memory-check.json](../src/repo_kit/schemas/memory-check.json) |
| `rk commit (--message-file F \| --message -) [--path P ...] --json` | [commit.json](../src/repo_kit/schemas/commit.json) |

`wt start`'s `result` has `branch`, `task` (the id when started with `--task`, else null), `path`, `base` and
`start_point`, plus `existed` (true when `--if-missing` returned
a worktree that was already there), `setup` (`ran`, `skipped` or `already_done`) and `setup_left`
(`{"changed": [...], "ignored": [...]}`: files setup left that would make `wt sync` or `wt done` refuse; both empty
when the tree is clean).

`rk commit` is how a tool commits: the message is data, never a shell argument. Pass it as a file (`--message-file`) or
on stdin (`--message -`). It is checked with the commit rule in `checks.py` before anything is staged, and refused
with one `commit_msg_invalid` error per reason. Each `--path` is then staged as a literal pathspec, relative to the
current folder (`*` is a character, not a pattern). With nothing staged it refuses with `nothing_staged`, and the
message lists the changed files. The commit is `git commit -F` with `--cleanup=verbatim`, so the message is stored
byte for byte: `$(...)`, backticks, quotes, `%PATH%`, CRLF or LF. The repo's hooks still run. During a merge the
header check is skipped, as the `commit-msg` hook skips it. `result` has the new commit's `sha` (all 40 characters),
`subject`, `branch` (null when detached) and the committed `files`. It never pushes and never rebases. It takes no
write lock: Git's index lock keeps two commits apart, and the repo lock would make a commit wait behind another
worktree's `wt sync`.

Every `rk tasks` command reads, except `render`, which writes only the tasks block of the `[tasks].render` file (under
the write lock, with its `Changed:` list as `changed`; `--check` writes nothing). Unattended mode changes nothing for
any of them. Each puts validation
problems in `errors[]`, and warnings in `result.warnings[]` (`code` and `message`, with no `override`). A task file
with errors makes every `rk tasks` command exit 1 with `ok` false, and its `result` is only `file`, `present` and the
warnings. A bad argument (`unknown_task`, or an unknown `--phase`) exits 1 with `result` null. See
[tasks.md](tasks.md).

`rk doctor --json` and `rk status --json` used to print their own `schema_version: 1` documents. They now print the
`rk/1` envelope: `ok` and the checks moved under `result`, and `error` became `errors[]`. This is a breaking change
for anything that parsed the old shape.

The check commands (`doctor`, `sync --check`, `github diff`, `check *`), `branches prune` and `fleet doctor|sync|upgrade` put what they found in
`result` and exit 1 with `ok` false when it is a failure, with one entry in `errors` per finding: the `result` is
still there, so a caller can read the details. `sync --json` needs `--check`, and `github apply` has no `--json`: it
asks first.

## The envelope

```json
{
  "schema": "rk/1",
  "command": "wt done",
  "ok": false,
  "changed": [],
  "result": null,
  "errors": [
    {"code": "unpushed", "message": "1 unpushed commit(s) (--delete-unpushed loses them): ...", "override": "--delete-unpushed"}
  ]
}
```

| Key | Meaning |
|---|---|
| `schema` | Always `rk/1` |
| `command` | The command, such as `wt start` |
| `ok` | `true` if the command did what was asked |
| `changed` | What it changed, in order, even when it then failed |
| `result` | The command's result object, or `null` on a failure |
| `errors` | Empty when `ok`. Each has a stable `code`, a `message` for people, and `override`: the flag that would allow the refused thing, or `null` |

The schemas ([envelope.json](../src/repo_kit/schemas/envelope.json) and the table above) are draft 2020-12 and ship in
the wheel under `repo_kit/schemas`. `rk wt done` collects every reason it refuses, so `errors` can hold several.
Overrides are for a person to choose: rk's own skills and tools never pass them unasked.

## Exit codes

| Code | Meaning |
|---|---|
| 0 | Done (`ok` is true) |
| 1 | rk refused or the command failed: see `errors` |
| 2 | Usage error (bad arguments), before anything ran |
| 3 | The environment is the problem: `git`, `gh` or Git Bash is missing, or the remote can't be reached |

The same codes apply without `--json`, where the message goes to stderr.

## Error codes

| Code | Raised by | Override |
|---|---|---|
| `invalid_branch`, `invalid_link` | `wt start` | |
| `branch_exists`, `path_exists` | `wt start` | |
| `base_mismatch` | `wt start --if-missing` | |
| `base_missing` | `wt start`, `wt sync`, `wt publish` | |
| `link_missing` | `wt start --link` | |
| `setup_failed`, `check_failed` | `wt start`, `wt sync`, `wt publish` | |
| `not_on_branch`, `no_worktree` | `wt sync`, `wt publish`, `wt done` | |
| `dirty_worktree` | `wt sync`, `wt publish`; `wt done` | `--discard-changes` (`wt done` only) |
| `merge_conflict`, `branch_finished` | `wt sync`, `wt publish` | |
| `push_rejected` | `wt sync` | |
| `no_token` | `wt publish` (exit 3), when `GH_TOKEN` is unset: nothing was merged | |
| `blob_too_large` | `wt publish`, when a new file is over 40 MiB: nothing was written | |
| `tree_mismatch` | `wt publish`, when GitHub's tree or blob isn't the local one: origin's branch wasn't moved | |
| `publish_rejected` | `wt publish`, when origin's branch moved meanwhile: run it again | |
| `main_checkout`, `outside_worktree_root`, `inside_target` | `wt done` | |
| `unmerged` | `wt done` | `--allow-unmerged` |
| `unpushed` | `wt done` | `--delete-unpushed` |
| `ignored_files`, `env_dir_tracked`, `remove_failed` | `wt done` | |
| `repo_locked` | any write: `wt start\|sync\|publish\|done`, `sync`, `upgrade`, `branches prune --apply`, `fleet upgrade`, `tasks render` | wait longer: `RK_LOCK_TIMEOUT` |
| `bad_lock_timeout` | any write, when `RK_LOCK_TIMEOUT` isn't a number | |
| `unattended_override` | `wt done`, when unattended and `--allow-unmerged`, `--discard-changes` or `--delete-unpushed` is given | |
| `person_only` | `github apply`, `configure`, `bootstrap`, `secrets *`, `fleet configure`, when unattended | |
| `needs_person` | a question rk would ask (`sync --adopt`, the `install` retarget, `fleet upgrade`), when unattended | |
| `bad_unattended` | any command, when `RK_UNATTENDED` isn't `1`, `true`, `yes`, `0`, `false`, `no` or empty | |
| `no_home` | any command that reads the user config, when there is no home directory to expand `~` (set `REPO_KIT_CONFIG` and `worktree_root`) | |
| `foreign_path` | any command that reads the user config, when `worktree_root` is a Windows path on Linux or macOS | |
| `schema_version`, `bad_toml`, `unknown_key`, `bad_type`, `bad_id`, `duplicate_id` | `tasks *`, on the task file |
| `unknown_phase`, `duplicate_phase_order` | `tasks *`, on the task file; `unknown_phase` also for `tasks list --phase` |
| `unknown_dependency`, `self_dependency`, `dependency_cycle` | `tasks *`, on the task file |
| `missing_acceptance`, `blocked_reason`, `bad_path` | `tasks *`, on the task file |
| `task_file_missing` | `tasks *`, when `[tasks].file` names a file that isn't there |
| `unknown_task` | `tasks show`, `wt start --task` |
| `render_no_markers` | `tasks render` and `tasks check`, when the `[tasks].render` file exists without the tasks block (or with broken markers): nothing is written |
| `render_out_of_sync` | `tasks render --check`, `tasks check` and `check pre-commit`, when the `[tasks].render` file differs from the task file |
| `task_not_ready` | `wt start --task`, when the task's derived state isn't `ready` (the message names it) |
| `usage` | `wt start`, from the library, when a branch and a task are both given or neither. On the command line it is a usage error (exit 2) |
| `shipped_not_marked`, `path_missing`, `depends_on_dropped`, `stale_task`, `idle_claim`, `prune_after_release` | `tasks *`, as warnings in `result.warnings`, never in `errors` |
| `prune_after_merge` | `tasks *`, in a `live` repo instead of `prune_after_release`: a done or dropped task whose status commit is on `main`. A warning, like the row above |
| `release_due` | `tasks check` only, as a warning in `result.warnings`. Never in a `live` repo |
| `doctor_failed` | `doctor`, `status`: one per failed check | |
| `out_of_sync`, `not_ref_pinned` | `sync --check` | |
| `github_differs` | `github diff` | |
| `prune_failed` | `branches prune --apply`, when a deletion was refused | |
| `bad_commit_header` | `check commits`, `check commit-msg` | |
| `bad_pr_title` | `check pr-title` | |
| `commit_msg_invalid` | `commit`: one per reason, before anything is staged | |
| `nothing_staged` | `commit`, when no change is staged: the message lists the changed files | |
| `message_unreadable`, `add_failed`, `commit_failed` | `commit`: the message file can't be read, a `--path` can't be staged, or `git commit` (or a hook) failed | |
| `repo_failed` | `fleet doctor`, `fleet sync`, `fleet upgrade`: one per repo whose row is FAIL | |
| `repo_exists`, `dest_not_empty` | `new` | pick another name or folder |
| `uv_missing` | `new` (exit 3) | |
| `memory_unreadable`, `bad_argument` | `memory show`, `memory check`: a memory file isn't UTF-8, or `--repo` isn't `owner/name` | |
| `memory_over_budget` | `memory check`: one per layer whose plugin notes are over its budget | |
| `repo_unusable` | `fleet list` (one per repo that isn't its checkout) | |
| `git_missing`, `gh_missing`, `bash_missing`, `fetch_failed`, `remote_unreachable` | any (exit 3) | |
| `refused` | a refusal that has no code of its own yet | |
| `environment` | an environment problem with no code of its own yet | |

## Write lock

rk's writes to a repo's shared Git state take `<git-common-dir>/rk.lock`, so several agents can run on one repo at once.
A caller that can't get it waits up to `RK_LOCK_TIMEOUT` seconds (default 120; `0` refuses at once), prints
`waiting for <holder>...` to stderr after a second, then fails with `repo_locked` (exit 1). The error names the holder
(command, pid, host, start time). It is safe to retry on that code. Reads (`wt list`, `status`, `doctor`,
`sync --check`, `fleet list|doctor|sync`, `tasks *` except a `tasks render` write) never take the lock. See
[worktrees.md](worktrees.md#running-agents-in-parallel).

## Unattended mode

`rk --unattended ...` or `RK_UNATTENDED=1` (`1`, `true` or `yes` turn it on; empty, `0`, `false` or `no` leave it off;
anything else fails with `bad_unattended`) makes rk never wait on a person. Mission Control sets it for every agent.

- The three `wt done` overrides are rejected before anything runs, with `unattended_override`. The `override` field on
  other errors stays in the JSON, so a caller can tell what a person could allow.
- Commands for a person are refused with `person_only`: `github apply`, `configure`, `bootstrap`, `secrets *` and
  `fleet configure`. `github` and `github diff` still run.
- A question rk would ask fails with `needs_person` instead of a silent "no".
- rk sets `GIT_TERMINAL_PROMPT=0` and `GH_PROMPT_DISABLED=1`, so git and gh children fail fast instead of waiting for a
  credential, and `[worktree]` setup and check commands get no stdin (they read EOF).

With `--json`, a refusal here is an ordinary `rk/1` envelope.

## Stability

Before 1.0, changes inside `rk/1` are additive: new keys, new error codes and new commands, never a renamed or removed
key. A breaking change moves to `rk/2`. Read the keys you need and ignore the rest. Error codes are the thing to branch
on; `message` is for people and can change.

## Deprecation

From 1.0, nothing in this page is removed or changed in meaning without going through these steps. It covers an `rk/1`
field in an envelope or a `result` schema, an error `code`, a command, a flag and an exit code.

1. **Announce.** The change that deprecates it, in a minor release, adds a `deprecations` entry to the release notes
   (a `deprecate:` line in the commit body that release-please carries into the changelog), marks the item here as
   *deprecated in X.Y* with what replaces it, and updates its schema (`"deprecated": true` on a field). The item keeps
   its exact behaviour.
2. **Warn.** A deprecated command or flag also prints `rk: <item> is deprecated since X.Y: use <replacement>` to
   stderr, never stdout, and never changes the exit code. A deprecated field or code has no runtime warning: its
   schema and this page are the notice.
3. **Keep it working.** It keeps working for at least two minor releases after the one that announced it and at least
   90 days, whichever is longer. A replacement is available from the announcing release, so callers can move before
   anything is removed.
4. **Remove.** Removal is a breaking change: a major release, with `rk/2` for the envelope, and a `BREAKING CHANGE:`
   footer naming the item.

What is not covered: the human text on stdout and stderr, `message` in `errors`, and the order of `errors` and
`changed` entries beyond what this page states. Adding a field, a code, a command or a flag is not a deprecation: it
is allowed in any minor release, so callers must ignore what they don't know. A security fix may remove or change an
item sooner, and says so in the release notes.
