"""The `rk/1` JSON envelope: one document on stdout for a `--json` command. See docs/api.md."""

from __future__ import annotations

import json
from collections.abc import Callable, Sequence
from typing import Any

from repo_kit.errors import Problem

SCHEMA = "rk/1"


def envelope(
    command: str,
    ok: bool,
    changed: Sequence[str],
    result: dict[str, Any] | None,
    errors: Sequence[Problem] = (),
) -> dict[str, Any]:
    return {
        "schema": SCHEMA,
        "command": command,
        "ok": ok,
        "changed": list(changed),
        "result": result,
        "errors": [{"code": e.code, "message": e.message, "override": e.override} for e in errors],
    }


def emit(doc: dict[str, Any], say: Callable[[str], None] = print) -> None:
    say(json.dumps(doc, indent=2, ensure_ascii=False))
