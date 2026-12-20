"""The `rk/1` JSON envelope: one document on stdout for a `--json` command. See docs/api.md."""

from __future__ import annotations

import json
import sys
from collections.abc import Callable, Sequence
from typing import Any

from repo_kit.errors import Problem, RkError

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


def tolerate_unencodable() -> None:
    """Make stdout and stderr replace what the console can't encode, instead of raising.

    A Windows console may be cp1252, and titles or file text can hold `→` and the like.
    JSON output stays valid: the replacement lands inside a string.
    """
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(errors="replace")


def emit(doc: dict[str, Any], say: Callable[[str], None] = print) -> None:
    say(json.dumps(doc, indent=2, ensure_ascii=False))


def stderr_say(message: str) -> None:
    """Progress text for a `--json` command: stdout is the document and nothing else."""
    print(message, file=sys.stderr, flush=True)


Work = Callable[[list[str], Callable[[str], None]], tuple[dict[str, Any] | None, list[Problem]]]


def run_json(command: str, work: Work) -> int:
    """Run `work(changed, say)` and print its one document. `work` returns the `result` and the
    findings (empty when all is well); a finding makes `ok` false and the exit code 1. An `RkError`
    becomes an error document with its own exit code. `say` goes to stderr, and `work` appends to
    `changed` as it writes."""
    changed: list[str] = []
    try:
        result, errors = work(changed, stderr_say)
    except RkError as exc:
        print(f"rk: {exc}", file=sys.stderr)
        emit(envelope(command, False, changed, None, exc.errors))
        return exc.exit_code
    for err in errors:
        print(f"rk: {err.message}", file=sys.stderr)
    emit(envelope(command, not errors, changed, result, errors))
    return 1 if errors else 0
