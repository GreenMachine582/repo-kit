"""Rendering the task file into the block of the `render` file: phase order, parked phases, the
blocked suffix, what is left out, and the refusal to write into a file with no block."""

from __future__ import annotations

from pathlib import Path

import pytest

from repo_kit.config import TasksConfig
from repo_kit.errors import RkError
from repo_kit.files import markers
from repo_kit.tasks import Loaded, parse_text, plan_render, plan_render_text, render_block

START, END = markers("TODO.md", "tasks")

TEXT = """\
schema = 1

[phases.late]
title = "Late"
order = 20
done_when = "it is all done."

[phases.early]
title = "Early"
order = 1
summary = "Some **markdown** prose.\\n\\n- a point"
done_when = "every check holds."

[phases.later]
title = "Parked ideas"
order = 99
parked = true

[phases.empty]
title = "Nothing open"
order = 50

[[tasks]]
id = "late-one"
title = "A late task"
type = "feat"
phase = "late"
owner = "lead"
acceptance = ["x"]

[[tasks]]
id = "early-two"
title = "Second in file, first by phase"
type = "fix"
phase = "early"
owner = "you"

[[tasks]]
id = "early-one"
title = "Blocked by a reason"
type = "feat"
phase = "early"
owner = "any"
status = "blocked"
blocked_reason = "waiting\\non the container"
issue = 12

[[tasks]]
id = "early-three"
title = "Blocked on another task"
type = "feat"
phase = "early"
owner = "you"
status = "blocked"
depends_on = ["early-two"]

[[tasks]]
id = "idea"
title = "A parked idea"
type = "feat"
phase = "later"
owner = "lead"
acceptance = ["x"]

[[tasks]]
id = "finished"
title = "Already shipped"
type = "feat"
phase = "early"
status = "done"

[[tasks]]
id = "dropped-one"
title = "Never mind"
type = "feat"
phase = "empty"
status = "dropped"

[[tasks]]
id = "loose"
title = "No phase at all"
type = "chore"
owner = "lead"
acceptance = ["x"]
"""

EXPECTED = """\
## Early

Some **markdown** prose.

- a point

Done when every check holds.

- [ ] **(you)** Second in file, first by phase
- [ ] **(any)** Blocked by a reason (blocked: waiting on the container) #12
- [ ] **(you)** Blocked on another task (blocked: waiting on early-two)

## Late

Done when it is all done.

- [ ] **(lead)** A late task

## Parked ideas

- **(lead)** A parked idea

## Other

- [ ] **(lead)** No phase at all
"""


def parsed(text: str = TEXT):
    result = parse_text(text, "tasks.toml")
    assert result.file is not None, result.errors
    return result


def loaded(root: Path, render: str = "TODO.md", text: str = TEXT) -> Loaded:
    result = parsed(text)
    config = TasksConfig(render=render)
    return Loaded(root, config, root / "tasks.toml", True, result, ())


def test_the_block_is_phases_in_order_then_other():
    block = render_block(parsed().file)
    assert [line for line in block.splitlines() if line.startswith("## ")] == [
        "## Early",
        "## Late",
        "## Parked ideas",
        "## Other",
    ]


def test_the_whole_block():
    # Open and blocked tasks get a checkbox, a parked phase is a plain list, and a phase with
    # nothing open is left out.
    assert render_block(parsed().file) == EXPECTED


def test_done_dropped_and_empty_phases_are_left_out():
    block = render_block(parsed().file)
    assert "Already shipped" not in block and "Never mind" not in block
    assert "Nothing open" not in block


def test_tasks_stay_in_file_order_within_a_phase():
    lines = [line for line in render_block(parsed().file).splitlines() if "**(" in line]
    assert [line.split("** ", 1)[1].split(" (")[0].split(" #")[0] for line in lines[:3]] == [
        "Second in file, first by phase",
        "Blocked by a reason",
        "Blocked on another task",
    ]


def test_nothing_open_gives_an_empty_block():
    text = 'schema = 1\n[[tasks]]\nid = "gone"\ntitle = "Done"\ntype = "feat"\nstatus = "done"\n'
    assert render_block(parsed(text).file) == ""


