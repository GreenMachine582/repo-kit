[← Back to README](../README.md)

# 🔒 Rulesets and repo settings: `rk github`

Replaces `apply-rulesets.sh` and the per-repo `.github/rulesets/*.json` and `repo-settings.json`. Rulesets and
settings are **built in code** from the profile and config, then applied through the API. Nothing is copied into the
repo.

## What `dev-main` generates

Rulesets are built in `rulesets.py` and settings in `settings.py`, as Python dicts. Unit tests snapshot both.

| Item | Setting |
|---|---|
| Repo settings | Default branch `dev`; merge commits only (no squash, no rebase), titled "Merge pull request #N from …" with the PR title as the body; delete branch on merge (off in `dev-main`: the owner's admin bypass lets a `dev` → `main` merge delete `dev` despite its deletion rule, so `rk wt done` deletes a finished branch from origin instead; run `rk github apply` once to switch it off); Update branch button; auto-merge allowed; immutable releases, so a published release and its tag can't be changed (consumers pin `@vX.Y.Z` and run what it points to). Immutable releases have their own API endpoint, which only an admin can read: without admin, the diff shows the setting as not visible |
| `repo-kit: dev` ruleset | `refs/heads/dev`: no deletion, no force-push, a PR required (0 approvals, merge commit only), required checks, signed commits (unless `[rulesets].require_signatures = false`) |
| `repo-kit: main` ruleset | The same, on `refs/heads/main` |
| `repo-kit: tags` ruleset | `refs/tags/v*`: no deletion, update or creation, except by `[release].app` |

| Bypass | `dev` | `main` | `tags` |
|---|---|---|---|
| Admin role | Pull requests only: the logged emergency merge | Pull requests only | None: nobody moves or deletes a `v*` tag |
| `[release].app` (`[release].app_id`) | Always, when `[release].back_merge` is set: the back-merge after a release ([checks-and-release.md](checks-and-release.md#releaseyml)) | None | Always: it creates the tags |

Required checks are `pr-checks / commits`, `pr-checks / pr-title` and `pr-checks / managed-files`, then
`pr-checks / zizmor` only when `.repo-kit.toml`'s `version` is 0.7.0 or later, the first repo-kit whose `pr-checks`
has the job (a caller pinned to an older one never reports it, and a required check that never reports blocks every
merge, so `rk github apply` adds it after `rk upgrade`), then
`pr-checks / tasks` only when `.repo-kit.toml` has a `[tasks]` table (a repo without one sees no drift), then
`[checks].required` ([checks-and-release.md](checks-and-release.md#check-names-and-rulesets-stay-in-step)). Each is
pinned to the GitHub Actions App (`integration_id` 15368), so a status posted by anything else doesn't count.

**A new required check is version-gated, like `ZIZMOR_SINCE`.** A caller pinned to a repo-kit without the job never
reports the check, and a required check that never reports blocks every merge. So a check added to `pr-checks` joins
the rulesets only for a repo whose `version` is at least the first release that ships it (a constant beside
`ZIZMOR_SINCE` in `rulesets.py`, with a test below and at that version), and `rk github apply` adds it after
`rk upgrade`. A rule inside an existing job (such as `zizmor-reasons`, in `pr-title`) adds no check name, so it
needs no gate.

**Signed commits** are required on `dev` as well as `main`. Every commit on `dev` reaches `main` in a release PR, and
rk never rebases, so an unsigned commit that got onto `dev` would block every later release. With the rule on `dev`,
an unsigned commit is caught on its own PR, where a signed commit can still replace it. The bots' commits are all
signed by GitHub:
- update-prs merges through the update-branch API;
- release-please commits through the API;
- `release.yml` back-merges through the merges API;
- the merge button signs its merge commits.

Your own commits need `commit.gpgsign` and a key: `rk doctor` warns when git here doesn't sign. A repo with no signing
set up sets `[rulesets].require_signatures = false`.

The App is named by its numeric ID, `[release].app_id`. A private App can't be looked up by name with your `gh`
login, so the ID lives in config, with gth-release-bot's as the default.

## What `main-only` generates

The same builders, with one long-lived branch ([configuration.md](configuration.md#profiles)):

| Item | Setting |
|---|---|
| Repo settings | As `dev-main`, with default branch `main` |
| `repo-kit: main` ruleset | As `repo-kit: dev` above, on `refs/heads/main`. Only the admin role bypasses it, for pull requests: there is no back-merge, so the release App never does |
| `repo-kit: tags` ruleset | As above: only the release App creates `v*` tags, and nobody moves or deletes one |

A release is the merge of release-please's `chore(main): release X.Y.Z` PR, a PR like any other, so it needs the
same required checks and the same review as a feature PR. Merging a feature never releases anything by itself.

## What `live` generates

One long-lived branch that is what runs, and no releases:

| Item | Setting |
|---|---|
| Repo settings | As `dev-main`, with default branch `main` |
| `repo-kit: main` ruleset | As `main-only`'s, but **strict**: `strict_required_status_checks_policy` is on, so a PR must be up to date with `main` before it merges. What merges goes live, so it must have been tested against what is live. update-prs merges `main` into ready PRs when it moves, so nobody does it by hand |
| No `repo-kit: tags` | Nothing is tagged, and gth-release-bot isn't used |

The deploy environment (`[deploy]`) isn't a ruleset or a repo setting: `rk configure` keeps it, and `rk doctor`
checks it ([configuration.md](configuration.md#deploy)).

## Commands

| Command | Does |
|---|---|
| `rk github diff` (or `rk github`) | Compares the live repo settings and rulesets with what `.repo-kit.toml` describes. Read-only. Exits 1 if anything differs |
| `rk github apply` | Shows the same diff and asks. On yes it backs up the live settings and every ruleset, writes, and reads everything back. Needs an authenticated `gh` with admin rights. Never runs in CI. Exits 1 if anything still differs, or nothing was applied |
| `rk doctor` | Runs the same diff: WARN on drift |

Both refuse in a checkout with no `.repo-kit.toml`, such as an old branch from before adoption: every default would
apply, so the diff would be wrong, and so would what `apply` writes. Switch to the default branch first.

Rulesets are matched by name (`repo-kit: dev`, `repo-kit: main`, `repo-kit: tags`). Rulesets with other names are
left alone and listed, so a GTH repo's old `dev`, `main` and `release tags` rulesets stay until you delete them.

A ruleset named `repo-kit: …` that the profile no longer builds is **stale**: `repo-kit: dev` after a switch to
`main-only` or `live`, and `repo-kit: tags` too after a switch to `live`. Only rk names a ruleset that way, so the diff shows it as
`stale, no longer built (would be deleted)`, and `apply` deletes it after the same question, last, once what
replaces it is in place. A similar name that isn't exactly rk's (`repo-kit dev`, `main: commit-style`) is never
stale: it stays in the "Left alone" list.

Only the fields rk sets are compared, and list order never counts. Fields GitHub adds to what it returns (such as
`required_reviewers`, or `has_wiki` among the settings) are ignored. A rule type rk doesn't set is drift. Some
settings, such as `allow_update_branch`, are only returned to an admin: without admin rights they show as
`(not visible: needs admin)`.

```
$ rk github diff
repo settings: drifted
  default_branch:
    - "main"
    + "dev"
repo-kit: dev: drifted
  rule required_status_checks: checks:
    - test (ubuntu-latest) (app any)
    + pr-checks / commits (app 15368), pr-checks / managed-files (app 15368), pr-checks / pr-title (app 15368)
repo-kit: main: missing (would be created)
repo-kit: tags: matches
Left alone (not rk's): release tags
GitHub differs from .repo-kit.toml (- live, + wanted). `rk github apply` applies it.
```

### `rk github apply`

Install `gth-release-bot` on the repo first ([github-app.md](github-app.md#releases-gth-release-bot)): the rulesets
name it as a bypass actor, and GitHub refuses one that isn't installed with `Validation Failed (HTTP 422)`.

1. Refuses when `CI` or `GITHUB_ACTIONS` is set.
2. Prints the diff. If nothing differs, it stops there.
3. Asks `Apply these changes to <owner>/<repo>?`. Anything but yes, or no terminal to answer on, writes nothing.
4. Saves the live settings and every live ruleset, including the ones it leaves alone, to
   `.git/repo-kit/backup/<UTC time>/github.json`.
5. Patches only the settings that differ. Creates each missing `repo-kit: …` ruleset, replaces each drifted
   one in place by its ID, then deletes each stale one. Rulesets with other names are never touched.
6. Reads everything back. Anything still different is printed, and the exit code is 1.

If GitHub refuses a step, it stops there, and the error names that step and lists what already changed (and the
backup, which holds each deleted ruleset in full). It ends with the `Changed:` list: each setting group, ruleset and
the backup folder. The default branch moves only
once it exists on origin (`rk install` creates it); until then that one change is left out, with a note. Running it
again when everything matches writes nothing.

## `rk branches prune`

Replaces `prune-branches.sh`, with the same rules. It fetches (with `--prune`), then lists what it would delete. A
dry run by default; `--apply` deletes. Needs an authenticated `gh`: every branch is judged by its PRs.

| Where | Deleted when | Why the difference |
|---|---|---|
| Local | Its PR merged, no PR for it is open, and its tip is in that PR's head | Anything else may hold work that exists nowhere else |
| `origin` | Its PR merged **or was closed**, no PR for it is open, and its tip is in that PR's head | A closed PR's head stays on GitHub (`refs/pull/N/head`), so nothing is lost. Stale `release-please--branches--*` branches go this way |

It never deletes:

- the profile's long-lived branches (`dev`, `main`);
- a branch checked out in any worktree, the main checkout included. A finished worktree is removed with
  `rk wt done`, which deletes its branch too;
- a branch with an open PR, or with no PR (`PR none`);
- a branch with commits beyond every finished PR's head (`PR newer`), or whose PR head isn't in the local clone.

A local branch is deleted with `git branch -D`, since its work is in the merged PR even when the local `dev` hasn't
caught up. A remote branch is deleted with a plain `git push origin --delete`, never forced. A refused deletion is
shown as `FAILED` and makes the exit code 1; the rest still goes.

```
$ rk branches prune
== local
would delete  feat/folder-picker (PR merged)
kept          feat/export (PR open)
kept          fix/tz (checked out in ~/dev/wt/GreenMachine582-photo-ledger/fix-tz-1a2b3c: use `rk wt done`)
== origin
would delete  origin/release-please--branches--main (PR closed)
Dry run. Rerun with --apply to delete.
```
