"""The per-repo write lock: `<git-common-dir>/rk.lock`.

rk's writes to shared Git state (fetch, worktree admin files, branch creation, `git config`) are
serialised per repo, so several agents can run `rk wt start`/`sync`/`done` on one repo at once.
Reads never take it.

The lock is an OS file lock on one byte at a fixed high offset, not "the file exists": the OS drops
it when the holding process exits or crashes, so a stale lock can't happen and no PID or age is
guessed. (The offset keeps the holder note at the head of the file readable on Windows, where a
locked range can't be read.) The file is kept, never deleted. A caller that can't get the lock
waits, then refuses with `repo_locked`.

It is re-entrant within one process, and only works between processes on one OS kernel: run every
rk for a repo on the host, or every one in the container, not both.
"""

from __future__ import annotations

import contextlib
import json
import os
import socket
import sys
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

from repo_kit import git
from repo_kit.errors import RkError

LOCK_NAME = "rk.lock"
TIMEOUT_ENV = "RK_LOCK_TIMEOUT"
DEFAULT_TIMEOUT = 120.0
POLL_SECONDS = 0.2
NOTICE_AFTER = 1.0
_OFFSET = 1 << 30  # the locked byte: far past the holder note

if sys.platform == "win32":
    import msvcrt

    def _try_lock(fd: int) -> bool:
        os.lseek(fd, _OFFSET, os.SEEK_SET)  # msvcrt locks from the current position
        try:
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        except OSError:
            return False
        return True

    def _unlock(fd: int) -> None:
        os.lseek(fd, _OFFSET, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)

else:
    import fcntl

    def _try_lock(fd: int) -> bool:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return False
        return True

    def _unlock(fd: int) -> None:
        fcntl.flock(fd, fcntl.LOCK_UN)


# lock file path -> [open fd, depth]: what this process holds now
_held: dict[Path, list[int]] = {}


def lock_path(cwd: Path) -> Path:
    return git.common_dir(cwd) / LOCK_NAME


def _timeout() -> float:
    raw = os.environ.get(TIMEOUT_ENV)
    if raw is None or not raw.strip():
        return DEFAULT_TIMEOUT
    try:
        return max(0.0, float(raw))
    except ValueError:
        raise RkError(
            f"{TIMEOUT_ENV}={raw!r} isn't a number of seconds", code="bad_lock_timeout"
        ) from None


def read_holder(path: Path) -> dict[str, object] | None:
    """The note the holder left at the head of the lock file, if it can be read."""
    try:
        text = path.read_bytes()[:512].split(b"\n", 1)[0].decode("utf-8")
        note = json.loads(text)
    except (OSError, ValueError):
        return None
    return note if isinstance(note, dict) else None


def describe(note: dict[str, object] | None) -> str:
    if not note:
        return "another rk process"
    return (
        f"`rk {note.get('command', '?')}` (pid {note.get('pid', '?')} on "
        f"{note.get('host', '?')}, since {note.get('since', '?')})"
    )


def _write_note(fd: int, command: str) -> None:
    note = {
        "pid": os.getpid(),
        "host": socket.gethostname(),
        "command": command,
        "since": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    data = (json.dumps(note) + "\n").encode("utf-8")
    os.lseek(fd, 0, os.SEEK_SET)
    os.ftruncate(fd, 0)
    os.write(fd, data)


@contextmanager
def repo_lock(
    cwd: Path, *, command: str, say: Callable[[str], None] | None = None
) -> Iterator[None]:
    """Hold the repo's write lock for the block. Waits up to `RK_LOCK_TIMEOUT` seconds (default
    120, `0` refuses at once), then raises `RkError` with code `repo_locked`."""
    path = lock_path(cwd).resolve()
    held = _held.get(path)
    if held is not None:
        held[1] += 1
        try:
            yield
        finally:
            held[1] -= 1
        return

    timeout = _timeout()
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o644)
    started = time.monotonic()
    noticed = False
    try:
        while not _try_lock(fd):
            waited = time.monotonic() - started
            holder = describe(read_holder(path))
            if waited >= timeout:
                raise RkError(
                    f"{path.parent.parent.name or path.parent} is locked by {holder}; "
                    f"waited {waited:.0f}s. Try again when it finishes "
                    f"({TIMEOUT_ENV} sets the wait).",
                    code="repo_locked",
                )
            if not noticed and waited >= NOTICE_AFTER:
                noticed = True
                (say or (lambda msg: print(msg, file=sys.stderr, flush=True)))(
                    f"waiting for {holder}..."
                )
            time.sleep(POLL_SECONDS)
        with contextlib.suppress(OSError):  # the note is a courtesy: the lock is what counts
            _write_note(fd, command)
    except BaseException:
        os.close(fd)
        raise
    _held[path] = [fd, 1]
    try:
        yield
    finally:
        del _held[path]
        try:
            _unlock(fd)
        finally:
            os.close(fd)
