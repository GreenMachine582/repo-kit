[← Back to README](../README.md)

# ✅ Checks and release

Two reusable workflows. Each consumer holds only a generated caller pinned to `@v<version>`.

## `pr-checks.yml`

Replaces GTH's `commits` check. Five jobs:

| Job | Checks |
|---|---|
| `commits` | Every commit in the PR is conventional, with a header of at most `commit_header_max`. Merge commits (including bot merges and **Update branch**) are skipped |
| `pr-title` | Also runs `rk check zizmor-reasons` (see [zizmor in consumers](#zizmor-in-consumers)). `not-conventional`: the title must not parse as a conventional commit (stops duplicate changelog lines with merge commits). `conventional`: the title must parse (for squash repos). Release PRs (`release: …`, `chore(main): release …`) and Dependabot's PRs are allowed |
| `managed-files` | `rk sync --check` passes |
| `zizmor` | `zizmor --offline .github/workflows` finds nothing in the repo's own workflows (pinned `zizmor==1.32.0` by hash). Silence a finding on its own line, with a reason ([below](#zizmor-in-consumers)) |
| `tasks` | The task file is valid and its `[tasks].render` file is in sync ([tasks.md](tasks.md)). Passes with "no task file" when the repo has none |

Every repo gets this caller, managed by `rk sync` (`.github/workflows/pr-checks.yml`):

```yaml
on:
  pull_request:
    types: [opened, synchronize, reopened, edited]   # edited: a title change re-runs pr-title
jobs:
  pr-checks:
    uses: GreenMachine582/repo-kit/.github/workflows/pr-checks.yml@v1.4.0
    with:
      ref: v1.4.0
```

A newer push cancels the checks still running for the same PR. The reusable workflow holds no secrets and only
reads (`contents: read`). Each job checks out the consumer and repo-kit at `ref`, and runs rk from source with
`python -P -m repo_kit`. The `-P` matters: without it Python looks in the consumer's checkout first, so a PR could add
its own `repo_kit/` folder and pass its own checks. `tests/unit/test_workflows.py` keeps it there.

| Job | Checks out | Runs |
|---|---|---|
| `commits` | The PR head, with every branch | `rk check commits origin/<base>..<head>`, where `<base>` is the PR's live base (`dev`, or the parent of a chained PR) |
| `pr-title` | The merge ref, for `[checks].pr_title` and the workflows | `rk check zizmor-reasons`, then `rk check pr-title "<title>" --author "<login>"`. The title and the PR author's login reach the step through `env`, never inline |
| `managed-files` | The merge ref: what lands if the PR merges | `rk sync --check` |
| `zizmor` | The merge ref, the consumer only | `zizmor --offline .github/workflows`, no token |
| `tasks` | The merge ref | `rk tasks check --offline`, then `rk tasks render --check`. A `shipped` warning doesn't fail it |

| Input | Default | |
|---|---|---|
| `ref` | (required) | The repo-kit tag to run, the same as the `@v…` pin |
| `managed-files` | `true` | Set to `false` only by repo-kit's own caller (`pr-checks-self.yml`), until it adopts its own files |

On a failure, the job summary says how to fix it.

The rules are implemented once and unit-tested, so the optional local hooks ([below](#the-hooks)) and CI use the
same code:

- `commit-msg` and `commits` use `repo_kit/checks.py`.
- `pre-commit` and `tasks` use the task file's render in `repo_kit/tasks.py`.

### The rules

- **Types:** `feat`, `fix`, `perf`, `build`, `docs`, `refactor`, `test`, `ci`, `chore`, `style`, `revert`. Branch
  names (`rk wt start`) use the same list.
- **Header:** `<type>[(<scope>)][!]: <description>`, in lower case, with one space after the colon and at most
  `[checks].commit_header_max` characters. Git's own `Revert "…"` subject isn't conventional: write `revert: …`.
- **PR titles:** `not-conventional` is matched case-insensitively, so `Feat: x` is refused too. `release: …` and
  `chore(main): release …` pass under either rule.
- **Dependabot:** a PR whose author is `dependabot[bot]` passes either rule. Dependabot copies its
  `commit-message.prefix` into the title, and its commit already passes `commits`. The author comes from the event,
  never from the title, and a `[bot]` login belongs to an App, so no person can claim it. Keep the prefix to a type
  the changelog hides, such as `ci` or `chore(deps)`. A visible type such as `fix(deps)` lists the change twice.
- **Messages:** the hook reads the first line Git will keep. Comment lines and everything below the `commit -v`
  scissors line are ignored. During a merge it passes, as CI skips merge commits.

### Commands

| Command | Does | Exit code |
|---|---|---|
| `rk check commits <range>` | Checks every non-merge commit in the range (`git log --no-merges`), and prints each problem with its short SHA | 1 if any commit fails |
| `rk check commit-msg <file>` | Checks one message file. Run by the `commit-msg` hook | 1 to stop the commit |
| `rk check pre-commit` | Checks the staged task file against the staged `[tasks].render` file. Run by the `pre-commit` hook | 1 to stop the commit |
| `rk check pr-title <title> [--author <login>]` | Checks a title against `[checks].pr_title`. With `--author dependabot[bot]` any title passes | 1 if it breaks the rule |
| `rk commit --message-file <file> [--path <p> ...]` | Checks the message with the same rule, stages each path, then commits the message byte for byte. `--message -` reads it from stdin. See [api.md](api.md#which-commands) | 1 if refused |

### The hooks

`rk install --hooks` writes two hooks:

- **`commit-msg`** runs `rk check commit-msg`.
- **`pre-commit`** runs `rk check pre-commit`.

The `pre-commit` hook stops a commit that carries the task file without its render, or a hand-edited render file
([tasks.md](tasks.md#rendering)). It compares the **staged** versions, so a render left unstaged still
counts as out of sync. It checks only when one of the two files is staged, and does nothing without a `[tasks]`
table. It reads the index only: it never writes or stages a file.

Each hook is written where `git rev-parse --git-path hooks/<name>` points, so `core.hooksPath` and every worktree of
the clone are covered. Each skips its check with a warning if `rk` isn't on `PATH`.

- **Already there and unchanged:** nothing is written.
- **An older rk hook:** it's backed up to `.git/repo-kit/backup/` and replaced.
- **Another tool's hook:** it's never replaced. Install stops before writing any hook, and says which line to add to
  that hook by hand.

Re-running `rk install --hooks` adds a hook that an older rk didn't write.

### zizmor in consumers

`pr-checks / zizmor` audits the repo's own `.github/workflows/*.yml` and nothing else: offline (no token, so the
audits that need GitHub's API don't run), and not composite actions or other folders.

- **Suppress one finding, on its line, with a reason:** `# zizmor: ignore[rule] -- why`. zizmor honours the comment
  with text after the rule list. `rk check zizmor-reasons` (a step of the `pr-title` job, so the zizmor job stays
  free of rk) fails on an ignore with no `-- why`, or no rule at all.
- **No global disables:** `rk check zizmor-reasons` also fails on a `.github/zizmor.yml` with `disable: true`, because
  it hides every later finding of that audit. Config that tunes an audit (such as `unpinned-uses` policies) is fine.
- **Installed by hash.** The job runs `pip install --require-hashes --only-binary :all:` with the sha256 of the
  `manylinux_2_28_x86_64` wheel (what `ubuntu-latest` installs). Dependabot doesn't track it, so bump by hand: get
  the new version's hashes from `https://pypi.org/pypi/zizmor/<version>/json` (`urls[].digests.sha256`, the
  `manylinux_2_28_x86_64` wheel), then change the version in the step name and the pin together with `ZIZMOR_SHA256`
  in the `zizmor` job of `.github/workflows/pr-checks.yml`, which also audits repo-kit's own workflows.

### Check names and rulesets stay in step

Checks from a reusable workflow report as `<caller job> / <called job>`, such as `pr-checks / commits`. Because rk
generates both the caller workflow and the rulesets, the required-check names always match. Required checks are
`pr-checks / commits`, `pr-checks / pr-title`, `pr-checks / managed-files`, plus `pr-checks / zizmor` from a pin of 0.7.0 or later ([rulesets.md](rulesets.md)), plus `pr-checks / tasks` when
`.repo-kit.toml` has a `[tasks]` table, plus whatever `[checks].required` lists from the repo's own CI. The `tasks` job
runs in every caller either way, and passes when there is no task file, so callers need no new input.

## `release.yml`

Wraps the release-please action. `dev-main` repos get this caller, managed by `rk sync`
(`.github/workflows/release.yml`), and so do `main-only` repos, with `back-merge-into: ""` (one branch, nothing to
merge back into). `live` repos cut no releases and get no `release.yml` ([below](#going-live-on-live)):

```yaml
on:
  push:
    branches: [main]
jobs:
  release:
    uses: GreenMachine582/repo-kit/.github/workflows/release.yml@v1.4.0
    with:
      client-id: ${{ vars.GTH_RELEASE_BOT_CLIENT_ID }}
      target-branch: main
      back-merge-into: "dev"            # "" when [release].back_merge = false
    secrets:                            # resolves only in the gth-release-bot environment
      RELEASE_BOT_PRIVATE_KEY: ${{ secrets.GTH_RELEASE_BOT_PRIVATE_KEY }}
```

Both jobs that mint a token name the `gth-release-bot` environment, which only the release branch may use, so a
workflow on any other branch can't read the key ([github-app.md](github-app.md#where-the-keys-live)).

| Input | Default | |
|---|---|---|
| `client-id` | (required) | `gth-release-bot`'s Client ID. Empty fails the run with a pointer to [github-app.md](github-app.md#releases-gth-release-bot) |
| `target-branch` | (required) | The branch releases are cut from: the profile's release branch |
| `back-merge-into` | `""` | The branch to merge the release back into. Empty skips the back-merge |

It runs no rk code, so it checks out no repo-kit and needs no `ref`: the `@v…` pin alone fixes it. Its jobs hold only
`contents: read`. Every write goes through a `gth-release-bot` token: CI runs on the release PR, and only that App
may create `v*` tags. Runs in a repo queue one behind another and are never cancelled.

1. **`release-please`** mints the token and runs release-please on `target-branch`, with the consumer's
   `release-please-config.json` (managed) and `.release-please-manifest.json` (seeded, never overwritten, so adoption
   keeps the current version).
2. **`back-merge`**, only when a release was created and `back-merge-into` is set: merges `main` into `dev` with a
   merge commit, as `gth-release-bot[bot]`, through GitHub's merges API. GitHub makes and signs the commit, so it
   passes a ruleset that requires signed commits, and it merges into `dev` as it is at that moment, so a merge into
   `dev` at the same time can't race it. `gth-release-bot` bypasses the `dev` ruleset for this one merge
   ([rulesets.md](rulesets.md)).
   - If `dev` already contains `main`, nothing is merged.
   - On a conflict, or a refusal, the run fails and its summary says how to recover: open a PR from `main` to `dev`
     and merge it with a merge commit.

### Releasing on `main-only`

There is no release branch: release-please keeps `chore(main): release X.Y.Z` open on `main`, worked out from the
commits merged since the last tag.

1. Feature PRs into `main` show that each change was reviewed and passed its checks. Merging one releases nothing.
2. release-please works out the version and writes the changelog in its PR.
3. That PR runs the full checks, like any PR into `main`: it is opened by gth-release-bot, so the workflows run on
   it. A repo whose CI keeps slow jobs for release candidates (as repo-kit's own `ci.yml` does) tells that PR by its
   head branch, `release-please--…`, never by its base, which every PR shares.
4. A maintainer merges it. That merge is the release approval (not a deployment approval).
5. gth-release-bot tags `vX.Y.Z` and publishes the GitHub Release. It is the only actor that may create `v*` tags,
   and its environment, with the key, is restricted to `main`.

### Going live on `live`

A `live` repo's `main` is what runs, so there is nothing to release: no `release.yml`, no release-please files, no
tags or tags ruleset, no changelog, and no gth-release-bot ([configuration.md](configuration.md#profiles)).

1. Feature PRs into `main` pass their checks, **on a head that is up to date with `main`**: the `repo-kit: main`
   ruleset is strict. update-prs merges `main` into ready PRs when it moves, so they stay mergeable.
2. A maintainer merges one. That merge is the approval to deploy it.
3. What runs follows `main`: the repo's own deploy workflow on a push to `main`, or a system that pulls it (Flux, a
   cron job). rk doesn't write that workflow. `[deploy].environment` gives it an environment only `main` may use,
   for its secrets ([configuration.md](configuration.md#deploy)).
4. To roll back, open a revert PR into `main` and merge it like any other. `main` is never force-pushed, reset or
   deleted, so what runs is always a commit on it.

Done tasks follow the same rule: one is prunable once the commit that marked it done is on `main`
(`prune_after_merge`), and `release_due` never warns ([tasks.md](tasks.md#staleness)).

### `release-please-config.json` and the manifest

`dev-main` and `main-only` repos get both from `rk sync`:

- **`release-please-config.json`** is managed. Only `release-type` (`[project].release_type`), `package-name`
  (`[project].name`) and `extra-files` (`[project].extra_files`) vary, so the version-bump rules are identical in
  every repo. The text is the config GTH repos
  already use, so `rk sync` takes theirs over unchanged.
- **`.release-please-manifest.json`** is seeded: created once, with the version in `pyproject.toml`
  (`[project].version`) or `package.json`, else `0.0.0`, and release-please's from then on. A repo that already has
  one keeps it.

#### `extra_files`, and repo-kit's own pin

`[project].extra_files` ([configuration.md](configuration.md#projectextra_files)) lists files release-please bumps
in the release PR. It's built in code, not templated, so any path stays valid JSON. rk never writes a version
itself (hard rule: release-please owns them), it only tells release-please where else the version lives.

repo-kit needs this for itself. Its own `pr-checks-self.yml` runs the PR's own rk, whose version is the one
release-please just bumped, and `rk sync --check` requires the pin to equal the engine's version. So a release PR
that moves `pyproject.toml` to 0.3.0 while `.repo-kit.toml` still pins 0.2.0 fails `managed-files`. Two entries fix it:

```toml
extra_files = [
  { type = "toml", path = ".repo-kit.toml", jsonpath = "$.version" },
  { type = "json", path = ".repo-kit.lock", jsonpath = "$.version" },
]
```

The lock is listed too because it records the pin it was written at: `--check` calls a lock whose `version` differs
from the pin out of date. Nothing else in the check changes: the lock compares by content, so release-please
re-indenting the JSON doesn't matter, and the seeded `.repo-kit.toml` is never compared beyond its pin. The other
managed files render the same at the new version, because repo-kit's own callers are `unmanaged`
(`pr-checks.yml`, `update-prs.yml`, `release.yml`). `tests/scenarios/test_sync.py` covers this: moving both
versions passes, moving only the pin is drift.

`CHANGELOG.md` is never written by rk: release-please creates it on the first release.

| Commit | Effect |
|---|---|
| `feat` | Minor |
| `fix`, `perf`, `build`, `revert` | Patch |
| Breaking (`!` or `BREAKING CHANGE:`) | Major, or minor below 1.0 |
| `docs`, `test`, `refactor`, `ci`, `chore`, `style` | Hidden from the changelog |

A unit test keeps the changelog sections in step with the commit types in `checks.TYPES` and the table in the
CONTRIBUTING block.

Tags are `vX.Y.Z`, never moved, created only by `gth-release-bot`.
