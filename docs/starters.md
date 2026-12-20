[← Back to README](../README.md)

# 🌱 Repo starters

Small, complete projects in `templates/starters/` that a new repo begins from. They came from Mission Control, where
the factory was first sketched; creating and adopting repos lives here, next to `rk bootstrap`.

| Starter | For |
| --- | --- |
| `python-lib` | A Python library: `src/` layout, hatchling, strict mypy, one real test |
| `python-service` | A FastAPI service with `GET /healthz`, and a `Dockerfile` on `python:3.12-slim` (amd64 and arm64) |

Each passes its own `ruff check`, `ruff format --check`, `mypy` and `pytest` once rendered, and has a `ci.yml` (which
also audits the locked dependencies with `uvx pip-audit`, which is not added to them) whose
job is named `test`, the check the branch rulesets require.

## Rendering

`repo_kit.starters.render_starter(kind, dest, name=...)` copies a starter into `dest`, which must be missing or empty,
and returns the files it wrote. It uses `rk sync`'s placeholder rules ([shared-files.md](shared-files.md)):

| Placeholder | Becomes | Example |
| --- | --- | --- |
| `${name}` | The repo and distribution name, kebab-case (`^[a-z][a-z0-9-]*[a-z0-9]$`) | `my-tool` |
| `${package}` | The import name: `name` with `-` replaced by `_` | `my_tool` |

Both are filled in file contents and in path segments (`src/${package}/`). GitHub Actions `${{ ... }}`, `$VAR` and
`${UPPER}` are left as written. `rk new` is the command that uses it ([below](#rk-new)).

## `rk new`

`rk new <name> --starter <kind> [--owner <account>] [--public] [--into <folder>] [--json]` makes a new repo at
`<folder>/<name>` (default: the current folder) and ends with the list of what changed. The repo is private unless
`--public`, and under your own account unless `--owner` says otherwise. GitHub calls go through `github.py`
(`RepoCreator`, and the repo's own client), so tests swap in fakes and never touch a real repo.

1. **Checks.** The name and the starter are validated before anything is made.
2. **Folder.** The starter is rendered into `<folder>/<name>`, which must be missing or empty, and `git init -b main`
   runs there. A folder that is already a checkout of this repo is carried on from.
3. **GitHub repo.** Created empty. If it already exists and the folder has no checkout of it, rk refuses
   (`repo_exists`) instead of using someone else's repo.
4. **First commit.** `uv lock`, then one commit on `main`, pushed. Needs `uv` on the PATH (`uv_missing`, exit 3).
5. **repo-kit.** On `chore/adopt-repo-kit`, rk runs `install`, which creates `dev` from `main`, seeds `.repo-kit.toml`,
   `tasks.toml` and the `TODO.md` block ([adoption.md](adoption.md#install-step-by-step)), and syncs the shared files.
   With a person at the keyboard it runs `bootstrap` instead, which also enrols the Apps. Unattended it can't:
   `configure` handles credentials, so `next_steps` lists `rk configure`.
6. **First PR.** The result is committed and pushed, and a PR into `dev` is opened, so the starter's `ci.yml` and
   `pr-checks` run on it.

Every step looks at what is already there, so after a crash or a second run it does only what is missing; a clean second
run changes nothing. rk never forces a push. **`rk github apply` stays with you**: the last of `next_steps` names it.

With `--json` the document is `command: "new"`, with `owner`, `name`, `starter`, `path`, `url`, `pr`, `configured` and
`next_steps` in `result`. `RK_UNATTENDED` works: `rk new` is not person-only.

## What is not in a starter

- The files `rk bootstrap` manages: the `pr-checks`, `release` and `update-prs` callers, the release-please config,
  `.repo-kit.toml` and `CONTRIBUTING.md`. They are added after rendering, like any adopted repo.
- `uv.lock`: it is generated when the repo is created, so `ci.yml`'s `uv sync --locked` works from the first run.

## Testing

`tests/unit/test_starters.py` renders each starter and checks no placeholder is left. With `RK_SLOW_TESTS=1` it also
runs `uv sync`, ruff, mypy and pytest inside each rendered starter (needs `uv` and the network). CI's
`test (starters)` job runs it that way on PRs into `main` (the dev-to-main PR and release PRs) and on each merge to
`dev`, so a broken starter can't ship.
