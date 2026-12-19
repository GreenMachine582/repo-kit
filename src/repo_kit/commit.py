"""`rk commit`: commit a message given as data, checked by the commit rule first.

A message passed through a shell gets mangled: heredocs, `$(...)`, backticks, `%PATH%`, and
Windows turning `\\n` into newlines. Here the message arrives as bytes, from a file or stdin, and
reaches git the same way (`git commit -F` with `--cleanup=verbatim`), so it is stored byte for
byte, CRLF included. The header is checked in-process with the rule in `checks.py` before anything
is staged. rk commit never pushes and never rebases. See docs/api.md.

It takes no repo write lock: that lock is shared by every worktree, so a commit would wait behind
another worktree's `wt sync`. Git's own index lock already keeps two commits apart.
"""

from __future__ import annotations

import contextlib
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from repo_kit import checks, git
from repo_kit.config import load_repo_config
from repo_kit.errors import Problem, RkError

MESSAGE_FILE = "RK_COMMIT_MSG"


@dataclass
class Committed:
    sha: str
    subject: str
    branch: str | None
    files: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "sha": self.sha,
            "subject": self.subject,
            "branch": self.branch,
            "files": self.files,
        }


def read_message(message_file: str | None, stdin: Callable[[], bytes]) -> bytes:
    """The message's bytes: from `message_file`, or from `stdin()` when it is None."""
    if message_file is None:
        return stdin()
    path = Path(message_file)
    try:
        return path.read_bytes()
    except OSError as exc:
        raise RkError(
            f"can't read the message file {path}: {exc.strerror or exc}", code="message_unreadable"
        ) from exc


def header(message: str) -> str:
    """The first line exactly as `--cleanup=verbatim` stores it, without its line ending."""
    return message.split("\n", 1)[0].removesuffix("\r")


def message_problems(data: bytes, max_len: int) -> list[str]:
    """What's wrong with the message: nothing, if git would store a conventional header."""
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return ["the message isn't UTF-8"]
    return checks.check_header(header(text), max_len)


def commit(
    cwd: Path,
    data: bytes,
    paths: Sequence[str] = (),
    *,
    changed: list[str],
    say: Callable[[str], None] = print,
) -> Committed:
    """Check the message, stage each of `paths` as a literal pathspec (relative to `cwd`), then
    commit what is staged. Appends to `changed` as it writes. Raises `RkError` with code
    `commit_msg_invalid` (one problem per reason) before staging anything, or `nothing_staged`."""
    root = git.toplevel(cwd)
    merging = git.merge_in_progress(root)
    if not merging:  # the commit-msg hook and CI skip merge commits too
        max_len = load_repo_config(root).checks.commit_header_max
        problems = message_problems(data, max_len)
        if problems:
            shown = header(data.decode("utf-8", errors="replace"))
            raise RkError(
                f"the commit message breaks the commit rule ({'; '.join(problems)}): {shown}. "
                f"{checks.types_hint()}",
                problems=[Problem("commit_msg_invalid", f"{p}: {shown}") for p in problems],
            )

    for path in paths:
        proc = git.run(["add", "--", f":(literal){path}"], cwd, check=False)
        if proc.returncode != 0:
            detail = (proc.stderr or proc.stdout).strip()
            raise RkError(f"can't stage {path}:\n{detail}", code="add_failed")
        changed.append(f"staged {path}")

    files = git.staged_paths(root)
    if not files and not merging:
        left = git.status_porcelain(root)
        listed = "".join(f"\n  {line}" for line in left) if left else " (the tree is clean)"
        raise RkError(
            "nothing is staged to commit: name the files with --path, or `git add` them. "
            f"Changed files:{listed}",
            code="nothing_staged",
        )

    message_path = git.git_path(root, MESSAGE_FILE)
    message_path.write_bytes(data)
    try:
        proc = git.run(
            ["commit", "-q", "--cleanup=verbatim", "-F", str(message_path)], root, check=False
        )
    finally:
        with contextlib.suppress(OSError):
            message_path.unlink()
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout).strip()
        raise RkError(f"git commit failed:\n{detail}", code="commit_failed")

    sha = git.out(["rev-parse", "HEAD"], root)
    subject = header(git.out(["log", "-1", "--format=%B", "HEAD"], root))
    changed.append(f"committed {sha[:12]} {subject}")
    say(f"Committed {sha[:12]} {subject}")
    return Committed(sha, subject, git.current_branch(root), files)
