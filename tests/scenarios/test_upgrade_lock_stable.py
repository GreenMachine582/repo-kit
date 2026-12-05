"""`rk upgrade` at the pin leaves repo-kit's own lock alone (the 2026-12-05 bug, second sighting):
`[tasks]` kept its `extras/tasks` layer, and an all-`unmanaged` repo records no commit."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

import repo_kit
from repo_kit import files
from repo_kit.bootstrap import upgrade
from repo_kit.config import load_repo_config, with_version
from repo_kit.files import LOCK_NAME

ROOT = Path(__file__).parents[2]
SHA = "dcad5a8823ffe08401292d68aba7a7ff8bf134ef"


@pytest.fixture
def own(clone, monkeypatch):
    """A clone holding repo-kit's real config, lock and task file, at the pin (0.7.0)."""
    work = clone("work")
    lock = json.loads((ROOT / LOCK_NAME).read_text(encoding="utf-8"))
    for name in (".repo-kit.toml", LOCK_NAME, *lock["files"]):
        source = ROOT / name
        if source.is_file():
            (work / name).parent.mkdir(parents=True, exist_ok=True)
            (work / name).write_bytes(source.read_bytes())
    pin = load_repo_config(work).version
    monkeypatch.setattr(repo_kit, "__version__", pin)
    return work


def run(work, changed):
    return upgrade(work, "o", "origin", None, changed=changed, say=lambda _: None,
                   resolve_sha=lambda _v: SHA)  # fmt: skip


def test_the_real_lock_is_unchanged_by_an_upgrade_at_the_pin(own):
    before = (own / LOCK_NAME).read_bytes()
    changed: list[str] = []
    run(own, changed)
    assert (own / LOCK_NAME).read_bytes() == before
    assert changed == []
    assert "tasks.toml" in json.loads(before)["files"]


def test_tasks_toml_stays_in_the_plan_through_an_upgrade(own):
    config = load_repo_config(own)
    assert config.tasks_set
    assert with_version(config, "9.9.9").tasks_set
    plan = files.plan_sync(own, with_version(config, config.version), "o", "origin")
    assert "tasks.toml" in {f.path for f in plan.files if f.action is not files.Action.ORPHAN}


def test_a_lock_rewrite_is_always_listed_under_changed(own):
    lock = json.loads((own / LOCK_NAME).read_text(encoding="utf-8"))
    del lock["files"]["tasks.toml"]
    (own / LOCK_NAME).write_text(files.lock_text(lock), encoding="utf-8", newline="\n")
    changed: list[str] = []
    run(own, changed)
    assert "wrote .repo-kit.lock" in changed
    assert "tasks.toml" in json.loads((own / LOCK_NAME).read_text(encoding="utf-8"))["files"]


def test_unmanaged_callers_record_no_commit(own):
    run(own, [])
    lock = json.loads((own / LOCK_NAME).read_text(encoding="utf-8"))
    assert "ref_sha" not in lock and "ref_sha_version" not in lock
