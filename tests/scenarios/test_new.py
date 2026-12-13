"""`rk new` end to end against fake GitHub: a bare remote per repo, the real starters."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
from fakes import FakeGitHub, FakeRepoCreator
from harness import git
from jsonschema import Draft202012Validator

import repo_kit
from repo_kit import bootstrap, new
from repo_kit import git as rkgit
from repo_kit.cli import main
from repo_kit.errors import RkError

SCHEMAS = Path(repo_kit.__file__).parent / "schemas"


def validator(name):
    return Draft202012Validator(json.loads((SCHEMAS / name).read_text(encoding="utf-8")))


@pytest.fixture(autouse=True)
def released_engine(monkeypatch):
    monkeypatch.setattr(repo_kit, "__version__", "1.4.0")


def fake_lock(dest):
    (dest / "uv.lock").write_text("# locked\n", encoding="utf-8")


class World:
    """One fake GitHub: the repos, and a PR store per repo."""

    def __init__(self, tmp_path):
        self.parent = tmp_path / "projects"
        self.parent.mkdir()
        self.creator = FakeRepoCreator(tmp_path / "remotes")
        self.stores: dict[str, FakeGitHub] = {}
        self.locked = 0

    def github_for(self, owner, name):
        bare = self.creator._bare(owner, name)
        return self.stores.setdefault(f"{owner}/{name}", FakeGitHub(bare))

    def lock(self, dest):
        self.locked += 1
        fake_lock(dest)

    def run(self, name="my-tool", starter="python-lib", owner=None, changed=None, say=None):
        changed = [] if changed is None else changed

        def adopt(dest, owner, repo, github):
            bootstrap.install(
                dest, owner, repo, github, profile="dev-main", changed=changed,
                say=lambda _m: None, resolve_sha=lambda _v: "a" * 40,
            )  # fmt: skip
            return False

        return new.new_repo(
            self.parent, name, starter, owner=owner, private=True, creator=self.creator,
            github_for=self.github_for, adopt=adopt, changed=changed,
            say=say or (lambda _m: None), lock_deps=self.lock,
        )  # fmt: skip


@pytest.fixture
def world(tmp_path, git_env):
    return World(tmp_path)


def test_new_makes_the_repo_the_branches_and_the_first_pr(world, monkeypatch):
    changed: list[str] = []
    result = world.run(changed=changed)

    dest = world.parent / "my-tool"
    remote = world.creator._bare("me", "my-tool")
    assert world.creator.created == ["me/my-tool"] and world.creator.repos[("me", "my-tool")]
    branches = git(remote, "for-each-ref", "--format=%(refname:short)", "refs/heads").split()
    assert sorted(branches) == ["chore/adopt-repo-kit", "dev", "main"]
    for path in ("pyproject.toml", "uv.lock", ".repo-kit.toml", "tasks.toml", "TODO.md"):
        assert (dest / path).is_file(), path
    assert (dest / "src" / "my_tool" / "__init__.py").is_file()
    assert "## Blockers" in (dest / "REVIEW.md").read_text(encoding="utf-8")
    # main holds the starter only; repo-kit's files arrive through the PR.
    assert "uv.lock" in git(dest, "ls-tree", "-r", "--name-only", "main")
    assert ".repo-kit.toml" not in git(dest, "ls-tree", "-r", "--name-only", "main")
    assert result.pr == 1 and world.stores["me/my-tool"].created[0][1] == "Adopt repo-kit"
    assert world.stores["me/my-tool"].get(1).base_ref == "dev"
    assert any("opened PR #1" in line for line in changed)
    assert any("github apply" in step for step in result.next_steps)
    assert rkgit.out(["status", "--porcelain"], dest) == ""
    monkeypatch.chdir(dest)
    assert main(["tasks", "check", "--offline"]) == 0
    assert main(["check", "commits", "origin/main..HEAD"]) == 0


def test_running_it_again_changes_nothing(world):
    world.run()
    changed: list[str] = []

    result = world.run(changed=changed)

    assert changed == [] and result.pr == 1 and world.locked == 1
    assert len(world.stores["me/my-tool"].created) == 1


def test_a_run_cut_short_after_the_repo_was_made_is_finished(world):
    def boom(dest):
        raise RkError("uv went away", code="uv_missing")

    with pytest.raises(RkError, match="uv went away"):
        new.new_repo(
            world.parent, "my-tool", "python-lib", owner=None, private=True,
            creator=world.creator, github_for=world.github_for, adopt=lambda *a: False,
            changed=[], lock_deps=boom,
        )  # fmt: skip
    assert world.creator.created == ["me/my-tool"]

    result = world.run()

    assert world.creator.created == ["me/my-tool"] and result.pr == 1


def test_an_existing_repo_with_no_checkout_is_refused(world):
    world.creator.create_repo("me", "my-tool", private=True)

    with pytest.raises(RkError) as caught:
        world.run()

    assert caught.value.code == "repo_exists" and not (world.parent / "my-tool").exists()


def test_a_folder_that_is_not_the_repo_is_refused(world):
    (world.parent / "my-tool").mkdir()
    (world.parent / "my-tool" / "notes.txt").write_text("mine\n", encoding="utf-8")

    with pytest.raises(RkError) as caught:
        world.run()

    assert caught.value.code == "dest_not_empty" and world.creator.created == []


@pytest.mark.parametrize("name", ["My-Tool", "x", "-a", "a_b"])
def test_a_bad_name_is_refused_before_anything_is_made(world, name):
    with pytest.raises(RkError, match="invalid name"):
        world.run(name=name)
    assert world.creator.created == [] and list(world.parent.iterdir()) == []


def test_an_unknown_starter_is_refused(world):
    with pytest.raises(RkError, match="unknown starter"):
        world.run(starter="cobol")


def test_the_service_starter_and_an_owner(world):
    result = world.run(name="my-api", starter="python-service", owner="acme")

    assert result.owner == "acme" and world.creator.created == ["acme/my-api"]
    assert (world.parent / "my-api" / "Dockerfile").is_file()
    assert (world.parent / "my-api" / "REVIEW.md").is_file()


def test_the_command_in_unattended_mode_emits_the_envelope_and_never_applies(
    world, monkeypatch, capfd
):
    import repo_kit.github as gh

    monkeypatch.setenv("RK_UNATTENDED", "1")
    monkeypatch.setattr(new, "GhCliRepoCreator", lambda: world.creator)
    monkeypatch.setattr(gh, "GhCliGitHub", world.github_for)
    monkeypatch.setattr(new, "run_uv_lock", world.lock)
    monkeypatch.setattr(rkgit, "resolve_release_sha", lambda _v, remote="": "a" * 40)
    code = main(
        ["new", "my-tool", "--starter", "python-lib", "--into", str(world.parent), "--json"]
    )
    out = capfd.readouterr().out
    doc = json.loads(out)

    validator("envelope.json").validate(doc)
    validator("new.json").validate(doc["result"])
    assert code == 0 and doc["command"] == "new" and doc["ok"] is True
    assert doc["result"]["pr"] == 1 and doc["result"]["configured"] is False
    assert any("rk github apply" in s for s in doc["result"]["next_steps"])
    assert os.environ["RK_UNATTENDED"] == "1"


def test_a_refusal_is_an_error_envelope(world, capfd):
    code = main(
        ["new", "Bad_Name", "--starter", "python-lib", "--into", str(world.parent), "--json"]
    )

    doc = json.loads(capfd.readouterr().out)
    validator("envelope.json").validate(doc)
    assert code == 1 and doc["ok"] is False and doc["errors"][0]["code"] == "refused"
    assert doc["result"] is None
