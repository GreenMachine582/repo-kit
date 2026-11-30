"""`rk tasks render` against a real clone: create, update, refuse, `--check`, the lock and the
`--json` document, and `rk tasks check` reporting a render that is out of sync."""

import json
import os
from pathlib import Path

import pytest
from harness import commit, git
from jsonschema import Draft202012Validator

import repo_kit
from repo_kit import lock
from repo_kit.cli import main
from repo_kit.files import markers

SCHEMAS = Path(repo_kit.__file__).parent / "schemas"
START, END = markers("TODO.md", "tasks")

TASKS = """\
schema = 1

[phases.p1]
title = "First"
order = 1

[[tasks]]
id = "alpha"
title = "Do the first thing"
type = "feat"
phase = "p1"
owner = "lead"
acceptance = ["a"]
"""


def validator(name):
    return Draft202012Validator(json.loads((SCHEMAS / name).read_text(encoding="utf-8")))


@pytest.fixture
def repo(clone):
    work = clone("local")
    git(work, "switch", "-q", "dev")
    commit(work, "tasks.toml", TASKS, "chore: add tasks")
    commit(work, ".repo-kit.toml", '[tasks]\nrender = "TODO.md"\n', "chore: render config")
    return work


def rk(cwd, capfd, *argv):
    old = Path.cwd()
    os.chdir(cwd)
    try:
        code = main(["tasks", *argv])
    finally:
        os.chdir(old)
    captured = capfd.readouterr()
    return code, captured.out, captured.err


def test_render_creates_the_file_with_only_the_block_then_does_nothing(repo, capfd):
    code, out, _ = rk(repo, capfd, "render")
    assert code == 0 and "created TODO.md" in out
    text = (repo / "TODO.md").read_text(encoding="utf-8")
    assert text.startswith(START + "\n## First\n") and text.endswith(END + "\n")
    assert "- [ ] **(lead)** Do the first thing" in text

    code, out, _ = rk(repo, capfd, "render")
    assert code == 0 and out.strip() == "Changed: nothing"


def test_render_updates_the_block_and_keeps_the_hand_written_text(repo, capfd):
    (repo / "TODO.md").write_text(
        f"# TODO\n\nintro\n\n{START}\nstale\n{END}\n\n## Decided\n- a thing\n", encoding="utf-8"
    )
    code, out, _ = rk(repo, capfd, "render")
    assert code == 0 and "updated TODO.md" in out
    text = (repo / "TODO.md").read_text(encoding="utf-8")
    assert text.startswith("# TODO\n\nintro\n\n") and "stale" not in text
    assert text.endswith("\n\n## Decided\n- a thing\n")
    # What it replaced is backed up in the Git dir, never in the working tree.
    backups = list(
        (Path(git(repo, "rev-parse", "--absolute-git-dir")) / "repo-kit").rglob("TODO.md")
    )
    assert len(backups) == 1 and "stale" in backups[0].read_text(encoding="utf-8")


def test_a_file_without_markers_is_refused_and_not_touched(repo, capfd):
    (repo / "TODO.md").write_text("# TODO\n\nmine\n", encoding="utf-8")
    code, _, err = rk(repo, capfd, "render")
    assert code == 1 and "render_no_markers" in err
    assert (repo / "TODO.md").read_text(encoding="utf-8") == "# TODO\n\nmine\n"

    code, out, _ = rk(repo, capfd, "render", "--json")
    doc = json.loads(out)
    validator("envelope.json").validate(doc)
    assert code == 1 and doc["errors"][0]["code"] == "render_no_markers" and doc["changed"] == []


def test_check_writes_nothing_and_fails_with_a_diff_when_out_of_sync(repo, capfd):
    code, out, err = rk(repo, capfd, "render", "--check")
    assert code == 1 and not (repo / "TODO.md").exists()
    assert "--- TODO.md (now)" in out and "+- [ ] **(lead)** Do the first thing" in out
    assert "render_out_of_sync" in err

    code, out, _ = rk(repo, capfd, "render", "--check", "--json")
    doc = json.loads(out)
    validator("envelope.json").validate(doc)
    validator("tasks-render.json").validate(doc["result"])
    assert code == 1 and doc["errors"][0]["code"] == "render_out_of_sync"
    assert doc["result"]["state"] == "created"
    assert "+- [ ] **(lead)** Do the first thing" in doc["result"]["diff"]

    rk(repo, capfd, "render")
    code, out, _ = rk(repo, capfd, "render", "--check")
    assert code == 0 and out.strip() == "TODO.md: in sync"


def test_json_reports_what_changed(repo, capfd):
    code, out, _ = rk(repo, capfd, "render", "--json")
    doc = json.loads(out)
    validator("envelope.json").validate(doc)
    validator("tasks-render.json").validate(doc["result"])
    assert code == 0 and doc["changed"] == ["created TODO.md"]
    assert doc["result"] == {
        "file": "tasks.toml",
        "present": True,
        "warnings": [],
        "render": "TODO.md",
        "state": "created",
        "diff": "",
    }


def test_tasks_check_reports_an_out_of_sync_render(repo, capfd):
    code, out, _ = rk(repo, capfd, "check", "--offline", "--json")
    doc = json.loads(out)
    validator("envelope.json").validate(doc)
    assert code == 1 and [e["code"] for e in doc["errors"]] == ["render_out_of_sync"]

    rk(repo, capfd, "render")
    code, out, _ = rk(repo, capfd, "check", "--offline", "--json")
    doc = json.loads(out)
    validator("tasks-check.json").validate(doc["result"])
    assert code == 0 and doc["errors"] == []

    commit(repo, "tasks.toml", TASKS.replace("first thing", "second thing"), "chore: edit")
    code, out, _ = rk(repo, capfd, "check", "--offline", "--json")
    assert code == 1 and json.loads(out)["errors"][0]["code"] == "render_out_of_sync"


def test_check_with_no_render_setting_has_nothing_to_compare(clone, capfd):
    work = clone("local")
    git(work, "switch", "-q", "dev")
    commit(work, "tasks.toml", TASKS, "chore: add tasks")
    code, out, _ = rk(work, capfd, "render", "--json")
    doc = json.loads(out)
    validator("tasks-render.json").validate(doc["result"])
    assert code == 0 and doc["result"]["state"] == "disabled" and doc["changed"] == []
    assert rk(work, capfd, "check", "--offline")[0] == 0


def test_without_a_task_file_render_says_so(clone, capfd):
    code, out, _ = rk(clone("local"), capfd, "render", "--json")
    doc = json.loads(out)
    validator("tasks-render.json").validate(doc["result"])
    assert code == 0 and doc["result"]["present"] is False


def test_render_holds_the_repo_lock(repo, capfd, monkeypatch):
    held = []
    real = lock.repo_lock

    def spy(cwd, *, command, say=None):
        held.append(command)
        return real(cwd, command=command, say=say)

    monkeypatch.setattr(lock, "repo_lock", spy)
    rk(repo, capfd, "render", "--check")
    assert held == []  # --check only reads
    rk(repo, capfd, "render")
    assert held == ["tasks render"]
