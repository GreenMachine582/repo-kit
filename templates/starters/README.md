# Repo starters

Small, complete projects a new repo begins from. Each passes its own lint, type and test checks once rendered.
`repo_kit.starters.render_starter(kind, dest, name=...)` renders one; `rk new` (planned) will use it. See
[docs/starters.md](../../docs/starters.md).

| Starter | For |
| --- | --- |
| `python-lib/` | A Python library: `src/` layout, hatchling, one real test |
| `python-service/` | A FastAPI service with `GET /healthz`, plus a multi-arch-friendly `Dockerfile` |

Placeholders are `${name}` (kebab-case repo and distribution name) and `${package}` (the import name), in file
contents and in path segments (`src/${package}/`). These files are not part of `rk sync`'s layers.
