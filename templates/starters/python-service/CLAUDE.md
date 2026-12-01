# ${name}: notes for Claude sessions

Run the checks before each commit:

```sh
uv sync
uv run ruff check .
uv run ruff format --check .
uv run mypy
uv run pytest
```
