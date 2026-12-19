"""The main-only profile against real Git and the real templates: install on a trunk-only origin,
a dev-main repo switching to it with `rk sync`, and `rk github apply` deleting stale rulesets."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fakes import FakeRepoSetup
from harness import git, push_branch, remote_sha

import repo_kit
from repo_kit import bootstrap, files, github_config, rulesets, settings
from repo_kit.config import load_repo_config
from repo_kit.errors import RkError
from repo_kit.files import LOCK_NAME, Action, SyncError
from repo_kit.github import GitHubError

RELEASE_FILES = (
    ".github/workflows/release.yml",
    "release-please-config.json",
    ".release-please-manifest.json",
)


@pytest.fixture(autouse=True)
def released_engine(monkeypatch):
    monkeypatch.setattr(repo_kit, "__version__", "1.4.0")


@pytest.fixture(autouse=True)
def not_ci(monkeypatch):
    monkeypatch.delenv("CI", raising=False)
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)


@pytest.fixture
def only_main(origin):
    git(origin, "update-ref", "-d", "refs/heads/dev")


def install(work, github, profile, answer=True):
    changed: list[str] = []
    asked: list[str] = []

    def confirm(question):
        asked.append(question)
        return answer

    bootstrap.install(
        work,
        "local",
        "demo",
        github,
        profile=profile,
        changed=changed,
        confirm=confirm,
        say=lambda _m: None,
    )
    return changed, asked


def read(work, path):
    return (work / path).read_text(encoding="utf-8")


def lock(work):
    return json.loads(read(work, LOCK_NAME))["files"]


def resync(work):
    """`rk sync` after an edit to .repo-kit.toml: the plan, then the writes."""
    config = load_repo_config(work)
    plan = files.plan_sync(work, config, "local", "demo")
    changed: list[str] = []
    files.apply_plan(work, plan, changed)
    return plan, changed


def set_config(work, old, new):
    text = read(work, ".repo-kit.toml")
    assert old in text
    (work / ".repo-kit.toml").write_text(text.replace(old, new), encoding="utf-8")


# --- install -------------------------------------------------------------------------------


def test_install_on_a_trunk_only_origin_creates_no_dev(clone, github, only_main):
    work = clone("work")
    push_branch(work, "feat/a", start="origin/main")
    github.add_pr("feat/a", base="main")
    git(work, "switch", "-q", "main")

    changed, asked = install(work, github, "main-only")

    config = load_repo_config(work)
    assert (config.profile, config.default_base, config.releases) == ("main-only", "main", False)
    assert remote_sha(work, "dev") is None
    assert not any("dev" in line for line in changed)
    assert asked == []  # nothing to retarget: every PR belongs on main
    assert github.get(1).base_ref == "main"
    for path in RELEASE_FILES:
        assert not (work / path).exists()
    text = read(work, "CONTRIBUTING.md")
    assert "**`main`** is the one long-lived branch" in text
    assert "releasing" not in lock(work)["CONTRIBUTING.md"]["blocks"]
    assert "`dev`" not in text
    assert "${" not in text


def test_install_main_only_needs_main_on_origin(clone, github, origin):
    work = clone("work")
    git(origin, "update-ref", "-d", "refs/heads/main")
    git(work, "fetch", "-q", "--prune")
    with pytest.raises(RkError, match="origin has no `main`: the main-only profile needs it"):
        install(work, github, "main-only")


# --- switching profile ---------------------------------------------------------------------


def test_switch_to_main_only_without_releases_removes_them(clone, github):
    work = clone("work")
    install(work, github, "dev-main")
    contributing = read(work, "CONTRIBUTING.md")
    own = "# Contributing\n\nOur own intro.\n\n"
    (work / "CONTRIBUTING.md").write_text(own + contributing, encoding="utf-8")
    set_config(work, 'profile = "dev-main"', 'profile = "main-only"')

    plan, changed = resync(work)

    actions = {f.path: f.action for f in plan.files}
    assert actions[".github/workflows/release.yml"] is Action.REMOVE
    assert actions["release-please-config.json"] is Action.REMOVE
    assert not (work / ".github/workflows/release.yml").exists()
    assert not (work / "release-please-config.json").exists()
    # Seeded: the repo's once created, so it stays, and the lock forgets it.
    assert (work / ".release-please-manifest.json").is_file()
    assert ".release-please-manifest.json" not in lock(work)
    text = read(work, "CONTRIBUTING.md")
    assert text.startswith(own)
    assert "repo-kit: releasing" not in text
    assert "**`main`** is the one long-lived branch" in text
    blocks = lock(work)["CONTRIBUTING.md"]["blocks"]
    assert sorted(blocks) == ["branches", "chained-prs", "pull-requests"]
    assert {b["layer"] for b in blocks.values()} == {"profiles/main-only"}
    [contributing] = [f for f in plan.files if f.path == "CONTRIBUTING.md"]
    assert "releasing block removed" in contributing.detail
    assert "updated CONTRIBUTING.md" in changed

    # Done once, a second sync has nothing to do.
    plan, changed = resync(work)
    assert not plan.drifted


def test_switch_to_main_only_with_releases_keeps_them(clone, github):
    work = clone("work")
    install(work, github, "dev-main")
    set_config(work, 'profile = "dev-main"', 'profile = "main-only"\n\n[release]\nenabled = true')

    resync(work)

    entries = lock(work)
    for path in RELEASE_FILES:
        assert (work / path).is_file()
        assert entries[path]["layer"] == "extras/release"
    release = read(work, ".github/workflows/release.yml")
    assert "target-branch: main" in release
    assert 'back-merge-into: ""' in release
    assert entries["CONTRIBUTING.md"]["blocks"]["releasing"]["layer"] == "extras/release"
    assert "chore(main): release X.Y.Z" in read(work, "CONTRIBUTING.md")


def test_an_edited_block_that_is_no_longer_a_template_is_refused(clone, github):
    work = clone("work")
    install(work, github, "dev-main")
    text = read(work, "CONTRIBUTING.md").replace(
        "There's no fixed cadence.", "We release on Fridays."
    )
    (work / "CONTRIBUTING.md").write_text(text, encoding="utf-8")
    set_config(work, 'profile = "dev-main"', 'profile = "main-only"')

    plan = files.plan_sync(work, load_repo_config(work), "local", "demo")

    [contributing] = [f for f in plan.files if f.path == "CONTRIBUTING.md"]
    assert contributing.action is Action.REFUSE
    assert "releasing block is no longer a template, but was edited by hand" in contributing.detail
    with pytest.raises(SyncError):
        files.apply_plan(work, plan, [])
    assert read(work, "CONTRIBUTING.md") == text


# --- github apply: stale rulesets ----------------------------------------------------------

UNOWNED = [
    {"id": 50, "name": "main: commit-style", "target": "branch", "rules": []},
    {"id": 51, "name": "repo-kit dev", "target": "branch", "rules": []},
]


def switched_setup(work):
    """GitHub as a dev-main repo left it, with the repo now set to main-only."""
    dev_main = load_repo_config(work)
    setup = FakeRepoSetup()
    setup.settings = settings.build(dev_main)
    built = rulesets.build(dev_main)
    setup.ruleset_list = [{**r, "id": i} for i, r in enumerate(built, 1)] + [
        dict(r) for r in UNOWNED
    ]
    set_config(work, 'profile = "dev-main"', 'profile = "main-only"')
    return load_repo_config(work), setup


def apply(work, config, setup, answer=True):
    changed: list[str] = []
    said: list[str] = []
    code = github_config.apply(
        work,
        config,
        setup,
        target="o/r",
        confirm=lambda _q: answer,
        changed=changed,
        say=said.append,
    )
    return code, changed, "\n".join(said)


def test_diff_shows_rk_s_stale_rulesets_and_leaves_the_rest(clone, github):
    work = clone("work")
    install(work, github, "dev-main")
    config, setup = switched_setup(work)

    lines = github_config.render(github_config.plan(config, setup))

    assert "repo-kit: dev: stale, no longer built (would be deleted)" in lines
    assert "repo-kit: tags: stale, no longer built (would be deleted)" in lines
    assert "Left alone (not rk's): main: commit-style, repo-kit dev" in lines


def test_apply_deletes_stale_rulesets_only_after_a_yes(clone, github):
    work = clone("work")
    install(work, github, "dev-main")
    config, setup = switched_setup(work)

    code, changed, said = apply(work, config, setup, answer=False)
    assert (code, changed, setup.writes) == (1, [], [])
    assert "Nothing applied." in said

    code, changed, said = apply(work, config, setup)

    assert code == 0, said
    assert setup.writes == [
        "settings default_branch",
        "ruleset delete repo-kit: dev",
        "ruleset delete repo-kit: tags",
    ]
    assert setup.settings["default_branch"] == "main"
    assert sorted(r["name"] for r in setup.ruleset_list) == [
        "main: commit-style",
        "repo-kit dev",
        "repo-kit: main",
    ]
    assert "deleted ruleset `repo-kit: dev`" in changed
    [backup_line] = [c for c in changed if c.startswith("backed up")]
    backup = json.loads(Path(backup_line.split(" to ", 1)[1]).read_text(encoding="utf-8"))
    assert "repo-kit: dev" in {r["name"] for r in backup["rulesets"]}
    assert said.endswith("GitHub matches .repo-kit.toml.")


class RefusingDelete(FakeRepoSetup):
    def delete_ruleset(self, ruleset_id):
        raise GitHubError("gh: Not Found (HTTP 404)")


def test_a_refused_delete_reports_what_already_changed(clone, github):
    work = clone("work")
    install(work, github, "dev-main")
    config, plain = switched_setup(work)
    setup = RefusingDelete()
    setup.settings, setup.ruleset_list = plain.settings, plain.ruleset_list

    with pytest.raises(GitHubError) as caught:
        apply(work, config, setup)

    message = str(caught.value)
    assert message.startswith("couldn't delete ruleset `repo-kit: dev`: gh: Not Found")
    assert "  - updated repo settings: default_branch" in message
    assert "backed up the previous settings and rulesets to" in message
