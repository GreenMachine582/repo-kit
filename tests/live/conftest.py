"""Live-fire fixtures: real GitHub, run only by the repo owner (docs/testing.md#live-suite).

Everything skips unless RK_LIVE=1, and also when CLAUDECODE or RK_UNATTENDED is set, so a bare
`pytest tests/live` or an agent's run decrypts nothing. The App comes from the rk secrets store,
decrypted in memory by sops and never printed; tokens live in `Secret` objects that print as
nothing, are scoped to the scratch repo, and reach `rk` only through one subprocess's GH_TOKEN.
Failures print short tracebacks (no function arguments, no locals), and every report is scrubbed of
each registered secret. Agents and CI never run this.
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
    agent_refusal,
    configure_clone,
    delete_branch,
    ensure_repo,
    find_rk,
    gh_user,
    git,
    installation_token,
    known_secrets,
    leftover_branches,
    live_app,
    live_branch,
    live_enabled,
    live_on,
    live_repo,
    load_app_key,
    redact_report,
    rk_description,
    run_rk,
)

_results: Results | None = None


def _is_live(nodeid: str) -> bool:
    return "tests/live" in nodeid.replace("\\", "/")


def pytest_configure(config: pytest.Config) -> None:
    if live_on(os.environ):
        # A long traceback prints each frame's arguments, and a plain-string key or GH_TOKEN can
        # sit in a library frame (pyjwt, subprocess, http.client). Short entries print neither.
        config.option.tbstyle = "short"
        config.option.showlocals = False


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    if live_on(os.environ):
        return
    reason = SKIP_REASON if not live_enabled(os.environ) else agent_refusal(os.environ)
    skip = pytest.mark.skip(reason=reason or SKIP_REASON)
    for item in items:
        if _is_live(item.nodeid):
            item.add_marker(skip)


@pytest.hookimpl(wrapper=True)
def pytest_runtest_makereport(item: pytest.Item, call: pytest.CallInfo[None]) -> pytest.TestReport:
    report: pytest.TestReport = yield
    if _is_live(item.nodeid):
        redact_report(report, known_secrets())
    return report


def _get_results() -> Results | None:
    global _results
    if _results is None and live_on(os.environ):
        _results = Results(
            os.environ.get("RK_LIVE_REPO") or DEFAULT_REPO, rk_description(find_rk())
        )
    return _results


def pytest_runtest_logreport(report: pytest.TestReport) -> None:
    _results = _get_results()
    if not _is_live(report.nodeid) or _results is None:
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
    # Check the repo, then load the App: nothing has set REPO_KIT_CONFIG yet, and the temp user
    # config below goes only into the environment of the `rk` subprocesses.
    try:
        repo = live_repo(os.environ)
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
