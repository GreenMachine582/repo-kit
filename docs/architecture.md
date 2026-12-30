[← Back to README](../README.md)

# 🏗️ Architecture

```
                         rk (Python engine, stdlib only)
          /                        |                              \
  Worktree side (local)     PR side (Actions)             Repo setup side
  wt start / sync / done    update-prs reconcile          sync (files) · github apply (rulesets, settings)
  plugin skills call it     reusable workflows call it    doctor · install · upgrade
```

One engine serves three sides. Claude sessions reach it through the plugin's skills, CI through reusable workflows,
and people through the `rk` command.

## Call, don't copy

Shared logic goes to the cheapest place that keeps one copy:

| Kind of thing | Where it lives | What the consumer holds |
|---|---|---|
| CI logic (checks, release, PR updates) | Reusable workflows in repo-kit | A thin caller workflow, generated |
| Scripts (`apply-rulesets.sh`, `prune-branches.sh`) | `rk` commands | Nothing |
| GitHub-side config (rulesets, repo settings) | Built by `rk` from the profile and config, applied by API | Nothing; drift reported by `doctor` |
| Files that must physically be in the repo (`release-please-config.json`, `.gitignore` lines, CONTRIBUTING sections; `use-local-gth.sh` is a Future item) | Templates in repo-kit | The rendered file, tracked in `.repo-kit.lock` |
| Repo-specific state (`CHANGELOG.md`, release manifest, app code) | The consumer | Never touched after creation |

## Engine

Python, standard library only, 3.12+:

| Need | Module |
|---|---|
| Config | `tomllib` |
| Placeholders | `string.Template` (`${var}` only) |
| Rulesets and settings | `json`, built from Python dicts |
| Windows-safe paths and processes | `pathlib`, `subprocess` with argument lists |
| CLI | `argparse` |
| Scenario tests | pytest (dev only) |

Anything conditional in a template is handled by **profile directories** (`templates/profiles/dev-main/…`) or built
in code. No Jinja and no extra dependency.

## Distribution

| Where | How |
|---|---|
| Claude plugin | Skills, one SessionStart hook (`rk memory show --hook`, [memory.md](memory.md)) and the public memory layer. They call the `rk` on `PATH` (the standalone install below), so the engine exists once per machine |
| Standalone | `uv tool install git+https://github.com/GreenMachine582/repo-kit@vX.Y.Z` puts `rk` on your `PATH` |
| CI | Reusable workflows check out repo-kit at the version the caller passes in |

## Layout

```
repo-kit/
├── .github/workflows/
│   ├── update-prs.yml            # reusable: keep PRs current                       (Phase 1B)
│   ├── pr-checks.yml             # reusable: commits, pr-title, managed-files drift, zizmor (Phase 1D)
│   ├── release.yml               # reusable: release-please + back-merge            (Phase 1D)
│   ├── pr-checks-self.yml        # this repo's own callers, written by hand: the generated
│   ├── keep-prs-current.yml      #   callers' paths are the reusable workflows here, so
│   ├── release-self.yml          #   these run them locally (`uses: ./…`)
│   └── ci.yml                    # this repo's own CI: tests, lint, plugin validation
├── .claude-plugin/marketplace.json
├── plugins/repo-kit/
│   ├── .claude-plugin/plugin.json
│   ├── hooks/hooks.json          # SessionStart: rk memory show --hook
│   ├── memory/global/*.md        # the public memory layer (docs/memory.md)
│   └── skills/{worktree-start,worktree-sync,worktree-done,next-task,open-pr}/SKILL.md
├── src/repo_kit/                 # see the module table
├── templates/
│   ├── common/                   # every repo: callers, .gitignore block
│   ├── profiles/dev-main/        # dev + main, back-merge, the release files, the CONTRIBUTING blocks (default)
│   ├── profiles/main-only/       # one trunk, main: the release files (no back-merge), the CONTRIBUTING blocks
│   ├── profiles/live/            # one trunk, main, which is what runs: no releases, the CONTRIBUTING blocks
│   ├── extras/use-local-gth/     # opt-in per repo (Future: no templates yet)
│   └── starters/                 # whole projects a new repo begins from; not a sync layer
├── tests/{unit,scenarios}/
├── docs/
├── pyproject.toml  CHANGELOG.md  README.md
├── .repo-kit.toml  .repo-kit.lock   # rk manages its own repo too (dogfood)
└── release-please-config.json  .release-please-manifest.json  CONTRIBUTING.md   # partly rendered by rk
```

