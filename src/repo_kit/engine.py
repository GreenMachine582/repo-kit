"""Installing the rk engine itself, so `rk upgrade <version>` is one step.

Templates ship inside rk, so a repo can only be upgraded to the release of the rk that does it.
This module installs that release with `uv tool install --force`, then runs the installed rk by
its absolute path (from `uv tool dir --bin`), never the first `rk` on PATH: an activated venv can
shadow the one uv installed. It never replaces an editable or source install. `uv` is called
through an argument-list runner, so tests swap in a fake. See docs/adoption.md.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from importlib import metadata
from pathlib import Path
from typing import Any, Protocol

import repo_kit
from repo_kit import unattended
from repo_kit.errors import RkError

PACKAGE = "repo-kit"
SOURCE = "git+https://github.com/GreenMachine582/repo-kit@v{version}"
# Set in the rk that runs the upgrade after an install: it must be the release asked for, and
# never installs again, so a mismatch ends in an error instead of a loop.
CHILD_ENV = "RK_ENGINE_CHILD"


class Uv(Protocol):
    """The `uv` and rk processes `rk upgrade` starts, as argument lists."""

    def tool_install(self, spec: str) -> None:
        """`uv tool install --force <spec>`. Raises `RkError` if it fails."""

    def tool_bin_dir(self) -> Path:
        """`uv tool dir --bin`: where uv puts the tools' executables."""

    def run_rk(
        self, rk: Path, args: Sequence[str], *, cwd: Path, capture: bool
    ) -> subprocess.CompletedProcess[str]:
        """Run the installed rk at the absolute path `rk`. With `capture`, stdout is returned;
        stderr always goes to the terminal."""


class UvCli:
    """`Uv` backed by the `uv` binary."""

    def _uv(self, *args: str) -> subprocess.CompletedProcess[str]:
        try:
            return subprocess.run(
                ["uv", *args], capture_output=True, text=True, encoding="utf-8", errors="replace"
            )
        except FileNotFoundError as exc:
            raise RkError(
                "uv is not on PATH: install uv (https://docs.astral.sh/uv/) to let rk install "
                "its own releases",
                code="uv_missing",
            ) from exc

    def tool_install(self, spec: str) -> None:
        proc = self._uv("tool", "install", "--force", spec)
        if proc.returncode != 0:
            detail = (proc.stderr or proc.stdout).strip()
            raise RkError(f"`uv tool install --force {spec}` failed:\n{detail}")

    def tool_bin_dir(self) -> Path:
        proc = self._uv("tool", "dir", "--bin")
        if proc.returncode != 0 or not proc.stdout.strip():
            raise RkError(f"`uv tool dir --bin` failed:\n{(proc.stderr or proc.stdout).strip()}")
        return Path(proc.stdout.strip())

    def run_rk(
        self, rk: Path, args: Sequence[str], *, cwd: Path, capture: bool
    ) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [str(rk), *args],
            cwd=cwd,
            env={**os.environ, CHILD_ENV: "1"},
            stdout=subprocess.PIPE if capture else None,
            text=True,
            encoding="utf-8",
            errors="replace",
        )


def uv_rk_path(uv: Uv) -> Path:
    """The rk uv installed, by absolute path."""
    name = "rk.exe" if sys.platform == "win32" else "rk"
    return uv.tool_bin_dir() / name


def source_install() -> str | None:
    """Why this rk is an editable or source install (so uv must not replace it), or None.

    Read from the `direct_url.json` pip and uv write: `dir_info.editable`, or a plain local
    directory. A tool installed from Git has `vcs_info`, and a wheel has no file at all."""
    try:
        text = metadata.distribution(PACKAGE).read_text("direct_url.json")
    except metadata.PackageNotFoundError:
        return None
    if not text:
        return None
    try:
        data: dict[str, Any] = json.loads(text)
    except json.JSONDecodeError:
        return None
    dir_info = data.get("dir_info")
    if not isinstance(dir_info, dict) or "vcs_info" in data:
        return None
    where = str(data.get("url", "a local folder"))
    return f"{'an editable' if dir_info.get('editable') else 'a source'} install from {where}"


