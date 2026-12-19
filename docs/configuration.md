[← Back to README](../README.md)

# ⚙️ Configuration

Two files. Unknown keys in either are errors, and `rk doctor` validates both.

## Repo config: `.repo-kit.toml`

Committed. The single input to everything rk generates or applies. A repo without one gets every default shown
below (`profile = "dev-main"`, no setup or check, `env_dirs = [".venv"]`), except `rk github`, which refuses to run
without one ([rulesets.md](rulesets.md#commands)). `rk install` seeds it with `version`, `profile` and
`[project]` ([adoption.md](adoption.md#install-step-by-step)), and from then on it belongs to the repo (`seeded`
mode: rk never rewrites it, except `rk upgrade` changing `version`). An rk older than `version` refuses the commands
that compare against it ([adoption.md](adoption.md#versioning)).

```toml
version = "1.4.0"                 # the ONE pin; every generated caller uses it
profile = "dev-main"              # or "main-only": one trunk, `main` (see Profiles below)

[project]
name = "greentechhub-core"
release_type = "python"           # release-please release type
extra_files = [                   # other files release-please bumps: its `extra-files` (see below)
  { path = "src/greentechhub_core/version.py" },
  { type = "toml", path = ".repo-kit.toml", jsonpath = "$.version" },
]

[checks]
required = ["test"]               # this repo's own CI jobs that rulesets must require
pr_title = "not-conventional"     # or "conventional" (for squash-merge repos); also picks the CONTRIBUTING text
commit_header_max = 100

[release]
enabled = true                    # cut releases; unset = the profile's default (dev-main on, main-only off)
app = "gth-release-bot"           # the only actor allowed to create v* tags; bypasses dev for the back-merge
app_id = 5058502                  # that App's numeric ID, for the rulesets' bypass lists
back_merge = true                 # merge main back into dev after a release (dev-main only)

[rulesets]
require_signatures = true         # signed commits on the long-lived branches; false for a repo with no signing set up

[update_prs]
enabled = true
skip_labels = ["no-auto-update", "wip"]
conflict_label = "needs-merge"

[worktree]
setup = ["uv venv", "uv pip install -e .[dev]"]
check = "./scripts/check.sh"
env_dirs = [".venv"]

[tasks]
file = "tasks.toml"               # the task file: a plain relative path from the repo root
render = ""                       # "" = none; else a file with a generated tasks block, such as "TODO.md"
stale_days = 90                   # warn on an open or blocked task not edited for this long; 0 = off
idle_claim_days = 14              # warn on a task in progress whose branch hasn't moved for this long; 0 = off
release_every = 5                 # warn release_due at this many feat/fix commits since the latest tag; 0 = off

[plugin]
read = ["CLAUDE.md", "docs/architecture.md"]   # files next-task reads before it plans
audit = ["No source writes outside executor.py"]  # rules open-pr audits the diff against
owner = "lead"                    # next-task takes tasks for lead (and any), you, or any

[extras]
use_local_gth = true
gth_packages = ["greentechhub-core", "greentechhub-fastapi"]

[overrides]                       # escape hatch, used sparingly; doctor lists any in use
# files.".github/workflows/release.yml" = "unmanaged"
```

| Key | Used by |
|---|---|
| `version` | Every generated caller (`@v<version>`), the engine version CI runs, `rk upgrade`. See [adoption.md](adoption.md#-versioning) |
| `profile` | Templates (`templates/profiles/<profile>/`), the default base for `wt start`, rulesets and settings |
| `[project]` | `release-please-config.json` (`release_type`, `name`, `extra_files`), the manifest |
| `[checks]` | `pr-checks` and the required checks in the rulesets ([checks-and-release.md](checks-and-release.md)) |
| `[release]` | Whether the repo releases (`enabled`): `release.yml`, the release-please files, the tags ruleset and gth-release-bot |
| `[rulesets]` | The branch rulesets: `require_signatures` adds the signed-commits rule ([rulesets.md](rulesets.md)), and `doctor` checks that git here signs |
| `[update_prs]` | `update-prs` ([pr-updates.md](pr-updates.md)) |
| `[worktree]` | `wt start` (`setup`), `wt sync` (`check`), `wt done` (`env_dirs`) ([worktrees.md](worktrees.md)) |
| `[tasks]` | `rk tasks` reads `file`, and `rk tasks render` writes the block in `render`. Spelling out the table also makes `pr-checks / tasks` a required check ([tasks.md](tasks.md)) |
| `[plugin]` | The `next-task` and `open-pr` skills of the repo-kit plugin ([worktrees.md](worktrees.md)) |
| `[extras]` | Opt-in templates. `use_local_gth` is accepted, but adds nothing until the `use-local-gth` extra is built (a Future item) |
| `[overrides]` | Per-file ownership changes. A file set to `unmanaged` is left alone; `doctor` warns about each one |

### Profiles

The branch model. It is picked once, by `rk install --profile` (or by hand in `.repo-kit.toml`), and `dev-main` stays
the default. Switching later is an edit and an `rk sync` ([adoption.md](adoption.md#switching-profile)).

| | `dev-main` (default) | `main-only` |
|---|---|---|
| Long-lived branches | `dev` (default branch, PR base) and `main` (releases only) | `main` alone: the default branch, the base of every PR |
| Releases | Always: a `dev` → `main` PR, then release-please on `main`, then a back-merge into `dev` | Off unless `[release].enabled = true`: then release-please on `main`, and no back-merge |
| Rulesets | `repo-kit: dev`, `repo-kit: main`, `repo-kit: tags` | `repo-kit: main`, plus `repo-kit: tags` with releases |
| Apps | gth-pr-bot (on `dev`), gth-release-bot (on `main`) | gth-pr-bot, plus gth-release-bot with releases, both on `main` |
| For | Libraries and services that others pin by tag | Trunk-only repos, such as infrastructure (HomeLab, homelab-cluster) |

`[release].enabled = false` with `dev-main` is an error (its `main` only takes releases), and so is
`[release].back_merge = true` with `main-only` (there is no second branch).

### `[tasks]`

| Key | |
|---|---|
| `file` | The task file, default `tasks.toml`. A plain relative path from the repo root: no `..`, absolute path, pattern or `:`, and not `.git` (the rule `[worktree].env_dirs` uses) |
| `render` | A file whose tasks block (`<!-- >>> repo-kit: tasks -->` … `<!-- <<< repo-kit: tasks -->`) `rk tasks render` keeps in sync with the task file; `""` (the default) means none. The same path rule, and it can't be the task file, `CHANGELOG.md` or `.repo-kit.toml`. Text outside the block is never touched |
| `stale_days` | Days an open (`ready` or `waiting`) or `blocked` task can go unedited in the task file before `stale_task` warns; default 90, `0` turns it off ([tasks.md](tasks.md#staleness)) |
| `idle_claim_days` | Days a task's branch can go without moving before `idle_claim` warns; default 14, `0` turns it off |
| `release_every` | How many `feat` and `fix` commits since the latest tag make `rk tasks check` warn `release_due`; default 5, `0` turns it off ([tasks.md](tasks.md#lifecycle)) |

In the task file, a phase also takes an optional `summary` (Markdown, rendered under its heading), next to `title`,
`order`, `done_when` and `parked` ([tasks.md](tasks.md#format)).

With no `[tasks]` table and no file, `rk tasks` reports "no task file" and exits 0. A `[tasks]` table that points at
a missing file is an error (`task_file_missing`). See [tasks.md](tasks.md).

### `[plugin]`

| Key | |
|---|---|
| `read` | Files `next-task` reads before it plans; default `["CLAUDE.md"]`. Plain relative paths (the `[tasks]` rule) |
| `audit` | Rules `open-pr` checks the diff against, one sentence each, such as "No source writes outside `executor.py`"; default none. Free text, which the skill reads: it is not run as a command |
| `owner` | Whose tasks `next-task` takes, passed to `rk tasks next --owner`: `lead` (default, which includes `any`), `you` or `any` |

Both skills only read this table. It doesn't make `pr-checks / tasks` required, unlike `[tasks]`.

### `[project].extra_files`

Files release-please updates in the release PR, next to the one its release type knows (`pyproject.toml`, say). Each
entry becomes an `extra-files` entry in the managed `release-please-config.json`; empty by default, which leaves
the key out.

| Key | |
|---|---|
| `path` | Required. A plain relative file path from the repo root: no `..`, absolute path or `*` pattern |
| `type` | `generic` (the default), `json`, `toml` or `yaml` |
| `jsonpath` | Where the version is, such as `$.version`. Required for `json`, `toml` and `yaml`; not allowed for `generic` |

A `generic` file holds an `x-release-please-version` marker comment on the line that carries the version, such as
`__version__ = "1.2.3"  # x-release-please-version`. Unknown keys in an entry are errors, like anywhere else.

repo-kit lists `.repo-kit.toml` and `.repo-kit.lock` (both `$.version`) for itself, see
[checks-and-release.md](checks-and-release.md#release-please-configjson-and-the-manifest). A consumer doesn't need
that: its pin is repo-kit's version, not its own.

## User config: `~/.config/repo-kit/config.toml`

Per machine, never committed. The same path on every OS; set `REPO_KIT_CONFIG` to use another file. Missing means
the defaults. In a container, mount the file read-only, set `REPO_KIT_CONFIG` to it and set `worktree_root`: see
[containers.md](containers.md).

```toml
worktree_root = "~/dev/wt"
secrets_file = "~/OneDrive/repo-kit/secrets.sops.json"   # the Apps' credentials, sops + age encrypted
key_max_age_days = 365           # `doctor` warns when an App key was stored longer ago than this

[fleet.repos]                     # what `rk fleet` runs on: owner/name = this machine's checkout
"GreenMachine582/PyFinBot" = "~/dev/PyFinBot"
```

`[fleet.repos]` keys must be `owner/name`; see [fleet.md](fleet.md). `worktree_root` must not be inside OneDrive or any other synced folder: rk refuses one under a `OneDrive*`, Dropbox
or iCloud folder. `secrets_file` may be, since it's encrypted. The age key that decrypts it must not be; `rk secrets`
refuses one that is. `rk secrets init` writes the `secrets_file` line, creating this file if needed. See
[github-app.md](github-app.md#credentials-sops--age).

The old `[pr_bot]` table is an error that names the migration
([github-app.md](github-app.md#moving-from-pr_bot)).

## Worktree-local: `.repo-kit.local.toml`

Gitignored, written into a worktree by `rk wt start --link`. It holds the explicit paths of linked GTH packages. See
[worktrees.md](worktrees.md#-local-gth-mode).
