[← Back to README](../README.md)

# 📦 Adoption, upgrades and `doctor`

## Commands

| Command | Does |
|---|---|
| `rk install [--profile …] [--hooks]` | Seed `.repo-kit.toml`, then `sync`. Add the plugin marketplace to `.claude/settings.json`. If the profile needs `dev` and the repo only has `main`: create `dev` from `main`, then (after showing the list and asking) retarget open PRs from `main` to `dev`. The steps are [below](#install-step-by-step) |
| `rk configure [--dry-run] [--replace-key]` | Enrol the repo for `gth-pr-bot` and `gth-release-bot`: create the update-prs labels, create each App's branch-locked environment, and set its Client ID variable, private key (in that environment) and key fingerprint variable from the encrypted credentials file ([github-app.md](github-app.md#enrolling-a-repo)). `github apply` joins it in Phase 1D |
| `rk bootstrap` | `install` + `configure` + `doctor`. It decrypts the Apps' credentials first, so a machine that can't enrol the repo stops before anything is written. The `doctor` report ends the run |
| `rk secrets init / set-app / add-recipient / rotate / recipients / remove-recipient / show` | Set up and maintain the sops + age encrypted credentials file `configure` reads ([github-app.md](github-app.md#credentials-sops--age)) |
| `rk upgrade [vX.Y.Z\|--latest]` | Install that release with uv if needed, then move `version` to it and re-render with the `sync` planner. Templates new in the release are added. Migration notes and `github diff` arrive in Phase 1D. The steps are [below](#upgrade-step-by-step) |
| `rk fleet doctor / sync --check / configure / upgrade` | The same across every repo in `[fleet.repos]`, one row each ([fleet.md](fleet.md)) |
| `rk doctor` | Read-only health check. The checks are [below](#doctor) |
| `rk status [--json]` | The repo at a glance: its worktrees and PRs, doctor's result and the pin. [Below](#status) |

Every write checks tool versions and the remote, backs up what it replaces, and finishes with a list of exactly what
changed.

## `install`, step by step

Run it in a checkout of the repo, on the branch the adoption PR will come from. It commits nothing: the `Changed:`
list is what to review and commit.

1. **Config.** An existing `.repo-kit.toml` is used as it is. Otherwise the first one is built: `version` is the
   running rk's version, `[project].name` is the repo name, and `release_type` is `python` with a `pyproject.toml`,
   `node` with a `package.json`, else `simple`. An unreleased rk (`0.0.0`) has no release to pin, so it refuses to
   seed: install a release, or write `.repo-kit.toml` with a `version` first. The seeded file also has
   `[tasks] render = "TODO.md"`, which brings in the tasks layer below.
2. **Checks, before any write.** The sync is planned (a refused file stops here, with its diff),
   `.claude/settings.json` is read, and `origin` is fetched to see which branches exist.
3. **Files.** The sync writes the shared files, `.repo-kit.toml` among them, and the lock
   ([shared-files.md](shared-files.md)). A repo whose `.repo-kit.toml` has a `[tasks]` table (every freshly seeded
   one does) also gets `tasks.toml`, seeded: created when missing, never touched again. Its header states the
   [task lifecycle](tasks.md#lifecycle), and it holds one placeholder task to replace. When install creates it,
   the open tasks are rendered into the `tasks` block of `TODO.md` (created if absent). A `TODO.md` with no block
   markers is left as it is, with a note naming the two marker lines to add and `rk tasks render` to fill them;
   `rk tasks check` (so `pr-checks / tasks`) fails with the same hint until they are there. `rk tasks check` passes on the result.
4. **Plugin.** `.claude/settings.json` gains the `repo-kit` marketplace and plugin, only where missing: other keys,
   a marketplace source the repo chose and a plugin it turned off are kept.
5. **Base branch.** If `origin` has `main` but no `dev`, `dev` is created from `main` with a plain push. Making it
   the default branch is a repo setting, applied by `rk github apply` (Phase 1D). With `--profile main-only` or
   `live` nothing is created: `main` must already be on origin.
6. **Open PRs.** Every open PR that targets `main` from a branch other than `dev` is listed, and retargeted to
   `dev` only after a yes. It looks at the PRs as they are now, so a run that was declined can be finished by running
   `install` again. With no terminal to ask on, nothing is retargeted. With `main-only` or `live` this step is
   skipped: every PR belongs on `main`.

`--profile` picks the branch model for a new `.repo-kit.toml`: `dev-main` (the default), `main-only` or `live`
([configuration.md](configuration.md#profiles)). It is ignored when the file exists.

`--hooks` also installs the `commit-msg` and `pre-commit` hooks
([checks-and-release.md](checks-and-release.md#the-hooks)). They're checked with the other steps before anything is
written.

## `upgrade`, step by step

Templates ship inside rk, so only the rk of a release can upgrade a repo **to that release**. `rk upgrade vX.Y.Z` (or
`rk upgrade --latest`) is one step: when the running rk isn't that release, it runs `uv tool install --force
git+https://github.com/GreenMachine582/repo-kit@vX.Y.Z`, then runs the installed rk's `upgrade` by its absolute path
(from `uv tool dir --bin`), never the first `rk` on PATH, which an activated venv can shadow. Like `install`, it commits
nothing. The install is listed under `Changed:` (and in `--json`'s `changed`), and `--json` is the one document of the
rk that did the upgrade.

- It **refuses to replace an editable or source install** of rk (`direct_url.json`'s `dir_info`), such as a dev checkout's
  venv, and says to install the release with uv and run that rk instead.
- It, `rk fleet upgrade` and `rk doctor` **warn when the rk on PATH isn't uv's**, naming both paths.
- Unattended (`RK_UNATTENDED`), it needs an explicit version: not `--latest`, and not the running rk's own.
- `rk fleet upgrade vX.Y.Z|--latest` installs once, then runs the fleet upgrade with the installed rk.
- It needs `uv` on PATH (and `gh` for `--latest`). With no `uv`, install the release by hand as before.

1. **Target.** No argument means this rk's version. `vX.Y.Z` and `X.Y.Z` are both accepted. A target other than the
   running rk's installs that rk first (above). An unreleased rk (`0.0.0`) accepts any explicit target, installs
   nothing, and needs one; it warns that its templates may differ from that release. A target below the current pin
   (a downgrade) is refused.
2. **Checks, before any write.** The sync is planned with the new pin. A managed file with local edits stops here,
   with its diff, and nothing is written. The per-file table shows `.repo-kit.toml` as `updated` when the pin will
   move, though the sync itself never touches that seeded file. `.repo-kit.toml` must hold exactly one top-level `version = "…"` line.
3. **Files.** The plan is applied: managed files and blocks that use the version are re-rendered, and templates that
   are new in this release are created and entered in the lock.
4. **Pin.** The `version` line of `.repo-kit.toml` is rewritten last, so a failed write leaves the old pin and a
   re-run finishes the job. Comments, other keys and the quote style are kept. The old file is backed up to
   `.git/repo-kit/backup/<UTC>/`.
5. **Notices.** Migration notes are not built yet: `upgrade` points to the release notes, and to `rk github diff`,
   since a release may change the rulesets or repo settings. Templates renamed or removed in the release are
   deleted, stripped or dropped from the lock by the sync, and listed under `Changed:`
   ([rules](shared-files.md#removed-and-renamed-templates)). A hand-edited managed file refuses the sync.
6. **The lock is never trimmed by an older rk.** If `.repo-kit.lock` records a file from a template layer this rk
   doesn't have (a lock written by a newer rk, such as `extras/tasks`) and this rk is older than the lock's or the
   repo's release, `rk sync` and `rk upgrade` refuse before writing instead of dropping the entry. From the same or a
   newer rk, an unknown layer means the release removed it, and the removal rules apply. Any run that rewrites the lock lists `wrote .repo-kit.lock` under `Changed:`.

Running it again at the same pin prints "already at X.Y.Z" and changes nothing.

## Switching profile

Nothing switches a profile by itself: `.repo-kit.toml` is the repo's, so you edit `profile` by hand, on a branch,
and the next `rk sync` or `rk upgrade` renders the new profile's files. Pick the target by what `main` is for: a
repo others pin by tag goes to `main-only`; a repo whose `main` is what runs goes to `live`. From `dev-main`:

1. **Audit first.** Look for anything that assumes `dev`: `@dev`, `refs/heads/dev` and `ref: dev` in workflows and
   scripts, deployment or scheduled automation, and open PRs into `dev`. Retarget those PRs to `main`, and merge
   `dev` into `main` if it holds anything not on `main` yet.
2. **The PR into `main`.** Set `profile = "main-only"` or `"live"`, and drop any `back_merge` key. For `live`, delete
   the `[release]` table and `[tasks].release_every`, and add `[deploy]` if a workflow deploys `main`
   ([configuration.md](configuration.md#deploy)). Then `rk sync` (or `rk upgrade X.Y.Z`, to move the pin too):
   - the CONTRIBUTING blocks are re-rendered from the new profile;
   - to `main-only`, the release files stay, now from `profiles/main-only`, with no back-merge;
   - to `live`, the managed `release.yml` and `release-please-config.json` are deleted, the `releasing` block is
     stripped and `going-live` added, and the seeded `.release-please-manifest.json` stays as yours: delete it by
     hand if nothing reads it;
   - a hand-edited file or block that the new profile no longer has refuses the sync, with the reason, until you
     delete it or restore it ([rules](shared-files.md#removed-and-renamed-templates)).
3. **Owner, after it merges:**
   - `rk github diff` shows the default branch moving to `main` and `repo-kit: dev` as stale (for `live`, also
     `repo-kit: tags`, and `repo-kit: main` turning strict); `rk github apply` makes the changes, then deletes the
     stale rulesets, after asking ([rulesets.md](rulesets.md#commands)).
   - `rk configure` moves gth-pr-bot's environment from `dev` to `main`, and for `live` with `[deploy]` creates the
     deploy environment and names the secrets to move into it.
   - Delete `dev` on origin, and locally (`git branch -d dev`).

### HomeLab

On `dev-main` at 0.7.0, but `dev` is already gone from origin: PR #66 (`dev` → `main`) merged with delete-on-merge on,
and the admin bypass let GitHub delete the branch. Its `main` is what runs (`deploy.yml` calls the n8n/Camunda
webhook, which runs Ansible), it has never tagged, and its deploy secrets are repo-level. It goes to `live`, with the
0.9.0 upgrade in the same PR (the first release with `live`), following [Switching profile](#switching-profile):

1. On a branch from `main`, in `.repo-kit.toml`: `profile = "live"`, and
   ```toml
   [deploy]
   environment = "production"
   secrets = ["DEPLOY_ENDPOINT_URL", "DEPLOY_SECRET"]
   ```
   In `.github/workflows/deploy.yml`, give the `trigger` job `environment: production`, or it can't read the
   secrets once they move. Then `rk upgrade 0.9.0`, delete `.release-please-manifest.json`, and open the PR into
   `main`.
2. After it merges:
   - `rk github diff`, then `rk github apply`: default branch `main`, a strict `repo-kit: main`, and the stale
     `repo-kit: dev` and `repo-kit: tags` deleted. The old `main: commit-style` ruleset is left alone; its check is
     in `[checks].required` already.
   - `rk configure`: creates `production`, usable only from `main`, moves gth-pr-bot's environment to `main`, and
     names the two secrets to move.
   - For each: `gh secret set NAME --env production` (paste the value), then `gh secret delete NAME`.
   - `rk doctor`: the deploy line is OK.

### homelab-cluster

`main` only, its own `main` ruleset, and its own `commit-style`, `public-guard` and `sops-guard` checks. Flux pulls
`main`, so `live` would fit, but the owner chose `main-only` to match how HomeLab runs. Every merge still deploys; a
release is only a changelog and a tag.

1. On a branch, write `.repo-kit.toml` with `[checks].required = ["commit-style", "public-guard", "sops-guard"]` and
   `pr_title = "not-conventional"`, then `rk install --profile main-only`. Leave none of the three out: deleting the
   old ruleset in step 4 stops requiring any check that isn't listed.
2. In the same PR:
   - `commit-style` stops checking the PR title, and the checkouts set `persist-credentials: false` (zizmor);
   - Renovate gets a plain `prTitle`, `gitIgnoredAuthors` with gth-pr-bot's address (or its base merges make Renovate
     stop updating the PR), and a rule that leaves repo-kit's pin to `rk upgrade`.
3. Before it merges: give both Apps access to the repo and run `rk configure`, so the first `release` run finds its
   key.
4. After it merges: `rk github apply`, then delete the old `main` ruleset, which the diff lists as left alone.

## `doctor`

```
[OK]   git 2.47 / gh 2.63 / sops 3.10 / Python 3.12
[OK]   .repo-kit.toml valid (profile dev-main, version 1.4.0)
[OK]   user config valid
[OK]   credentials file: gth-pr-bot, gth-release-bot
[OK]   managed files: 9 in sync, 0 drifted
[WARN] override in use: CHANGELOG.md is unmanaged
[OK]   plugin: repo-kit is in .claude/settings.json
[OK]   commit signing: git signs commits here (ssh)
[OK]   base branch: origin/dev exists
[OK]   gth-pr-bot: labels, Client ID variable present, private key in environment gth-pr-bot (branch dev only), key fingerprint matches
[OK]   gth-release-bot: Client ID variable present, private key in environment gth-release-bot (branch main only), key fingerprint matches
[SKIP] Apps installed and token mint
[OK]   repo settings and rulesets match: repo-kit: dev, repo-kit: main, repo-kit: tags
[SKIP] repo settings
[WARN] 1 stale worktree
       ~/dev/wt/GreenMachine582-photo-ledger/fix-x-1a2b3c (fix/x: PR #41 merged)
       remove each with `rk wt done <branch>`
```

It writes nothing and doesn't fetch, so remote branches are as of the last `git fetch`. One line per check, with the
command that fixes it underneath. It exits 1 if any line is `[FAIL]`; `[WARN]` and `[SKIP]` don't fail it.

`rk doctor --json` runs the same checks and prints one [`rk/1` envelope](api.md) instead, with nothing else on stdout,
for tools that read many repos. The exit code is the same. The `result` is
[doctor.json](../src/repo_kit/schemas/doctor.json):

```json
{"schema": "rk/1", "command": "doctor", "ok": true, "changed": [], "errors": [],
 "result": {"checks": [{"id": "plugin", "name": "plugin: repo-kit is in .claude/settings.json", "status": "OK", "detail": ""}]}}
```

`ok` is false only when a check is `FAIL`, and then `errors` has one `doctor_failed` entry per failed check. `id` is a
stable kebab-case slug (`tools`, `repo-config`, `files`, `app-gth-pr-bot`, `override-<path>`, ...), unique within a
document: key on it, since `name` is the line's text and carries versions and counts. `status` is `OK`, `WARN`,
`FAIL` or `SKIP`; `detail` is the lines under the name joined with newlines (empty if none). Checks keep the report's order.

If doctor can't start (not a git repo, no `origin`), the envelope has `ok` false, a `null` `result` and the reason in
`errors`, still on stdout with exit code 1.

| Check | `[FAIL]` or `[WARN]` when |
|---|---|
| Tools | FAIL: Git, gh or Python is below its minimum. WARN: gh isn't installed (`sync` and `install` work without it), or sops is missing or too old (only `configure` and `secrets` need it) |
| `.repo-kit.toml` | FAIL: missing, an unknown key or a bad value, or `version` empty or not `X.Y.Z`. WARN: the pin isn't this rk's release, and the files check is skipped until `rk upgrade`. When this rk is older than the pin, the detail says to install the pinned rk |
| User config | FAIL: an unknown key, a leftover `[pr_bot]` table (the error names the migration), or a synced `worktree_root` |
| Credentials file | WARN: `secrets_file` is unset or missing, this machine can't decrypt it, or the Client ID or key of an App this repo uses is missing (`rk secrets …`; gth-pr-bot isn't needed when update-prs is disabled), and the Client ID and key comparisons below are skipped. Also WARN when a sync conflict copy such as `secrets.sops-DESKTOP-AB12.json` sits beside the file: merge the two and delete the copy ([github-app.md](github-app.md#conflict-copies)) |
| Managed files | FAIL: a file is missing, differs from the render, was edited by hand, or the lock is stale: the same test as `rk sync --check`. WARN: a lock entry is no longer a template |
| App key age | WARN: an App's key was stored (`rk secrets set-app`) more than `key_max_age_days` ago (365 by default; [configuration.md](configuration.md#user-config-configrepo-kitconfigtoml)): rotate it ([github-app.md](github-app.md#rotating-a-key)). SKIP, never FAIL, when no date is recorded (an entry stored by an older rk): `set-app` again starts the clock. JSON id `key-age` |
| rk on PATH | WARN: the first `rk` on PATH isn't the one `uv tool install` put in `uv tool dir --bin`, such as an activated venv shadowing it; the detail names both paths. JSON id `rk-path`. Skipped when there is no uv or no uv-installed rk |
| Overrides | WARN: each `unmanaged` file. A file that is a reusable workflow (it has a `workflow_call:` trigger) is OK instead: a caller never is one, so the override can only be repo-kit's own, where the callers' paths are the workflows themselves |
| Plugin | WARN: `.claude/settings.json` lacks the repo-kit marketplace or plugin (`rk install`) |
| Base branch | FAIL: origin has no profile base branch, asked live with `git ls-remote` (the last fetch when origin can't be reached). The detail names the recovery: `rk install` recreates it from the release branch |
| gth-pr-bot, gth-release-bot | FAIL, per App: a label (gth-pr-bot only), the Client ID variable, the App's environment or the key secret in it is missing, the environment lets in another branch than its own, the key is still a repo-level secret that any pushed branch can read ([github-app.md](github-app.md#where-the-keys-live)), or the variable isn't the credentials file's Client ID (`rk configure`); or the key fingerprint variable names another key than the credentials file's, so the secret holds an older key (`rk configure --replace-key`). WARN: the secret is set but its fingerprint variable is missing, so rk can't tell which key it holds (`rk configure --replace-key`). gth-pr-bot is skipped when update-prs is disabled, and gth-release-bot in a `live` repo, which cuts no releases |
| Deploy environment | `live` with `[deploy]` only. FAIL: the environment is missing, or a branch other than `main` may use it (`rk configure`). WARN: a `[deploy].secrets` name is a repo-level secret, or missing from the environment; the detail names the `gh secret` commands. JSON id `deploy-environment` |
| Repo settings and rulesets | WARN: a setting or a `repo-kit: …` ruleset is missing or differs from the config, with the same lines as `rk github diff` (`rk github apply`); or the API can't be read |
| Worktrees | WARN: a worktree under `worktree_root` whose PR is merged or closed (`rk wt done`) |

Still to come: the latest release next to the pin. Whether the Apps are installed and their token mints work can't be seen from a local run: confirm
the installs at https://github.com/settings/installations and run the update-prs caller with dry-run ticked.

Minimum versions, checked by `doctor`: Git 2.38+ (`git.MIN_GIT`; every `rk wt` command checks it too), gh 2.40+, sops 3.10+
(`credentials.MIN_SOPS`), Python 3.12+.

## `status`

`rk status` is read-only, writes nothing and doesn't fetch. It runs doctor once and puts three things side by side:

```
GreenMachine582/photo-ledger
Pin: 1.4.0 (this rk 1.4.0)

Worktrees:
  BRANCH       PR         LOCAL                      PATH
  feat/api-v2  #12 open   clean                      ~/dev/wt/GreenMachine582-photo-ledger/feat-api-v2-1a2b3c
  fix/typo     #9 merged  1 uncommitted, 2 unpushed  ~/dev/wt/GreenMachine582-photo-ledger/fix-typo-4d5e6f

Doctor: 14 checks: 11 OK, 2 WARN, 0 FAIL, 1 SKIP
  [WARN] override in use: CHANGELOG.md is unmanaged (override-changelog-md)
  [WARN] 1 stale worktree (worktrees)
```

The worktree rows are [`rk wt list`](worktrees.md#-rk-wt-list), from the same code. Doctor's lines are its checks'
labels and ids; only `WARN` and `FAIL` are named. The pin line says so when `.repo-kit.toml` names another release than
this rk (`rk upgrade` moves it). It exits 1 only if a doctor check is `FAIL`.

`rk status --json` prints one [`rk/1` envelope](api.md) and nothing else; its `result`
([status.json](../src/repo_kit/schemas/status.json)) holds the same data, and `errors` has one `doctor_failed` entry
per failed check:

```json
{"repo": "GreenMachine582/photo-ledger",
 "pin": {"version": "1.4.0", "rk": "1.4.0", "matches": true},
 "worktrees": [{"branch": "fix/typo", "path": "...", "pr": {"number": 9, "state": "merged"},
                "pr_known": true, "uncommitted": 1, "unpushed": 2}],
 "worktrees_note": "",
 "doctor": {"counts": {"OK": 11, "WARN": 2, "FAIL": 0, "SKIP": 1},
            "problems": [{"id": "worktrees", "name": "1 stale worktree", "status": "WARN", "detail": "..."}]}}
```

`pr` is `null` with no PR, or when `pr_known` is false (origin isn't on GitHub, or `gh` failed: `worktrees_note` says
why). `uncommitted` is `null` when the folder is gone. `problems` has the same fields as a [`doctor --json`](#doctor)
check. If status can't start (not a repo, no origin, a bad config), `ok` is false and `result` is `null`, with exit
code 1.

## 🏷️ Versioning

- repo-kit itself: release-please, immutable `vX.Y.Z` tags, no floating `v1`. It manages its own repo with `rk`:
  the `.gitignore` block, the CONTRIBUTING blocks, `release-please-config.json` and the manifest are rendered and
  checked by `pr-checks / managed-files` like anywhere else. Its callers can't be generated, because their paths are
  the reusable workflows themselves, so `.repo-kit.toml` marks those three `unmanaged` and hand-written callers
  (`pr-checks-self.yml`, `keep-prs-current.yml`, `release-self.yml`) run them locally: every PR tests its own
  workflows. `doctor` shows the three overrides as OK, since each of those files is a reusable workflow.
- **One pin per consumer:** `version` in `.repo-kit.toml`. Every generated caller uses `@v<version>` and passes that
  same version to the engine. Bumping the pin is always `rk upgrade`, so callers, managed files and rulesets move
  together.
- **An older rk refuses.** An rk older than the pin can't know what that release expects (a newer release may add
  ruleset rules, say), so `rk github diff`, `rk github apply`, `rk sync` (with or without `--check`), `rk install` and
  `rk fleet sync --check` stop with "this repo is pinned to X but this rk is Y: install rk X"
  (`uv tool install --force git+https://github.com/GreenMachine582/repo-kit@vX.Y.Z`) instead of reporting a false
  all-clear. A newer rk keeps working with the commands that don't write the pin (`github`), and `sync` asks for
  `rk upgrade`. An unreleased rk (`0.0.0`) warns and goes on. `rk doctor` stays read-only and only WARNs.
- **Dependabot is not used for repo-kit refs.** It would bump `uses:` lines without re-rendering the other files, and
  the drift check would fail. If Dependabot is enabled for other actions, rk adds an `ignore` entry for
  `GreenMachine582/repo-kit`.
- Upgrades are one PR per repo, made with `rk upgrade`. Fanning them out automatically on release is a Future item.
- Breaking changes are `feat!:` with migration notes. `rk upgrade` points to the release notes now and will print the
  notes themselves in Phase 1D.

## Per-repo changes

### photo-ledger

Moves from `main` only to `dev-main` (Phase 2).

1. Finish Phase 0 first: #35 still targets `main`.
2. `rk bootstrap --profile dev-main`:
   - creates `dev` from `main`, and asks before retargeting open PRs to `dev`;
   - sets `dev` as the default branch;
   - creates `.repo-kit.toml`, `.repo-kit.lock`, the caller workflows (`update-prs`, `pr-checks`, `release`),
     `release-please-config.json`, the manifest (seeded from the current `pyproject.toml` version), the `.gitignore`
     block and the four CONTRIBUTING blocks (Branches, with the `dev` diagram; Pull requests; Several PRs at once;
     Releasing).
3. By hand:
   - `next-task` and `open-pr` now come from the repo-kit plugin: delete the repo's own `.claude/skills/next-task` and
     `open-pr`. If it needs more than the defaults, set `[plugin]` in `.repo-kit.toml`: `read` (files `next-task`
     reads), `audit` (rules `open-pr` checks the diff against) and `owner` ([configuration.md](configuration.md#plugin));
   - `CLAUDE.md` gets a short prose note pointing to `.repo-kit.toml`;
   - delete `.github/workflows/release-please.yml` (the managed `release.yml` replaces it). `bootstrap` already set
     `gth-release-bot`'s new variable and secret ([github-app.md](github-app.md#releases-gth-release-bot)).
4. Local clones need `git fetch` and a checkout of `dev`.

### GTH repos

Already `dev-main`. All three are adopted, in the order core → fastapi → ui.

Two PRs per repo, with the owner's steps between them: core#98 and #99, fastapi#114 and #115, ui#153 and #154.

1. **Before:** install `gth-pr-bot` and `gth-release-bot` on the repo.
2. **Adoption PR**, from `rk wt start chore/adopt-repo-kit`:
   - Write `.repo-kit.toml` by hand (profile, pin, `[project]`, `[checks].required` with the repo's own CI jobs,
     `[worktree]`). `rk install` plans the sync before it writes anything, so if a file would be refused it stops
     before seeding the config. `[worktree].setup` installs the same extras the repo's CI does (ui's tests need
     `.[dev,playground]`), or `check` fails in a fresh worktree.
   - Delete GTH's Branches, Pull requests, Chained PRs and Releasing sections from `CONTRIBUTING.md`.
     Repo-specific sections such as *Developing against local GTH repos* and *Rules* stay, outside the markers.
   - `rk sync` takes over each existing file that matches the render and appends the CONTRIBUTING blocks. Where a
     file differs, it refuses with the diff. Run `rk sync --adopt` to go through those one at a time: each is shown
     as a diff and taken over (backed up, then replaced by the render) only after you type `y`. A difference worth
     keeping is settled by hand instead (a config value, or an `[overrides]` entry). The existing manifest is kept
     (seeded). `scripts/use-local-gth.sh` stays the repo's own until the `use-local-gth` extra is built (a Future
     item). Move the blocks above the repo's own sections if they were appended after them.
   - `rk sync` resolves the release's commit and records it in the lock, so the callers are pinned
     `@<sha> # vX.Y.Z`. `rk sync --check` fails until the lock has that commit. Then run `rk install` only to add
     the plugin to `.claude/settings.json`.
   - **Keep `commits.yml`.** The old rulesets still require its `commits` check, so the PR couldn't merge without it.
3. **Owner, after it merges:**
   - `rk configure` sets the Apps' labels, environments, variables and secrets.
   - Check that `rk github diff` creates `repo-kit: dev`, `main` and `tags` and shows nothing unexpected, then run
     `rk github apply`.
   - Delete the old `dev`, `main` and `release tags` rulesets, which the diff lists as left alone. GitHub enforces
     both sets until then. `rk github diff` should then match.
4. **Cleanup PR:**
   - Delete `.github/workflows/commits.yml` (`pr-checks` replaces it) and `.github/workflows/release-please.yml`
     (the managed `release.yml` replaces it).
   - Delete `scripts/apply-rulesets.sh`, `.github/rulesets/*.json` and `.github/repo-settings.json` (`rk github`
     replaces them) and `scripts/prune-branches.sh` (`rk branches prune` replaces it).
   - Point CONTRIBUTING's *Rules* at `.repo-kit.toml` and `rk github`.
   - After it merges, the owner deletes the old `RELEASE_APP_*` secret and variable
     ([github-app.md](github-app.md#releases-gth-release-bot)).
5. **Before the first release**, check for a release that was never published
   ([below](#a-release-pr-merged-but-never-published)).
6. **The first promotion needs the owner's bypass.** Commits made before signed commits came back are unsigned, and
   they block the first `dev` → `main` promotion PR through the `required_signatures` rule. rk never rewrites
   history, so the owner merges that one PR with the `repo-kit: main` ruleset's admin bypass, as a merge commit,
   once every check has passed. Later releases are signed throughout: the release PR and the back-merge are made by
   `gth-release-bot`.

First releases, all on 2026-11-30: core v0.18.0 (core#100, #101), fastapi v0.19.1 (fastapi#116, #117, #118) and
ui v0.21.0 (ui#155, #156, #159).

### A release PR merged but never published

Check before the first release after adoption: is there a merged `chore(main): release X` PR still labelled
`autorelease: pending`? If so, its release was never published, because the old workflow's run failed. release-please
publishes it first, and in photo-ledger GitHub refused that with `Resource not accessible by integration` (HTTP 403).
That refusal also stops the next release PR from being opened. The cause seems to be that the tag would point to
`main` from before adoption, whose workflow files differ from `dev`, the new default branch. `gth-release-bot` has no
Workflows permission, so it can't create that ref, and it shouldn't be given one. Publish it once by hand instead:

1. Set the `repo-kit: tags` ruleset to Disabled. It lets only `gth-release-bot` create `v*` tags.
2. `gh release create vX --target <the release PR's full merge-commit SHA> --title vX --notes-file notes.md`, with
   that version's `CHANGELOG.md` section as the notes. The API refuses a short SHA.
3. `gh pr edit <PR> --remove-label "autorelease: pending" --add-label "autorelease: tagged"`.
4. Set the ruleset back to Active, and check that `rk github diff` matches.
5. Re-run the failed `release` job: it skips vX and opens the next release PR.

### Other repos

PyFinBot and the rest (Phase 4): one `rk bootstrap` each. PyFinBot's `release-please-config.json` has an `extra-files`
entry (`src/pyfinbot/version.py`) that the managed config lacks: before `rk bootstrap`, list it as
`[project].extra_files = [{ path = "src/pyfinbot/version.py" }]` in its `.repo-kit.toml`, so the rendered file keeps it
([configuration.md](configuration.md#projectextra_files)).