def path_mismatch(
    uv: Uv, which: Callable[[str], str | None] = shutil.which
) -> tuple[str, Path] | None:
    """The rk first on PATH and the rk uv installed, when they aren't the same file; None when
    they match, or when there is no uv-installed rk or no rk on PATH to compare."""
    try:
        installed = uv_rk_path(uv)
    except RkError:
        return None  # no uv here: nothing to compare with
    found = which("rk")
    if not found or not installed.exists():
        return None
    try:
        if Path(found).resolve() == installed.resolve():
            return None
    except OSError:
        return None
    return found, installed


def mismatch_text(found: str, installed: Path) -> str:
    return (
        f"the rk on PATH ({found}) isn't the one uv installed ({installed}), such as a venv that "
        "is activated: it can shadow the release you install. Deactivate the venv, or put "
        "uv's tool folder first on PATH."
    )


def normal_version(text: str) -> str:
    """`X.Y.Z` from `vX.Y.Z` or `X.Y.Z`; anything else is refused."""
    from repo_kit.bootstrap import parse_version

    return ".".join(str(n) for n in parse_version(text))


def target_version(
    version: str | None, latest: bool, latest_release: Callable[[], str]
) -> str | None:
    """The release to upgrade to: the one given, the newest with `--latest`, or None for "this
    rk's own". Unattended, only an explicit version is allowed."""
    if version and latest:
        raise RkError("give a version or --latest, not both")
    if unattended.enabled() and not version:
        raise RkError(
            "unattended: `rk upgrade` needs an explicit version, such as `rk upgrade v1.2.3` "
            "(not --latest, and not the running rk's own)",
            code="version_required",
        )
    if latest:
        return normal_version(latest_release())
    return normal_version(version) if version else None


def needs_install(target: str) -> bool:
    """Whether the running rk isn't release `target` (an unreleased build never is)."""
    return repo_kit.__version__ != target


@dataclass
class Delegated:
    """What running the installed rk produced."""

    code: int
    document: dict[str, Any] | None  # its `--json` document, when asked for


def install_and_run(
    target: str,
    args: Sequence[str],
    *,
    cwd: Path,
    changed: list[str],
    uv: Uv,
    capture: bool,
    say: Callable[[str], None] = print,
    source: Callable[[], str | None] | None = None,
) -> Delegated:
    """Install rk `target` with uv, then run `rk <args>` with it by absolute path.

    Refuses to replace an editable or source install, and with `RK_ENGINE_CHILD` set (this rk
    *is* the one just installed, and still isn't `target`) refuses instead of installing again.
    The install is appended to `changed`. With `capture`, `args` must end in `--json`, and the
    document is parsed and returned."""
    if os.environ.get(CHILD_ENV):
        raise RkError(
            f"the rk uv installed reports {repo_kit.__version__}, not {target}: check "
            f"`uv tool install --force {SOURCE.format(version=target)}` by hand"
        )
    why = (source or source_install)()
    if why:
        raise RkError(
            f"this rk is {why}, so rk won't replace it. Upgrade with an rk of release {target} "
            f"instead: `uv tool install --force {SOURCE.format(version=target)}` and run "
            "that rk (not this one), or check out the release here.",
            code="source_install",
        )
    spec = SOURCE.format(version=target)
    say(f"installing rk {target}: uv tool install --force {spec}")
    uv.tool_install(spec)
    changed.append(f"installed rk {target} with `uv tool install --force {spec}`")
    rk = uv_rk_path(uv)
    if not rk.exists():
        raise RkError(f"uv installed rk, but {rk} doesn't exist: run `uv tool dir --bin`")
    proc = uv.run_rk(rk, args, cwd=cwd, capture=capture)
    document: dict[str, Any] | None = None
    if capture:
        try:
            parsed = json.loads(proc.stdout or "")
        except json.JSONDecodeError:
            raise RkError(
                f"{rk} {' '.join(args)} printed no JSON document (exit {proc.returncode})"
            ) from None
        document = parsed if isinstance(parsed, dict) else None
    return Delegated(proc.returncode, document)


def merged_document(command: str, own_changed: list[str], delegated: Delegated) -> dict[str, Any]:
    """The child's `rk/1` document with this process's changes first."""
    doc = dict(delegated.document or {})
    doc.setdefault("schema", "rk/1")
    doc["command"] = command
    doc["changed"] = [*own_changed, *doc.get("changed", [])]
    return doc
