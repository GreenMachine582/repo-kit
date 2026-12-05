"""`rk upgrade <version>` installs that rk with uv and runs it by absolute path; a lock written by
a newer rk is never rewritten by an older one. A fake uv stands in: nothing is installed."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

import repo_kit
from repo_kit import bootstrap, cli, doctor, engine, files
from repo_kit.config import RepoConfig
from repo_kit.errors import RkError
from repo_kit.files import LOCK_NAME, MANIFEST_NAME, SyncError, run_sync

TOML = 'version = "1.0.0"\n\n[project]\nname = "x"\n'
RK = "rk.exe" if sys.platform == "win32" else "rk"


class FakeUv:
    """`engine.Uv` with no processes: records the installs and runs, and answers with `reply`."""

    def __init__(self, bin_dir: Path) -> None:
        self.bin_dir = bin_dir
        self.installed: list[str] = []
        self.runs: list[tuple[Path, list[str], Path]] = []
        self.reply: dict = {
            "schema": "rk/1",
            "command": "upgrade",
            "ok": True,
            "changed": ["moved the version pin in .repo-kit.toml to 1.2.0"],
            "result": {"current": "1.1.0", "target": "1.2.0", "files": []},
            "errors": [],
        }
        self.code = 0

    def tool_install(self, spec: str) -> None:
        self.installed.append(spec)
        self.bin_dir.mkdir(parents=True, exist_ok=True)
        (self.bin_dir / RK).write_text("", encoding="utf-8")

    def tool_bin_dir(self) -> Path:
        return self.bin_dir

    def run_rk(self, rk, args, *, cwd, capture):
        self.runs.append((rk, list(args), cwd))
        out = json.dumps(self.reply) if capture else ""
        return subprocess.CompletedProcess([str(rk), *args], self.code, stdout=out)


@pytest.fixture
def uv(tmp_path):
    return FakeUv(tmp_path / "uvbin")


@pytest.fixture
def work(clone, monkeypatch):
    work = clone("work")
    (work / ".repo-kit.toml").write_text(TOML, encoding="utf-8")
    monkeypatch.setattr(repo_kit, "__version__", "1.1.0")
    monkeypatch.setattr(bootstrap, "_origin", lambda cwd: (work, "url", "o", "origin"))
    monkeypatch.delenv(engine.CHILD_ENV, raising=False)
    monkeypatch.delenv("RK_UNATTENDED", raising=False)
    monkeypatch.setattr(bootstrap.git, "resolve_release_sha", lambda v, *a: "a" * 40, raising=True)
    return work


def run(work, version, uv, *, latest=False, source=lambda: None, changed=None, say=None):
    return bootstrap.run_upgrade(
        work,
        version,
        changed=[] if changed is None else changed,
        say=say or (lambda _: None),
        latest=latest,
        uv=uv,
        latest_release=lambda: "v1.2.0",
        source=source,
    )


def test_a_newer_release_is_installed_then_run_by_absolute_path(work, uv):
    changed: list[str] = []
    outcome = run(work, "v1.2.0", uv, changed=changed)
    assert uv.installed == ["git+https://github.com/GreenMachine582/repo-kit@v1.2.0"]
    [(rk, args, cwd)] = uv.runs
    assert rk == uv.bin_dir / RK and rk.is_absolute()
    assert args == ["upgrade", "1.2.0", "--json"]
    assert cwd == work
    assert isinstance(outcome, engine.Delegated) and outcome.code == 0
    assert changed[0].startswith("installed rk 1.2.0 with `uv tool install --force git+")


def test_latest_asks_github_and_installs_that_tag(work, uv):
    run(work, None, uv, latest=True)
    assert uv.installed == ["git+https://github.com/GreenMachine582/repo-kit@v1.2.0"]


def test_the_running_release_installs_nothing_and_upgrades_in_process(work, uv):
    outcome = run(work, "v1.1.0", uv)
    assert uv.installed == [] and uv.runs == []
    assert isinstance(outcome, bootstrap.UpgradeResult)
    assert 'version = "1.1.0"' in (work / ".repo-kit.toml").read_text(encoding="utf-8")


def test_an_editable_install_is_never_replaced(work, uv):
    with pytest.raises(RkError, match="editable install from file:///src/repo-kit.*won't replace"):
        run(work, "v1.2.0", uv, source=lambda: "an editable install from file:///src/repo-kit")
    assert uv.installed == [] and uv.runs == []


def test_the_installed_rk_never_installs_again(work, uv, monkeypatch):
    monkeypatch.setenv(engine.CHILD_ENV, "1")
    with pytest.raises(RkError, match=r"reports 1\.1\.0, not 1\.2\.0"):
        run(work, "v1.2.0", uv)
    assert uv.installed == []


@pytest.mark.parametrize("version, latest", [(None, False), (None, True)])
def test_unattended_needs_an_explicit_version(work, uv, monkeypatch, version, latest):
    monkeypatch.setenv("RK_UNATTENDED", "1")
    with pytest.raises(RkError, match="explicit version"):
        run(work, version, uv, latest=latest)
    run(work, "v1.2.0", uv)  # explicit: allowed
    assert len(uv.installed) == 1


def test_a_version_and_latest_together_are_refused(work, uv):
    with pytest.raises(RkError, match="not both"):
        run(work, "v1.2.0", uv, latest=True)


def test_a_failing_install_stops_before_running_anything(work, uv):
    def boom(spec):
        raise RkError("`uv tool install` failed")

    uv.tool_install = boom
    with pytest.raises(RkError, match="failed"):
        run(work, "v1.2.0", uv)
    assert uv.runs == []


def test_the_cli_merges_the_install_into_the_json_document(work, uv, monkeypatch, capsys):
    monkeypatch.setattr(engine, "UvCli", lambda: uv)
    monkeypatch.setattr(bootstrap.engine, "source_install", lambda: None)
    monkeypatch.chdir(work)
    assert cli.main(["upgrade", "v1.2.0", "--json"]) == 0
    doc = json.loads(capsys.readouterr().out)
    assert doc["command"] == "upgrade" and doc["ok"] is True
    assert doc["changed"][0].startswith("installed rk 1.2.0")
    assert doc["changed"][1] == "moved the version pin in .repo-kit.toml to 1.2.0"
    assert doc["result"]["target"] == "1.2.0"


def test_the_cli_text_output_lists_the_install_under_changed(work, uv, monkeypatch, capsys):
    monkeypatch.setattr(engine, "UvCli", lambda: uv)
    monkeypatch.setattr(engine, "source_install", lambda: None)
    monkeypatch.chdir(work)
    uv.code = 0
    assert cli.main(["upgrade", "v1.2.0"]) == 0
    out = capsys.readouterr().out
    assert "Changed:\n  - installed rk 1.2.0" in out
    assert "moved the version pin" in out


def test_a_child_failure_keeps_its_exit_code_and_errors(work, uv, monkeypatch, capsys):
    uv.code = 1
    uv.reply |= {
        "ok": False,
        "result": None,
        "changed": [],
        "errors": [{"code": "refused", "message": "refused ci/caller.yml", "override": None}],
    }
    monkeypatch.setattr(engine, "UvCli", lambda: uv)
    monkeypatch.setattr(engine, "source_install", lambda: None)
    monkeypatch.chdir(work)
    assert cli.main(["upgrade", "v1.2.0", "--json"]) == 1
    doc = json.loads(capsys.readouterr().out)
    assert doc["ok"] is False and doc["errors"][0]["message"] == "refused ci/caller.yml"


# --- the rk on PATH ------------------------------------------------------------------------


def test_a_shadowing_rk_is_named_with_both_paths(uv, tmp_path):
    uv.tool_install("x")
    venv_rk = tmp_path / "venv" / "Scripts" / RK
    mismatch = engine.path_mismatch(uv, lambda _name: str(venv_rk))
    assert mismatch == (str(venv_rk), uv.bin_dir / RK)
    check = doctor.check_rk_path(uv, lambda _name: str(venv_rk))
    assert check.status is doctor.Status.WARN
    assert str(venv_rk) in check.detail and str(uv.bin_dir / RK) in check.detail


def test_the_uv_rk_first_on_path_is_fine(uv):
    uv.tool_install("x")
    assert engine.path_mismatch(uv, lambda _name: str(uv.bin_dir / RK)) is None
    assert doctor.check_rk_path(uv, lambda _name: str(uv.bin_dir / RK)).status is doctor.Status.OK


def test_no_uv_installed_rk_means_nothing_to_compare(uv):
    assert engine.path_mismatch(uv, lambda _name: "/venv/bin/rk") is None


def test_upgrade_warns_about_a_shadowing_rk(work, uv, monkeypatch, tmp_path):
    uv.tool_install("x")
    monkeypatch.setattr(engine.shutil, "which", lambda _n: str(tmp_path / "venv" / RK))
    monkeypatch.setattr(
        engine, "path_mismatch", lambda u, which=None: (str(tmp_path / "venv" / RK), u.bin_dir / RK)
    )
    said: list[str] = []
    run(work, "v1.1.0", uv, say=said.append)
    assert any("isn't the one uv installed" in line for line in said)


# --- source installs -----------------------------------------------------------------------


class _Dist:
    def __init__(self, text):
        self.text = text

    def read_text(self, name):
        return self.text


@pytest.mark.parametrize(
    ("direct_url", "expected"),
    [
        ({"url": "file:///src/rk", "dir_info": {"editable": True}}, "an editable install"),
        ({"url": "file:///src/rk", "dir_info": {}}, "a source install"),
        ({"url": "https://github.com/x/y", "vcs_info": {"vcs": "git"}}, None),
        (None, None),
    ],
)
def test_source_install_detection(monkeypatch, direct_url, expected):
    text = None if direct_url is None else json.dumps(direct_url)
    monkeypatch.setattr(engine.metadata, "distribution", lambda _n: _Dist(text))
    found = engine.source_install()
    assert (found is None) if expected is None else found.startswith(expected)


# --- the lock never loses an entry ---------------------------------------------------------


def snapshot(work):
    return {
        p.relative_to(work).as_posix(): p.read_bytes()
        for p in work.rglob("*")
        if p.is_file() and ".git" not in p.relative_to(work).parts
    }


@pytest.fixture
def newer_lock(clone, tmp_path, monkeypatch):
    """A repo whose lock came from a rk that had an `extras/tasks` layer, and a templates folder
    like an older rk's: common only."""
    new = tmp_path / "new-templates"
    (new / "common").mkdir(parents=True)
    (new / "common" / MANIFEST_NAME).write_text(
        '[files."ci/caller.yml"]\nmode = "managed"\n', encoding="utf-8"
    )
    (new / "common/ci").mkdir()
    (new / "common/ci/caller.yml").write_text("uses: repo-kit@v${version}\n", encoding="utf-8")
    extras = new / "extras/tasks"
    extras.mkdir(parents=True)
    (extras / MANIFEST_NAME).write_text('[files."tasks.toml"]\nmode = "seeded"\n', encoding="utf-8")
    (extras / "tasks.toml").write_text("# tasks\n", encoding="utf-8")
    old = tmp_path / "old-templates"
    (old / "common").mkdir(parents=True)
    for rel in (MANIFEST_NAME, "ci/caller.yml"):
        target = old / "common" / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes((new / "common" / rel).read_bytes())

    work = clone("work")
    (work / ".repo-kit.toml").write_text(TOML + "\n[tasks]\n", encoding="utf-8")
    monkeypatch.setattr(repo_kit, "__version__", "1.0.0")
    assert run_sync(work, check=False, changed=[], say=lambda _: None, root=new) == 0
    lock = json.loads((work / LOCK_NAME).read_text(encoding="utf-8"))
    assert lock["files"]["tasks.toml"]["layer"] == "extras/tasks"
    return work, old, new


