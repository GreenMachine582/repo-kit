[← Back to README](../README.md)

# 🩺 Troubleshooting

Start with `rk doctor`: it is read-only and names most problems.

| Symptom | Cause | Fix |
|---|---|---|
| A PR has the `needs-merge` label and a bot comment | Merging its base conflicted, so the bot aborted | In the PR's worktree, `rk wt sync <branch>`, resolve the listed files, commit, run it again |
| The bot's job summary says a push was rejected | The head moved between check and push (someone pushed) | Nothing: the next run reconciles it. Or `rk wt sync` locally |
| A ready PR isn't being updated | It's a draft, from a fork, has a skip label, or is a release-please PR | The job summary gives the reason for each PR |
| `rk wt sync` refuses | Uncommitted or untracked changes | Commit them, or ask what should happen to them |
| `rk wt done` refuses | PR not merged or closed, uncommitted or unpushed work, or the worktree belongs to another repo | Finish the work. The overrides lose work: use them only when that's intended |
| `rk sync` refuses a file | A managed file was edited by hand | Move the change into repo-kit (or a config value), or mark the file `unmanaged` in `[overrides]` |
| `pr-checks / managed-files` fails | Same as above, or `version` was changed without `rk upgrade` | Install rk X.Y.Z, then `rk upgrade` (or run `rk sync`), and commit the result |
| `pr-checks / zizmor` fails | zizmor found a security problem in a workflow (an unpinned action, an injectable `${{ }}`, broad permissions) | Fix it as the log says, or silence one finding on its line with `# zizmor: ignore[rule] -- why`. A reason is required, and `.github/zizmor.yml` may not set `disable: true` (`pr-checks / pr-title` fails otherwise) |
| `pr-checks / pr-title` fails | The title is a conventional commit in a `not-conventional` repo | Write the title as a plain sentence |
| `doctor` reports ruleset or setting drift (Phase 1D) | Something was changed in GitHub's UI | Read `rk github diff`, then `rk github apply` (admin, never CI) |
| `rk github apply` says `couldn't create ruleset ...: Validation Failed (HTTP 422)` | Most often the release App (`[release] app_id`) isn't installed on this repo, so GitHub rejects it as a bypass actor. GitHub's own reason is listed under the error | Install the App on the repo, then run `rk github apply` again: it only writes what's still missing |
| `rk github apply` fails with HTTP 403 on a private repo | Rulesets on private repos need GitHub Pro, Team or Enterprise | Upgrade the plan, or make the repo public |
| `doctor` lists a stale worktree | Its PR has merged or closed | `rk wt done <branch>` |
| `doctor` warns `worktree-foreign` or `worktree-root-mount` | The repo is shared between a Windows host and a container, or `worktree_root` is on a Windows drive mount | One clone per environment, and a container volume for `worktree_root`: [containers.md](containers.md) |
| `doctor` warns the plugin is enabled but not installed | `.claude/settings.json` enables repo-kit, but `~/.claude/plugins/installed_plugins.json` doesn't list it, and Claude skips such a plugin silently, so no repo-kit skills load | `claude plugin install repo-kit@repo-kit`, then restart the session |
| `doctor` lists an override | A file is `unmanaged` in `[overrides]` | Intended? Keep it. Otherwise remove the override and `rk sync` |
| A worktree's venv behaves oddly | It's inside OneDrive or another synced folder | Set `worktree_root` outside it in `~/.config/repo-kit/config.toml` |
| `Fatal error in launcher` on Windows | A stale `rk` elsewhere on `PATH` | `where.exe rk`, then remove that copy or reinstall with `uv tool install` |
