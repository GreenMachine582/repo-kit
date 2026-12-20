from datetime import date

import pytest

from repo_kit.config import TasksConfig
from repo_kit.tasks import (
    BlameLine,
    Claim,
    Snapshot,
    parse_blame,
    parse_text,
    planned_release,
    release_due_warning,
    stale_warnings,
    status_commits,
    task_blocks,
    touched_dates,
)

TEXT = """\
schema = 1

[phases.later]
title = "Later"
order = 9
parked = true

[[tasks]]
id = "alpha"
title = "Alpha"
type = "feat"
acceptance = ["a"]
  [tasks.meta]
  note = "kept in alpha's block"

# --- a section comment: not part of alpha ---

[[tasks]]
title = "Bravo, id second"
id = "bravo"
type = "feat"
status = "done"

[phases.p1]
title = "One"
order = 1

[[tasks]]
id = "charlie"
title = "Charlie"
type = "feat"
phase = "later"
acceptance = ["c"]
"""
LINES = TEXT.splitlines()


def test_task_blocks():
    blocks = task_blocks(LINES)
    assert sorted(blocks) == ["alpha", "bravo", "charlie"]
    alpha = [LINES[i].strip() for i in blocks["alpha"]]
    assert alpha[0] == "[[tasks]]" and alpha[-1] == 'note = "kept in alpha\'s block"'
    assert not any(line.startswith("#") for line in alpha)
    bravo = [LINES[i].strip() for i in blocks["bravo"]]
    assert bravo[-1] == 'status = "done"'  # stops at [phases.p1]


def blamed(dates):
    """BlameLine per line; `dates` maps a line index to (sha, date), others are old."""
    old = ("a" * 40, date(2020, 1, 1))
    return [BlameLine(text, *dates.get(i, old)) for i, text in enumerate(LINES)]


def test_touched_is_the_newest_line_in_the_block():
    acceptance = LINES.index('acceptance = ["a"]')
    lines = blamed({acceptance: ("b" * 40, date(2026, 6, 1))})
    touched = touched_dates(lines)
    assert touched["alpha"] == date(2026, 6, 1)
    assert touched["bravo"] == date(2020, 1, 1)


def test_status_commits():
    status = LINES.index('status = "done"')
    commits = status_commits(blamed({status: ("c" * 40, date(2025, 1, 1))}))
    assert commits == {"bravo": "c" * 40}


def test_parse_blame():
    porcelain = (
        f"{'d' * 40} 1 1 1\nauthor x\ncommitter-time 1577880000\nsummary s\n\tfirst\n"
        f"{'0' * 40} 2 2\ncommitter-time 1764547200\n\tsecond\n"
    )
    lines = parse_blame(porcelain)
    assert [(line.text, line.sha[0], line.when) for line in lines] == [
        ("first", "d", date(2020, 1, 1)),
        ("second", "0", date(2025, 12, 1)),
    ]


def snap(states, touched=None, claims=None):
    file = parse_text(TEXT, "tasks.toml").file
    assert file is not None
    return Snapshot(file, states, claims or {}, True, "", touched or {})


TODAY = date(2026, 12, 1)
OLD = date(2026, 1, 1)


@pytest.mark.parametrize(
    ("state", "warns"),
    [("ready", True), ("waiting", True), ("blocked", True), ("parked", False)],
)
def test_stale_task_by_state(state, warns):
    s = snap({"alpha": state}, touched={"alpha": OLD})
    codes = [w.code for w in stale_warnings(s, TasksConfig(), TODAY, lambda _: False)]
    assert codes == (["stale_task"] if warns else [])


def test_fresh_task_and_zero_days_are_quiet():
    fresh = snap({"alpha": "ready"}, touched={"alpha": date(2026, 11, 20)})
    assert stale_warnings(fresh, TasksConfig(), TODAY, lambda _: False) == []
    old = snap({"alpha": "ready"}, touched={"alpha": OLD})
    assert stale_warnings(old, TasksConfig(stale_days=0), TODAY, lambda _: False) == []


def test_idle_claim():
    claims = {"alpha": Claim(local=True, last_commit=date(2026, 11, 1))}
    s = snap({"alpha": "in_progress"}, touched={"alpha": OLD}, claims=claims)
    warns = stale_warnings(s, TasksConfig(), TODAY, lambda _: False)
    assert [(w.code, w.task) for w in warns] == [("idle_claim", "alpha")]
    assert "30 days" in warns[0].message
    assert stale_warnings(s, TasksConfig(idle_claim_days=0), TODAY, lambda _: False) == []


def test_prune_after_release_only_when_released():
    s = snap({"bravo": "done"})
    warns = stale_warnings(s, TasksConfig(), TODAY, lambda task_id: task_id == "bravo")
    assert [(w.code, w.task) for w in warns] == [("prune_after_release", "bravo")]
    assert stale_warnings(s, TasksConfig(), TODAY, lambda _: False) == []


CHAIN = """schema = 1

[[tasks]]
id = "base"
title = "Base"
type = "feat"
status = "done"

[[tasks]]
id = "top"
title = "Top"
type = "feat"
status = "done"
depends_on = ["base"]
"""


def chain_snap():
    file = parse_text(CHAIN, "tasks.toml").file
    assert file is not None
    return Snapshot(file, {"base": "done", "top": "done"}, {}, True, "", {})


def test_unreleased_dependent_holds_back_its_released_dependency():
    warns = stale_warnings(chain_snap(), TasksConfig(), TODAY, lambda task_id: task_id == "base")
    assert warns == []


def test_both_are_warned_once_both_are_released():
    warns = stale_warnings(chain_snap(), TasksConfig(), TODAY, lambda _: True)
    assert sorted(w.task for w in warns) == ["base", "top"]


@pytest.mark.parametrize(
    ("count", "every", "planned", "due"),
    [
        (5, 5, False, True),
        (7, 5, False, True),
        (4, 5, False, False),
        (9, 0, False, False),
        (9, 5, True, False),
    ],
)
def test_release_due_fires_at_the_threshold_unless_off_or_planned(count, every, planned, due):
    warn = release_due_warning(count, every, planned, "v1.0.0")
    assert (warn is not None) == due
    if warn:
        assert warn.code == "release_due" and warn.task is None
        assert warn.message.startswith(f"{count} feat/fix commits since v1.0.0 (release_every = 5)")
        assert "add a release task" in warn.message


def test_release_due_with_no_tag_counts_from_the_first_commit():
    warn = release_due_warning(5, 5, False, None)
    assert warn is not None and "since the first commit" in warn.message


RELEASE = """\
schema = 1

[[tasks]]
id = "work"
title = "Work"
type = "feat"
status = "done"

[[tasks]]
id = "ship"
title = "Release"
type = "chore"
owner = "you"
depends_on = ["work"]
"""


@pytest.mark.parametrize(
    ("edit", "planned"),
    [
        (lambda t: t, True),
        (
            lambda t: t.replace('owner = "you"', 'owner = "lead"\nacceptance = ["x"]'),
            False,
        ),
        (lambda t: t.replace('depends_on = ["work"]\n', ""), False),
        (
            lambda t: t.replace('depends_on = ["work"]', 'depends_on = ["work"]\nstatus = "done"'),
            False,
        ),
        (lambda t: t.replace('type = "chore"', 'type = "feat"\nacceptance = ["x"]'), False),
    ],
    ids=["release task", "lead's", "no depends_on", "done", "not a chore"],
)
def test_planned_release_is_the_release_task_shape(edit, planned):
    result = parse_text(edit(RELEASE), "tasks.toml")
    assert result.file is not None, result.errors
    assert planned_release(result.file) == planned