def test_a_missing_file_is_created_holding_only_the_block(tmp_path):
    plan = plan_render(loaded(tmp_path))
    assert plan.current is None and plan.state == "created" and not plan.in_sync
    assert plan.wanted == f"{START}\n{render_block(parsed().file)}{END}\n"


def test_a_file_without_markers_is_refused_and_untouched(tmp_path):
    todo = tmp_path / "TODO.md"
    todo.write_text("# TODO\n\nhand-written\n", encoding="utf-8")
    with pytest.raises(RkError) as caught:
        plan_render(loaded(tmp_path))
    assert caught.value.code == "render_no_markers"
    assert START in str(caught.value) and END in str(caught.value)
    assert todo.read_text(encoding="utf-8") == "# TODO\n\nhand-written\n"


@pytest.mark.parametrize(
    "text",
    [f"{START}\n", f"{END}\n{START}\n", f"{START}\n{END}\n{START}\n{END}\n"],
    ids=["start only", "out of order", "repeated"],
)
def test_broken_markers_are_refused_too(tmp_path, text):
    (tmp_path / "TODO.md").write_text(text, encoding="utf-8")
    with pytest.raises(RkError) as caught:
        plan_render(loaded(tmp_path))
    assert caught.value.code == "render_no_markers"


def test_plan_render_text_judges_given_text_not_the_disk(tmp_path):
    # The pre-commit check passes the staged text: what's on disk must not matter.
    file, path = parsed().file, tmp_path / "TODO.md"
    wanted = f"{START}\n{render_block(file)}{END}\n"
    assert plan_render_text(file, "TODO.md", path, wanted).in_sync
    assert plan_render_text(file, "TODO.md", path, wanted.replace("\n", "\r\n")).in_sync
    assert plan_render_text(file, "TODO.md", path, None).state == "created"
    assert plan_render_text(file, "TODO.md", path, f"{START}\nold\n{END}\n").state == "updated"
    with pytest.raises(RkError) as caught:
        plan_render_text(file, "TODO.md", path, "no markers\n")
    assert caught.value.code == "render_no_markers"
    assert not path.exists()


def test_text_outside_the_markers_is_kept(tmp_path):
    (tmp_path / "TODO.md").write_text(
        f"# TODO\n\nintro\n\n{START}\nold block\n{END}\n\n## Decided\n- a thing\n", encoding="utf-8"
    )
    plan = plan_render(loaded(tmp_path))
    assert plan.state == "updated" and not plan.in_sync
    assert plan.wanted.startswith("# TODO\n\nintro\n\n" + START + "\n## Early\n")
    assert plan.wanted.endswith(END + "\n\n## Decided\n- a thing\n")
    assert "old block" not in plan.wanted
    assert "-old block" in plan.diff() and "+## Early" in plan.diff()


def test_a_file_that_is_current_is_in_sync(tmp_path):
    (tmp_path / "TODO.md").write_text(plan_render(loaded(tmp_path)).wanted, encoding="utf-8")
    plan = plan_render(loaded(tmp_path))
    assert plan.in_sync and plan.state == "in_sync" and plan.diff() == ""


def test_crlf_files_are_in_sync_and_stay_crlf(tmp_path):
    wanted = plan_render(loaded(tmp_path)).wanted
    (tmp_path / "TODO.md").write_bytes(wanted.replace("\n", "\r\n").encode("utf-8"))
    plan = plan_render(loaded(tmp_path))
    assert plan.in_sync and plan.crlf


def test_a_task_edit_makes_the_file_out_of_sync(tmp_path):
    (tmp_path / "TODO.md").write_text(plan_render(loaded(tmp_path)).wanted, encoding="utf-8")
    edited = TEXT.replace("A late task", "A renamed late task")
    plan = plan_render(loaded(tmp_path, text=edited))
    assert not plan.in_sync
    assert "-- [ ] **(lead)** A late task" in plan.diff()
    assert "+- [ ] **(lead)** A renamed late task" in plan.diff()


def test_phase_summary_must_be_a_string():
    text = 'schema = 1\n[phases.p]\ntitle = "P"\norder = 1\nsummary = 3\n'
    result = parse_text(text, "tasks.toml")
    assert [e.code for e in result.errors] == ["bad_type"]
