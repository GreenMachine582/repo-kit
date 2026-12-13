"""Live-fire fixtures: real GitHub, run only by the repo owner (docs/testing.md#live-suite).

Everything skips unless RK_LIVE_APP_CLIENT_ID and RK_LIVE_APP_KEY are set. The key is read in this
process and never printed; tokens live in `Secret` objects that print as nothing, and reach `rk`
only through one subprocess's GH_TOKEN. Agents and CI never run this.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import time
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import pytest
from livelib import (
    DEFAULT_REPO,
    Results,
    RkRun,
    Secret,
    advance_dev,
    configure_clone,
    delete_branch,
    ensure_repo,
    gh_user,
    git,
    installation_token,
    read_key,
    run_rk,
)

REQUIRED = ("RK_LIVE_APP_CLIENT_ID", "RK_LIVE_APP_KEY")
_results: Results | None = None


def _missing() -> list[str]:
    return [name for name in REQUIRED if not os.environ.get(name)]


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    missing = _missing()
    if not missing:
        return
    skip = pytest.mark.skip(reason=f"live suite: set {', '.join(missing)}")
    for item in items:
        if "tests/live" in item.nodeid.replace("\\", "/"):
            item.add_marker(skip)


def _rk_version() -> str:
    rk = shutil.which("rk")
    if not rk:
        return "rk not found on PATH"
    proc = subprocess.run([rk, "--version"], capture_output=True, text=True)
    return proc.stdout.strip() or "unknown"


def _get_results() -> Results | None:
    global _results
    if _results is None and not _missing():
        _results = Results(os.environ.get("RK_LIVE_REPO", DEFAULT_REPO), _rk_version())
    return _results


def pytest_runtest_logreport(report: pytest.TestReport) -> None:
    _results = _get_results()
    if "tests/live" not in report.nodeid.replace("\\", "/") or _results is None:
        return
    if report.when == "call" or (report.when == "setup" and report.outcome != "passed"):
        _results.outcomes[report.nodeid.split("::", 1)[-1]] = report.outcome.upper()


def pytest_sessionfinish(session: pytest.Session) -> None:
    if _results is None or not _results.outcomes:
        return
    folder = Path(session.config.rootpath) / ".live-results"
    folder.mkdir(exist_ok=True)
    (folder / _results.filename()).write_text(_results.render(), encoding="utf-8")


@pytest.fixture(scope="session")
def results() -> Results:
    found = _get_results()
    assert found is not None
    return found


@dataclass
class Live:
    repo: str
    token: Secret  # the App installation token
    clone: Path
    config_file: Path
    worktrees: Path
    rk: str
    results: Results
    branches: list[str]

    def run(self, args: list[str], cwd: Path, token: Secret | None) -> RkRun:
        return run_rk(args, cwd, token, self.config_file, self.rk)

    def start_branch(self, label: str) -> tuple[str, Path]:
        """A fresh `livecheck/<label>-<ts>` worktree from origin/dev, made by `rk wt start`."""
        branch = f"livecheck/{label}-{int(time.time())}"
        self.branches.append(branch)
        started = self.run(["wt", "start", branch, "--no-setup", "--json"], self.clone, None)
        assert started.code == 0 and started.doc, f"wt start failed: {started.stderr[-400:]}"
        return branch, Path(started.doc["result"]["path"])

    def move_dev_on(self) -> None:
        advance_dev(self.repo, self.token, str(int(time.time() * 1000)))


@pytest.fixture(scope="session")
def live(tmp_path_factory: pytest.TempPathFactory, results: Results) -> Iterator[Live]:
    repo = results.repo
    key = read_key(os.environ["RK_LIVE_APP_KEY"])
    token = installation_token(os.environ["RK_LIVE_APP_CLIENT_ID"], key, repo)
    del key
    ensure_repo(repo)

    root = tmp_path_factory.mktemp("rk-live")
    worktrees = root / "wt"
    worktrees.mkdir()
    config_file = root / "user-config.toml"
    config_file.write_text(f'worktree_root = "{worktrees.as_posix()}"\n', encoding="utf-8")
    clone = root / "clone"
    proc = gh_user(["repo", "clone", repo, str(clone)])
    assert proc.returncode == 0, f"gh repo clone failed: {proc.stderr.strip()[:300]}"
    configure_clone(clone)
    git(clone, "fetch", "-q", "origin")

    rk = shutil.which("rk")
    assert rk, "rk is not on PATH: run from the venv that has repo-kit installed"
    session = Live(repo, token, clone, config_file, worktrees, rk, results, [])
    results.notes["rk"] = results.rk_version
    yield session

    for path in sorted(worktrees.glob("*/*")):
        subprocess.run(
            ["git", "worktree", "remove", "--force", str(path)], cwd=clone, capture_output=True
        )
    for branch in session.branches:
        delete_branch(repo, token, branch)
