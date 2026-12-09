# Running rk in a container

Mission Control (MC) runs its agents in a Linux container, on a Windows PC. rk works there with the same commands, once
the container is set up as below. CI runs the whole suite in a slim Python image (`test (container)`), with no `gh`,
so nothing here needs it installed.

## One clone per environment

Never bind-mount the host's checkout for MC's agents. Use the container's own clone, and put `worktree_root` on a
container volume (such as `/work/wt`). Three things follow from sharing:

- Worktrees made on the Windows host record `C:/...` paths in `.git/worktrees`, which the container can't follow, and
  the reverse holds too. `rk doctor` warns (`worktree-foreign`) when a repo has worktrees in the other OS's format.
- The [write lock](api.md#write-lock) is a `flock` held by one kernel. Two environments sharing a folder don't share a
  lock.
- A worktree root under `/mnt/c/...` or Docker Desktop's `/run/desktop/mnt/host/...` is slow, and its lock isn't
  reliable. `rk doctor` warns (`worktree-root-mount`).

This applies to any Windows checkout, not just MC's.

## Config

Mount a read-only config file and point `REPO_KIT_CONFIG` at it:

```
REPO_KIT_CONFIG=/config/repo-kit.toml
```

```toml
worktree_root = "/work/wt"

[fleet.repos]
"GreenMachine582/repo-kit" = "/work/repo-kit"      # container paths, not the host's
```

`worktree_root` must be set: a container user often has no home directory, and without one rk refuses with
`no_home` rather than guess `~/dev/wt`. A Windows-style `worktree_root` (`C:\...`) in a Linux config is refused with
`foreign_path`.

## Environment

- `RK_UNATTENDED=1` for every agent process (see [api.md](api.md#unattended-mode)).
- `git config --global --add safe.directory <repo>` when the repo's owner isn't the container's uid, or Git refuses
  with "dubious ownership".

## gh auth

`GH_TOKEN` comes from the environment; there is no `gh auth login`.

- Workers get none, or a read-only token (metadata and pull requests: read) if `wt list` and `wt done` should see PR
  states.
- Only MC's own `wt publish` step holds a token that can write: a GitHub App installation token (contents: write;
  pull requests: write, for the conflict label). It runs only on your approval.
- The App keys and `rk secrets` never enter the container.

## The plugin

The MC image runs `claude plugin install repo-kit@repo-kit`. A plugin that `.claude/settings.json` enables but the user
hasn't installed is skipped silently: the agent would have no repo-kit skills and nothing to say why. To check, run
`rk doctor` in the container: it warns when the plugin is enabled but missing from
`~/.claude/plugins/installed_plugins.json`, and prints the install command.

## Signing

Workers hold no signing key. Their commits are signed when MC publishes them: `rk wt publish` re-creates them through
GitHub's API with the App token in `GH_TOKEN`, and GitHub signs what an App makes there
([worktrees.md](worktrees.md#-rk-wt-publish-branch)). The App is their author; the agent's identity is kept as a
`Co-authored-by:` trailer.

## The lock

rk's writes take `<git-common-dir>/rk.lock`, a kernel `flock`. It protects agents on one kernel and one filesystem:
that is why each environment keeps its own clone, and why a worktree root on a Windows drive mount is warned about.
