[← Back to README](../README.md)

# 🌱 Repo starters

Small, complete projects in `templates/starters/` that a new repo begins from. They came from Mission Control, where
the factory was first sketched; creating and adopting repos lives here, next to `rk bootstrap`.

| Starter | For |
| --- | --- |
| `python-lib` | A Python library: `src/` layout, hatchling, strict mypy, one real test |
| `python-service` | A FastAPI service with `GET /healthz`, and a `Dockerfile` on `python:3.12-slim` (amd64 and arm64) |

Each passes its own `ruff check`, `ruff format --check`, `mypy` and `pytest` once rendered, and has a `ci.yml` whose
job is named `test`, the check the branch rulesets require.

## Rendering

`repo_kit.starters.render_starter(kind, dest, name=...)` copies a starter into `dest`, which must be missing or empty,
and returns the files it wrote. It uses `rk sync`'s placeholder rules ([shared-files.md](shared-files.md)):

| Placeholder | Becomes | Example |
| --- | --- | --- |
| `${name}` | The repo and distribution name, kebab-case (`^[a-z][a-z0-9-]*[a-z0-9]$`) | `my-tool` |
| `${package}` | The import name: `name` with `-` replaced by `_` | `my_tool` |

Both are filled in file contents and in path segments (`src/${package}/`). GitHub Actions `${{ ... }}`, `$VAR` and
`${UPPER}` are left as written. There is no command yet: `rk new` is planned (see [TODO.md](../TODO.md)).

## What is not in a starter

- The files `rk bootstrap` manages: the `pr-checks`, `release` and `update-prs` callers, the release-please config,
  `.repo-kit.toml` and `CONTRIBUTING.md`. They are added after rendering, like any adopted repo.
- `uv.lock`: it is generated when the repo is created, so `ci.yml`'s `uv sync --locked` works from the first run.

## Testing

`tests/unit/test_starters.py` renders each starter and checks no placeholder is left. With `RK_SLOW_TESTS=1` it also
runs `uv sync`, ruff, mypy and pytest inside each rendered starter (needs `uv` and the network). CI's
`test (starters)` job runs it that way on PRs into `main` (the dev-to-main PR and release PRs) and on each merge to
`dev`, so a broken starter can't ship.
