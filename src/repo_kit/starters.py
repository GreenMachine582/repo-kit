"""Repo starters: small, complete projects in `templates/starters/` that a new repo begins from.

`render_starter` copies one into an empty directory, filling `${name}` and `${package}` in file
contents and path segments with the same placeholder rules as `rk sync`. repo-kit's own files
(callers, release config, `.repo-kit.toml`) are not in a starter: `rk bootstrap` adds them after.
See docs/starters.md.
"""

from __future__ import annotations

import re
from pathlib import Path

from repo_kit import files
from repo_kit.errors import RkError

NAME_RE = re.compile(r"^[a-z][a-z0-9-]*[a-z0-9]$")


def starters_root() -> Path:
    return files.templates_root() / "starters"


def kinds() -> list[str]:
    """The starter names available, sorted."""
    return sorted(p.name for p in starters_root().iterdir() if p.is_dir())


def render_starter(kind: str, dest: Path, *, name: str) -> list[Path]:
    """Copy starter `kind` into `dest`, filling `${name}` and `${package}`; return what it wrote.

    `dest` must be missing or empty. `name` is the repo and distribution name, kebab-case; the
    package (import) name is `name` with `-` replaced by `_`.
    """
    if not NAME_RE.fullmatch(name):
        raise RkError(f"invalid name {name!r}: use lowercase letters, digits and hyphens")
    src = starters_root() / kind
    if "/" in kind or "\\" in kind or kind in {"", ".", ".."} or not src.is_dir():
        raise RkError(f"unknown starter {kind!r}; available: {', '.join(kinds())}")
    if dest.exists() and (not dest.is_dir() or any(dest.iterdir())):
        raise RkError(f"destination {dest} is not empty")

    variables = {"name": name, "package": name.replace("-", "_")}
    written: list[Path] = []
    for path in sorted(src.rglob("*")):
        if not path.is_file() or "__pycache__" in path.parts:
            continue
        rel = path.relative_to(src)
        label = f"templates/starters/{kind}/{rel.as_posix()}"
        target = dest.joinpath(*(files.render(part, variables, label) for part in rel.parts))
        target.parent.mkdir(parents=True, exist_ok=True)
        data = path.read_bytes()
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            target.write_bytes(data)  # binary files are copied as they are
        else:
            target.write_bytes(files.render(text, variables, label).encode("utf-8"))
        written.append(target)
    return written
