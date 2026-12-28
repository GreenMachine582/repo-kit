"""Unattended mode: rk never waits on a person.

Turned on by `rk --unattended ...` or `RK_UNATTENDED=1`. Then rk never prompts (it also tells git
and gh not to), refuses what would ask with a stable code instead of a silent "no", and rejects the
`wt done` overrides outright (hard rule 7, in code). See docs/api.md.
"""

from __future__ import annotations

import argparse
import os

from repo_kit.errors import RkError

ENV = "RK_UNATTENDED"
OVERRIDES = {
    "allow_unmerged": "--allow-unmerged",
    "discard_changes": "--discard-changes",
    "delete_unpushed": "--delete-unpushed",
}
# Commands for a person: they ask before writing, or handle credentials. Keyed by the Namespace's
# `command`; an empty set means every sub-command, otherwise only the ones named.
PERSON_ONLY: dict[str, set[str]] = {
    "configure": set(),
    "bootstrap": set(),
    "secrets": set(),
    "github": {"apply"},
    "fleet": {"configure"},
}
SUB_DESTS = {
    "wt": "wt_command",
    "github": "github_command",
    "secrets": "secrets_command",
    "fleet": "fleet_command",
    "check": "check_command",
    "branches": "branches_command",
    "tasks": "tasks_command",
    "memory": "memory_command",
}
_ON = {"1", "true", "yes"}
_OFF = {"", "0", "false", "no"}

_flag = False


def set_flag(value: bool) -> None:
    """Record the `--unattended` flag, so library calls and tests see one source."""
    global _flag
    _flag = value


def enabled() -> bool:
    if _flag:
        return True
    raw = os.environ.get(ENV, "").strip().lower()
    if raw in _ON:
        return True
    if raw in _OFF:
        return False
    raise RkError(
        f"{ENV}={os.environ[ENV]!r} isn't one of 1, true, yes, 0, false, no", code="bad_unattended"
    )


def prevent_prompts() -> None:
    """Make every git and gh child fail fast instead of waiting for a credential."""
    os.environ["GIT_TERMINAL_PROMPT"] = "0"
    os.environ["GH_PROMPT_DISABLED"] = "1"


def command_name(args: argparse.Namespace) -> str:
    """`wt done`, `github apply`, `configure`: the command as the person typed it."""
    command = str(args.command)
    sub = getattr(args, SUB_DESTS.get(command, ""), None)
    return f"{command} {sub}" if sub else command


def guard(args: argparse.Namespace) -> None:
    """Refuse, before any handler runs, what unattended mode doesn't allow."""
    used = [flag for dest, flag in OVERRIDES.items() if getattr(args, dest, False)]
    if used:
        raise RkError(
            f"{', '.join(used)} can't be used in unattended mode: only a person allows that",
            code="unattended_override",
        )
    only = PERSON_ONLY.get(str(args.command))
    if only is None:
        return
    sub = getattr(args, SUB_DESTS.get(str(args.command), ""), None)
    if not only or sub in only:
        raise RkError(
            f"`rk {command_name(args)}` is for a person: it asks before writing or handles "
            "credentials, so it doesn't run in unattended mode",
            code="person_only",
        )