| Module | Responsibility | Phase |
|---|---|---|
| `cli.py` | The `rk` command tree | 1A |
| `config.py` | `.repo-kit.toml` and user config | 1A |
| `git.py` | `git` subprocess wrappers | 1A |
| `github.py` | PRs, labels, comments, rulesets, settings through `gh api`; faked in scenarios | 1A, 1B |
| `worktree.py` | `wt start / sync / done` | 1A |
| `reconcile.py` | `update-prs` | 1B |
| `files.py` | `sync`: render, lock, ownership modes, drift | 1C |
| `bootstrap.py` | `install`, `configure`, `bootstrap`, `upgrade` | 1C |
| `doctor.py` | Read-only health check | 1C (rulesets and settings: 1D) |
| `checks.py` | Commit and PR title rules | 1D |
| `rulesets.py`, `settings.py` | Build the rulesets and repo settings, and diff them against GitHub | 1D |
| `github_config.py` | `github diff / apply`: read, diff, back up, apply | 1D |
| `branches.py` | `branches prune` (replaces `prune-branches.sh`) | 1D |
| `credentials.py` | The Apps' credentials in a sops + age file, `rk secrets`; sops faked in tests | 1D |
| `starters.py` | Render a repo starter into an empty directory (for `rk new`) | Repo creation |
| `new.py` | `rk new`: GitHub repo, starter, first commit, install, first PR | Repo creation |
| `memory.py` | `rk memory show / check`: compose the memory layers for a session ([memory.md](memory.md)) | Memory |

## Consumers: Mission Control

Mission Control (MC) drives rk as an agent API. It never reads rk's files or parses its text: it runs a command with
`--json` and reads the `rk/1` envelope ([api.md](api.md)), from a Linux container with its own clone
([containers.md](containers.md)).