def test_an_older_engine_refuses_a_lock_with_a_layer_it_lacks(newer_lock, monkeypatch):
    """2026-12-05: an old rk dropped the seeded tasks.toml entry. Now it refuses, writing none."""
    work, old, _new = newer_lock
    monkeypatch.setattr(repo_kit, "__version__", "0.9.0")  # older than the lock's 1.0.0
    before = snapshot(work)
    config = RepoConfig(version="1.0.0")
    with pytest.raises(SyncError, match=r"layers this rk \(0\.9\.0\) doesn't have.*extras/tasks"):
        files.plan_sync(work, config, "o", "origin", old)
    assert snapshot(work) == before


@pytest.mark.parametrize("engine_version", ["1.0.0", "1.1.0", "0.0.0"])
def test_a_same_or_newer_engine_treats_an_unknown_layer_as_a_removed_template(
    newer_lock, monkeypatch, engine_version
):
    """A release that deletes a layer must stay upgradable to: no refusal, the removal rules run."""
    work, old, _new = newer_lock
    monkeypatch.setattr(repo_kit, "__version__", engine_version)
    plan = files.plan_sync(work, RepoConfig(version="1.0.0"), "o", "origin", old)
    assert "tasks.toml" not in plan.lock["files"]  # seeded: the file stays, the entry goes


def test_a_run_that_rewrites_the_lock_lists_it_under_changed(newer_lock):
    work, _old, new = newer_lock
    (work / LOCK_NAME).unlink()  # no lock: the run writes it, and says so
    changed: list[str] = []
    assert run_sync(work, check=False, changed=changed, say=lambda _: None, root=new) == 0
    assert "wrote .repo-kit.lock" in changed
