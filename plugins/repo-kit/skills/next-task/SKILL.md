---
name: next-task
description: Pick up the next task from the repo's task file and start it in its own worktree. Asks `rk tasks next`, checks nothing is already in flight, reads the files the repo lists in `[plugin].read`, starts the branch with `rk wt start --task` and reports a plan. Use when asked to "pick up work", "what's next", "start the next task" or to start a named task id. Wraps `rk tasks next` and `rk wt start`.
---

# Pick up the next task

`rk` must be on `PATH`. If it isn't, or it refuses because it is older than the repo's pin, stop and give the user the
install line it prints (see the `worktree-start` skill). Don't install it yourself.

Work through these steps in order and report briefly as you go.

## 1. Sync

```bash
git status --short          # stop and ask if the tree is dirty
git fetch --prune
```

Never rebase or force-push anything.

## 2. Choose the task

If the user named a task id, use it and skip to step 3. Otherwise:

```bash
rk tasks next --json
```

`result.task` is the task to take: its `id`, `title`, `type`, `summary`, `acceptance`, `paths`, `issue` and `branch`.
`result.task` is `null` when nothing is ready: say so, show `result.note` or the warnings, and stop. Don't pick a
blocked or waiting task yourself.

The owner it filters by is `[plugin].owner` in `.repo-kit.toml` (default `lead`, which includes `any`): add
`--owner <value>` to match. With no `[tasks]` table or task file, `rk tasks next` reports "no task file": stop and say so.

If the JSON says PRs are unknown (`prs_known` is false), check by hand with `gh pr list --state open`.

## 3. Check it isn't already in flight

```bash
gh pr list --state open
git branch -r
```

If an open PR or remote branch already covers the task (`result.task.claim` shows a local, remote or PR claim), stop and
tell the user instead of starting over.

## 4. Load the context

- Read each file in `[plugin].read` in `.repo-kit.toml` (default `CLAUDE.md`), and follow its rules throughout.
- Read the task's `paths` and the docs it touches, and look at the existing code and tests before designing anything.
- If the task has an `issue`, read that issue too (`gh issue view <n>`).

## 5. Start it

From the main checkout:

```bash
rk wt start --task <id>
```

`rk` names the branch from the task, branches off the base, records `branch.<name>.rkTask = <id>`, runs the repo's setup
and prints the worktree's path. Work only in that worktree from here on. Never start on a branch another worktree has
checked out.

## 6. Report

Give the user:

- the task id and title, and its **acceptance** lines, which become the tests
- the branch name and worktree path
- a short plan: files to add or change, the test that proves each acceptance line, and the docs to update

Then start the work. Use the repo's check command before each commit, and the `open-pr` skill when the work is ready.
Leave the task file and its rendered block alone unless the task is about them: the lead marks tasks done after the PR
merges.

## Unattended

With `RK_UNATTENDED` set, nobody is there to answer. Take only the task `rk tasks next` returns, or the id you were
given. Never ask which task to pick: if nothing is ready, the tree is dirty, or the task is already claimed, stop and
report that, changing nothing. Never use a `wt` override.