| MC does this | By running | Notes |
|---|---|---|
| Turn a brief into a repo | `rk new <name> --starter <kind> --json` | Creates the GitHub repo, renders the starter, locks it, commits `main`, creates `dev`, installs repo-kit on `chore/adopt-repo-kit` and opens the first PR ([starters.md](starters.md#rk-new)). MC then writes the first tasks into the seeded `tasks.toml` |
| Pick the next piece of work | `rk tasks next --json` | The `ready` task for an owner, with its branch and start command ([tasks.md](tasks.md)) |
| Give an agent a branch | `rk wt start --task <id> --json` | One worktree per task; the task becomes `in_progress` from its branch alone |
| Hand the work over | `rk wt publish --json`, then `rk wt done --json` | `wt publish` only on the Commander's approval, with MC's App token in `GH_TOKEN`: workers hold no push credentials or signing key, and GitHub signs what the App publishes ([worktrees.md](worktrees.md#-rk-wt-publish-branch)) |

Every MC agent runs with `RK_UNATTENDED=1` ([api.md](api.md#unattended-mode)), so rk never waits on a person: a question
becomes `needs_person`, the `wt done` overrides are rejected with `unattended_override`, and the person-only commands
(`configure`, `bootstrap`, `secrets`, `github apply`) are refused with `person_only`. So under MC, `rk new` only
installs repo-kit, and its `next_steps` hand `rk configure` and `rk github apply` to the owner. MC never runs them.

## Constraints carried over

These come from GTH's `CONTRIBUTING.md` and shape everything rk does:

| Existing rule | Consequence |
|---|---|
| Merge commits only; don't rewrite a branch others depend on | The bot and `wt sync` merge only. Rebase is a Future item |
| Every commit conventional; PR title must **not** be conventional (merge-commit model) | `pr-checks` enforces both, with the title rule set per repo |
| PR base is the default branch (`dev`, or `main` in main-only and live), a feature branch (chains), or `main` for release PRs | Always use the PR's live `base.ref`; the branch model is a per-repo **profile** (`dev-main` by default, `main-only` or `live`) |
| `v*` tags never move; only `gth-release-bot` creates them | Exact pins, by commit as well as `vX.Y.Z` (recorded in the lock by `rk upgrade`, checked by `doctor`); the tag ruleset names that App as the only creator |
| Admin can merge past failing checks (logged); nobody pushes straight to `dev`/`main` | Kept as-is in the generated rulesets |
| CI and production never use local GTH mode | Worktree cleanup undoes links |
| release-please owns version bumps and `CHANGELOG.md` | rk never writes either (ownership modes) |

## Key decisions

| Decision | Choice | Why | Rejected |
|---|---|---|---|
| Bot identity | GitHub App | Its pushes trigger CI, and its permissions are scoped per repo | PAT: tied to a person, broad scope |
| Which App | A separate `gth-pr-bot` | Keeps release powers (tags) apart from PR housekeeping | Reusing `gth-release-bot` |
| Worktree root | `~/dev/wt`, per-machine config | Never OneDrive: venvs and Git internals don't survive syncing | Inside the repo, or a synced folder |
| Worktree engine | Own engine, thin skills | Same behaviour for people, Claude and CI; branch naming, setup and links in one place | Claude's built-in worktrees |
| Shared rulesets and checks | In scope, applied by API from one definition | The copies were drifting; one definition makes check names and rulesets match | Copying JSON and scripts into each repo |
| Updating a branch | Merge only | Branches can be shared and chained; history is never rewritten | Rebase (Future, private branches only) |
| Conflicts | Flagged once, resolved locally | A wrong automatic resolution is worse than a label | Auto-resolve (Future: local first, CI `suggest` only) |
| Config contract | `.repo-kit.toml` + per-machine user config | One committed input for everything generated or applied | Settings spread across workflows and scripts |
| Work in progress | Drafts, plus `wip` for ready PRs under rework | Uses GitHub's own signal; no bot races with an active session | A label only |
| Scheduled runs | None for now | Every run reconciles everything, so a missed event is caught by the next one | A daily safety net (Future) |
| Version pinning | One `version` in config; `rk upgrade` | Callers, managed files and rulesets move together | Dependabot bumping `uses:` lines, which breaks the drift check |
| Engine language | Python, stdlib only (3.12+) | Windows-safe, testable, nothing to install beyond Python | Bash: quoting and Windows pain. Extra dependencies: harder to bundle |
| Branch model | `dev-main` by default; `main-only` (one trunk that releases) for repos that release, such as repo-kit and homelab-cluster; `live` (one trunk that is what runs, strict, no releases) for repos whose `main` is deployed | A second branch only earns its keep where releases need a separate approval step; a trunk repo's release approval is merging release-please's PR, and a live repo's deploy approval is merging the PR | One model for every repo; a `dev`-only trunk (HomeLab and homelab-cluster already have only `main`) |
| Releases | The profile alone decides: dev-main and main-only release, live never does | A switch (`[release].enabled`) let a repo be "main-only without releases", which was only dev-main minus files: it kept release-shaped tasks, docs and a non-strict `main`. A profile per purpose leaves no contradicting key | `[release].enabled` (dropped before it shipped) |
| Deploy secrets | `[deploy]`: rk keeps the environment restricted to `main` and checks the named secrets are in it, never moving a value | A repo-level secret is readable by a workflow on any pushed branch; rk can't read secrets, so it names the `gh` commands | rk writing the deploy workflow (each repo deploys differently) |
| Profile switches | By hand: edit `profile`, then `rk sync`; `rk github apply` deletes rk's own stale rulesets after asking | `.repo-kit.toml` is the repo's, and a switch needs an audit only a person can do | A switch command; leaving stale `repo-kit: …` rulesets for a person to delete |
| Name | `repo-kit`: CLI `rk`, package `repo_kit`, config `.repo-kit.toml`, lock `.repo-kit.lock`, markers `# >>> repo-kit: <name>` | Short, describes the scope beyond workflows | `dev-workflows` |

## Risks

| Risk | Mitigation |
|---|---|
| A generated ruleset locks you out or blocks merges | `diff` is the default; `apply` asks; admin pull-request bypass kept; live check in the pilot |
| Required-check names drift from workflow job names | Both generated from one place; the pilot confirms |
| Adoption overwrites GTH's tuned files | `sync` takes over an existing file only if it already matches, and refuses with the diff otherwise; manifest and CHANGELOG are seeded or consumer-owned |
| Managed files edited by hand go unnoticed | `managed-files` check in every PR |
| The bot races an active session | Drafts skipped; non-force pushes; `wt sync` catches up |
| A pushed branch's workflow reads an App key | Keys live in environments only `dev` or `main` may use; update-prs runs on `workflow_run` from the default branch; `doctor` fails on a repo-level key |
| Dropped workflow events | Full reconcile every run |
| An agent discards work during cleanup | Separate overrides per unsafe state; the skill forbids unasked use |
| Windows quirks | Python engine; Windows CI job; `doctor` checks |
| Scope creep | Future items start only after Phase 4 |
