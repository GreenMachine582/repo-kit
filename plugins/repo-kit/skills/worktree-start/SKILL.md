---
name: worktree-start
description: Start new work on its own branch in its own worktree, with its own environment, so several Claude sessions can work on one repo without trampling each other. Use when picking up a task, starting a feature or fix, or when asked to "start a branch" or "new worktree". Wraps `rk wt start`.
---

# Start a worktree

One branch = one worktree = one Claude session. Never start work on a branch that another worktree has checked out.

`rk` must be on `PATH`. If it isn't, stop and give the user the install line from the repo-kit README
(`uv tool install git+https://github.com/GreenMachine582/repo-kit@vX.Y.Z`); don't install it yourself.

If `rk` refuses because it is older than the repo's pin ("this repo is pinned to X but this rk is Y"), stop and give
the user the install line it prints. Don't look for another `rk` on `PATH`.

## 1. Pick the branch name

`<type>/<short-description>`, with a Conventional Commits type, such as `feat/api-v2` or `fix/scan-resume`.

## 2. Start it

```bash
rk wt start <type/description>
```

Options:

- `--from <branch>`: branch off another feature branch, to build a chain of PRs. Without it, the branch comes off the
  profile's default base (`dev` on dev-main, `main` on main-only and live). `rk` records the base, and `wt sync` and `wt done` use it.
- `--link <pkg>=<branch>`: use a local worktree of a GTH package instead of its pin. Repeatable.
- `--no-setup`: skip `[worktree].setup` (the venv and install). Only when asked.

It refuses if the branch already exists, locally or on `origin`: pick another name, or work in the existing branch's
worktree.

`rk` creates the worktree under `<worktree_root>/<owner>-<repo>/<slug>-<hash6>`, runs the repo's setup, applies the
links, then prints the path and the command to start Claude in it. If the setup fails, the worktree stays: fix the command
and run it in that worktree by hand.

## 3. Hand over

Tell the user the path and the printed command. Work for this branch happens in that worktree only. Open the PR as a
**draft**; mark it ready only when the work is done, since the PR bot only updates ready PRs.
