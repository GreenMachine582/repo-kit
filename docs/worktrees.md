[← Back to README](../README.md)

# 🌳 Worktrees

**One branch = one worktree = one Claude session**, each with its own environment, outside OneDrive. The plugin's
skills (`worktree-start`, `worktree-sync`, `worktree-done`) are thin wrappers around these commands, and `next-task` and
`open-pr` (configured by `[plugin]`, see [configuration.md](configuration.md#plugin)) pick up a task and open its PR; `rk wt list`
shows every worktree at a glance.

`start`, `sync`, `publish`, `done` and `list` take `--json`: one `rk/1` document on stdout, with setup and check output sent to
stderr. See [docs/api.md](api.md).

## 📁 Paths

```
<worktree_root>/<owner>-<repo>/<slug>-<hash6>
~/dev/wt/GreenMachine582-photo-ledger/feat-api-v2-1a2b3c
```

- `worktree_root` comes from the user config (default `~/dev/wt`).
- The slug is the branch name with unsafe characters replaced by `-`, cut to 40 characters.
- The hash is the first 6 hex characters of SHA-1 of the full branch name, so `feat/api-v2` and `feat/api/v2` can't
  collide.
- `<owner>-<repo>` comes from the `origin` URL.

Every `wt` command needs Git 2.38 or newer (checked on each run). Each one that writes ends with a `Changed:` list of
exactly what it did, even when it stops part-way. A refusal exits 1. Without a `.repo-kit.toml`, every config default applies.

`[worktree].setup` and `.check` strings are split like a POSIX shell would (no pipes or `&&`) and run in the worktree.
A command whose first word ends in `.sh` runs through `bash`: Git Bash on Windows, never the WSL `bash.exe`.

## ▶️ `rk wt start <type/desc> | --task <id> [--from <branch>] [--link <pkg>=<branch>] [--no-setup] [--if-missing]`

1. Validate the branch name: `<type>/<description>`, with a Conventional Commits type from
   [CONTRIBUTING.md](../CONTRIBUTING.md).
2. Refuse if the branch already exists, locally or on `origin`.
3. Branch off `origin/<base>`, where the base is the profile's default (`dev`) or `--from` to chain on another branch.
   A `--from` branch that isn't pushed yet is used locally. The new branch tracks nothing, and its base is recorded
   in `git config branch.<name>.rkBase`.
4. Add the worktree.
5. Apply links (see below).
6. Run `[worktree].setup` (idempotent), unless `--no-setup`. If it fails, the worktree stays; fix the command and run
   it there by hand. Once every command has succeeded, rk records that in a marker in the worktree's git dir
   (`rk-setup-done`, never in the tree).
7. Warn if setup left files behind (see below).
8. Print the path and the command to start Claude in it.

**`--task <id>`** takes the place of the branch. rk fetches, reads the task file as it is on `origin/<base>`, and starts
the task's branch `<type>/<id>` only if the task is `ready` (`task_not_ready` otherwise). It records
`branch.<name>.rkTask` and returns the id as `task` in `--json`. The branch and `--task` together are a usage error.
With `--if-missing`, rk's own worktree for that branch is reused even though the task is now in progress. See
[tasks.md](tasks.md#starting-a-task).

**`--if-missing`** is for restarts and retries, such as a crashed agent that runs the same `wt start` again. If the
branch's worktree already exists at rk's path, it is returned (`existed: true`) instead of refused. Nothing is fetched
or re-created, and `changed` stays empty unless something needed repair:

- A missing `branch.<name>.rkBase` (a crash between adding the worktree and recording the base) is set again.
- `--link` rewrites the links file, as the first run did.
- Setup runs again only if the marker is missing (a crash mid-setup); otherwise the result says
  `setup: "already_done"`. `--no-setup` still skips it.
- A `--from` that differs from the recorded base is refused (`base_mismatch`): you asked for a different branch than
  the one that exists.

Everything else refuses as before: a branch with no worktree, or checked out somewhere other than rk's path
(`branch_exists`), or a path that isn't this branch's worktree (`path_exists`). It is not an override, and unattended
mode doesn't change it.

**Setup should leave a clean tree.** After setup runs, rk checks for untracked or modified files (outside
`[worktree].env_dirs`) and for ignored files outside the env dirs. They look like the agent's own work, so `wt sync`
refuses on the first (`dirty_worktree`) and `wt done` on both. This is a warning, not a refusal: the worktree is usable.
The fix is to commit the file, add it to `.gitignore` (for the second case, put the folder in `[worktree].env_dirs`).
With `--json` they are listed in `result.setup_left`, and the warning goes to stderr.

## 🔄 `rk wt sync [branch]`

Merge only. With no branch, it syncs the current worktree's branch.

1. Refuse on uncommitted or untracked changes, or a merge in progress. Untracked `[worktree].env_dirs` don't count.
2. Merge `origin/<branch>` first, to pick up any merge the PR bot pushed. If the branch had an upstream that is now
   gone and its PR is merged or closed (and contains the branch's head), stop: GitHub deleted it after the merge, and
   `wt sync` won't push it back. Run `rk wt done` instead.
3. Merge `origin/<base>`, where the base is the open PR's live base. With no open PR, it's the base recorded by
   `wt start`, then the profile's default. The output says which it used.
4. On a conflict, stop and list the files. The merge is left in progress for Claude to resolve and commit; then run
   `rk wt sync` again. Nothing is pushed.
5. Run `[worktree].check`. If it fails, nothing is pushed. When an env dir is missing too (a worktree started with
   `--no-setup`, or before `[worktree].setup` existed), the error names it and the setup steps to run.
6. Push without force, if there's anything new. A rejected push (the branch moved again) says to run `wt sync` again.
7. Clear the conflict label (`needs-merge`) from the open PR.

This is also how a session catches up after losing a push race with the bot.

## ✍️ `rk wt publish [branch]`

`wt sync` for commits made without a signing key, such as an agent's. Steps 1-5 and 7 are the same. Step 6 doesn't
`git push`: the branch's new commits are re-created through GitHub's Git Data API with the token in `GH_TOKEN`.
GitHub signs a commit an App makes there, so they show Verified and pass the `required_signatures` rule.

- **The token** comes only from `GH_TOKEN`, and should be a GitHub App installation token (Mission Control passes
  one; rk mints nothing). Without `GH_TOKEN` it refuses before merging anything (`no_token`, exit 3). With a user
  token it still publishes, but GitHub doesn't sign the commits: each is `verified: false` and a warning says so.
- **The App is the author.** GitHub signs only when the request names no author or committer, so each commit's
  local author is kept as a `Co-authored-by:` trailer instead. The commit times are the time of publishing.
- **Byte for byte.** Each new file is uploaded once, and each commit's tree is built from its changes against its
  first parent. GitHub must return the local tree's SHA, or rk stops (`tree_mismatch`) before origin's branch moves:
  contents, file modes, symlinks and deletions come across exactly. Merge commits keep both parents.
- **Files up to 40 MiB.** The API refuses larger blobs, so rk refuses first, naming the files, with nothing written
  (`blob_too_large`).
- **Fast-forward only, once.** Origin's branch is created or moved after every commit exists, never with force. If
  it moved in the meantime, nothing changes here (`publish_rejected`): run `rk wt publish` again, which merges it in.
- **The local branch moves** onto the published commits. They carry the same trees, so the worktree and the index
  don't change. The commits they replace stay in the reflog.

## ⏹️ `rk wt done [branch]`

Refuses unless every condition holds. Each has its own override:

| Condition | Override |
|---|---|
| The worktree belongs to this repo, under `<worktree_root>/<owner>-<repo>/` (not the main checkout) | None |
| It's run from outside that worktree | None |
| No `[worktree].env_dirs` entry holds files Git tracks (rk deletes env dirs) | None: edit `env_dirs` |
| The PR is merged or closed, and the branch's current head is in that PR (no PR found, or an older PR of a reused branch name, counts as unmerged). A branch with no commits of its own passes with or without a PR: its head is already in origin's copy or the local copy of its base (the one `wt start` recorded, else the profile's default) | `--allow-unmerged` |
| Nothing is uncommitted or untracked (`[worktree].env_dirs` excepted) | `--discard-changes` |
| Nothing is unpushed: every commit is on some remote branch, such as a merged PR's base, or on the branch's base, even a local one never pushed | `--delete-unpushed` |
| No ignored files would be deleted (`.env`, local databases): outside `env_dirs`, tool caches (`__pycache__`, `.pytest_cache`, `.mypy_cache`, `.ruff_cache`, `*.egg-info`) and rk's links file | None: move or delete them first |

Every failing condition is reported at once, each with its override. All checks run before anything is removed. Then it
undoes links, removes `[worktree].env_dirs` (the part most likely to hit a Windows file lock), removes the worktree,
deletes the local branch, and prunes. When the branch finished on its own merits (its PR merged, or its head is already in its base), no override was used and it isn't the base or a long-lived branch, it also deletes the branch from origin with a plain `git push origin --delete`; this matters in `dev-main`, where GitHub's delete-on-merge is off. A refused delete (already gone) is a note, not an error. The skill text forbids Claude from using any override unasked, and rk refuses all three when `RK_UNATTENDED` is set
(see [api.md](api.md#unattended-mode)).

If removal stops partway (a locked file), rk says which path to free, and rerunning `rk wt done` finishes the job
without `--discard-changes`: tracked files the first run already deleted are expected, while any other change still
refuses. A worktree whose folder is already gone is just pruned and its branch deleted.

`[worktree].env_dirs` entries must be plain relative folder names (`.venv`, `build/cache`): no `.` or `..`, absolute
path, `*`/`?`/`[`/`:` or `.git`, or loading `.repo-kit.toml` fails, because each entry is both excluded from the dirty
check and deleted.

## 📋 `rk wt list`

Read-only: writes nothing and doesn't fetch, so remote branches are as of the last fetch. Always exits 0. One aligned
line per worktree of this repo under `<worktree_root>/<owner>-<repo>/` (the main checkout isn't listed):

```
BRANCH       PR         LOCAL                      PATH
feat/api-v2  #12 open   clean                      ~/dev/wt/GreenMachine582-photo-ledger/feat-api-v2-1a2b3c
fix/typo     #9 merged  1 uncommitted, 2 unpushed  ~/dev/wt/GreenMachine582-photo-ledger/fix-typo-4d5e6f
```

- **PR** is the branch's PR (the open one, else the most recent) and its state: `open`, `draft`, `merged`, `closed`,
  or `none`. When origin isn't on GitHub, or `gh` fails, it shows `?` and a note at the end says why the PRs are
  unknown; the worktrees are still listed.
- **LOCAL** counts uncommitted or untracked changes (`[worktree].env_dirs` excepted) and unpushed commits (on no
  remote branch), the same tests `wt done` applies. `clean` means neither; `directory missing` means Git still lists
  the worktree but its folder is gone.

A worktree whose PR is merged or closed is ready for `rk wt done`; `rk doctor` reports those as stale. `rk status`
shows these rows next to doctor's result ([adoption.md](adoption.md#status)).

## 🧵 Running agents in parallel

Several agents can run `rk wt start|sync|done` on one repo at once: rk's writes to the shared Git directory (fetch,
worktree records, branch creation, `git config`) take a per-repo lock, `<git-common-dir>/rk.lock`, the same file from
the main checkout and every worktree. A second writer waits (up to `RK_LOCK_TIMEOUT` seconds, default 120, `0` to
refuse at once), then fails with the `repo_locked` code and names the holder; see [api.md](api.md#write-lock).

- **Locked:** `wt start` from its fetch to the worktree and links being made; `wt sync` around its fetch and merges, and
  again around its push; all of `wt done`; and the other writes (`rk sync`, `rk upgrade`, `rk branches prune --apply`,
  `rk fleet upgrade`).
- **Not locked:** `[worktree].setup` and `[worktree].check`. They run for minutes in the worktree's own files, and
  holding the lock would make every agent wait on them. Reads (`wt list`, `status`, `doctor`) never lock.
- **A crash can't leave it locked.** It is an OS file lock, so it is released when the holding process exits or dies.
  The note in the file (command, pid, host) is only there to say who holds it.
- **One OS kernel only.** The lock doesn't work between a container and its host: run every `rk` for a repo on the host,
  or every one in the container, not both.

## 🔗 Local GTH mode

A worktree can run against local worktrees of the GTH packages instead of their pins, with
`rk wt start --link greentechhub-core=feat/x`. The linked worktree must already exist at
`<worktree_root>/<owner>-greentechhub-core/<slug>-<hash6>` (start it in that repo first), or nothing is created.
The link is written to `.repo-kit.local.toml`, which is added to the repo's `info/exclude` if Git doesn't already
ignore it. `local_gth.py` (which stays in greentechhub-core) resolves each package
in this order:

1. An explicit path from the worktree's gitignored `.repo-kit.local.toml`, written by `rk wt start --link`.
2. `GTH_<PKG>_PATH`.
3. `GTH_ROOT/<pkg>`.
4. The sibling of the **main** checkout, found through `git rev-parse --git-common-dir`.

The consumer-side wrapper `scripts/use-local-gth.sh` is identical in every GTH consumer. Making it a managed file,
from an `extras/use-local-gth` template enabled by `[extras].use_local_gth`, is a Future item
([TODO.md](../TODO.md#-future)); until then each GTH repo keeps its own copy, and `--link` works without it.

CI and production never use local GTH mode, and `wt done` undoes the links.
