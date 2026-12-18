"""Live-fire fixtures: real GitHub, run only by the repo owner (docs/testing.md#live-suite).

Everything skips unless RK_LIVE=1, so a bare `pytest tests/live` decrypts nothing. The App comes
from the rk secrets store, decrypted in memory by sops and never printed; tokens live in `Secret`
objects that print as nothing, and reach `rk` only through one subprocess's GH_TOKEN. Agents and CI
never run this.
"""

from __future__ import annotations

import os
import subprocess
import time
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import pytest
from livelib import (
    DEFAULT_REPO,
    SKIP_REASON,
    LiveError,
    Results,
    RkRun,
    Secret,
    advance_dev,
    configure_clone,
    delete_branch,
    ensure_repo,
    find_rk,
    gh_user,
    git,
    installation_token,
    leftover_branches,
    live_app,
    live_branch,
    live_enabled,
    load_app_key,
    rk_description,
    run_rk,
)

_results: Results | None = None


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    if live_enabled(os.environ):
        return
    skip = pytest.mark.skip(reason=SKIP_REASON)
    for item in items:
        if "tests/live" in item.nodeid.replace("\\", "/"):
            item.add_marker(skip)


def _get_results() -> Results | None:
    global _results
    if _results is None and live_enabled(os.environ):
        _results = Results(os.environ.get("RK_LIVE_REPO", DEFAULT_REPO), rk_description(find_rk()))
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
        """A fresh `test/livecheck-<label>-<ts>` worktree from origin/dev, made by `rk wt start`."""
        branch = live_branch(label, int(time.time()))
        self.branches.append(branch)
        started = self.run(["wt", "start", branch, "--no-setup", "--json"], self.clone, None)
        assert started.code == 0 and started.doc, f"wt start failed: {started.stderr[-400:]}"
        return branch, Path(started.doc["result"]["path"])

    def move_dev_on(self) -> None:
        advance_dev(self.repo, self.token, str(int(time.time() * 1000)))


@pytest.fixture(scope="session")
def live(tmp_path_factory: pytest.TempPathFactory, results: Results) -> Iterator[Live]:
    repo = results.repo
    # Load the App first: nothing has set REPO_KIT_CONFIG, and the temp user config below goes
    # only into the environment of the `rk` subprocesses.
    try:
        app = load_app_key(live_app(os.environ))
        token = installation_token(app.client_id, app.key, repo)
        del app
        ensure_repo(repo, token)
    except LiveError as exc:
        pytest.fail(str(exc), pytrace=False)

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

    rk = find_rk()
    assert rk, "rk not found: run from the venv that has repo-kit installed"
    session = Live(repo, token, clone, config_file, worktrees, rk, results, [])
    yield session

    for path in sorted(worktrees.glob("*/*")):
        subprocess.run(
            ["git", "worktree", "remove", "--force", str(path)], cwd=clone, capture_output=True
        )
    for branch in {*session.branches, *leftover_branches(repo, token)}:
        delete_branch(repo, token, branch)
