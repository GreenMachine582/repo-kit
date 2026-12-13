"""The task file: every validation code, cycles, derived state and the order `next` takes."""

import dataclasses

import pytest

from repo_kit.config import ConfigError, parse_repo_config, plain_relative_path
from repo_kit.github import PullRequest
from repo_kit.tasks import (
    Claim,
    Snapshot,
    derive_state,
    find_cycle,
    owner_matches,
    parse_text,
    pick_next,
    ready_tasks,
)

HEAD = 'schema = 1\n[phases.p1]\ntitle = "One"\norder = 1\n[phases.p2]\ntitle = "Two"\norder = 2\n'


def task(task_id="alpha", **fields):
    """One `[[tasks]]` block, with an acceptance line unless the test sets or drops it."""
    values = {"id": task_id, "title": "Do " + task_id, "type": "feat", "acceptance": ["it works"]}
    values.update(fields)
    lines = ["[[tasks]]"]
    for key, value in values.items():
        if value is None:
            continue
        lines.append(f"{key} = {value!r}".replace("'", '"').replace("True", "true"))
    return "\n".join(lines) + "\n"


def check(*blocks, head=HEAD, exists=None):
    return parse_text(head + "\n".join(blocks), "tasks.toml", exists)


def codes(result):
    return [e.code for e in result.errors]


def test_a_valid_file_has_defaults_and_no_problems():
    result = check(task("alpha"))
    assert result.errors == () and result.file is not None
    alpha = result.file.tasks[0]
    assert (alpha.owner, alpha.priority, alpha.status, alpha.issue) == ("any", 3, "open", 0)
    assert alpha.branch == "feat/alpha"


def test_every_problem_comes_back_at_once_with_its_key_path():
    result = check(
        task("alpha", depends_on=["ghost"], phase="nope"),
        task("alpha"),
        task("beta", type="weird"),
    )
    assert sorted(codes(result)) == [
        "bad_type",
        "duplicate_id",
        "unknown_dependency",
        "unknown_phase",
    ]
    messages = " ".join(e.message for e in result.errors)
    assert "tasks[0].depends_on[0]" in messages and "tasks[1].id" in messages
    assert all(e.message.startswith("tasks.toml: ") for e in result.errors)


@pytest.mark.parametrize(
    ("text", "code"),
    [
        ("schema = 2\n", "schema_version"),
        ("schema = 0\n", "schema_version"),
        ('schema = "1"\n', "schema_version"),
        ("title = 1\n", "schema_version"),
        ("this is not toml", "bad_toml"),
        ("schema = 1\nwhat = 1\n", "unknown_key"),
        ("schema = 1\nphases = 3\n", "bad_type"),
        ("schema = 1\ntasks = 3\n", "bad_type"),
        ('schema = 1\n[phases.P_1]\ntitle = "x"\norder = 1\n', "bad_id"),
        ('schema = 1\n[phases.ok-1]\ntitle = "x"\norder = 1\nextra = 1\n', "unknown_key"),
        ("schema = 1\n[phases.ok-1]\norder = 1\n", "bad_type"),
        ('schema = 1\n[phases.ok-1]\ntitle = "x"\n', "bad_type"),
        ('schema = 1\n[phases.ok-1]\ntitle = "x"\norder = 1\nparked = "yes"\n', "bad_type"),
        (
            'schema = 1\n[phases.aaa]\ntitle = "x"\norder = 1\n'
            '[phases.bbb]\ntitle = "y"\norder = 1\n',
            "duplicate_phase_order",
        ),
    ],
)
def test_file_level_codes(text, code):
    assert code in codes(parse_text(text, "tasks.toml"))


def test_a_newer_schema_says_to_upgrade_rk():
    result = parse_text("schema = 2\n", "tasks.toml")
    assert "upgrade rk" in result.errors[0].message


@pytest.mark.parametrize(
    ("block", "code"),
    [
        (task("Bad_Id"), "bad_id"),
        (task("a"), "bad_id"),
        (task("-lead"), "bad_id"),
        (task("alpha", type="nope"), "bad_type"),
        (task("alpha", type=None), "bad_type"),
        (task("alpha", title=None), "bad_type"),
        (task("alpha", title=""), "bad_type"),
        (task("alpha", title="x" * 73), "bad_type"),
        (task("alpha", title="Ends with a dot."), "bad_type"),
        (task("alpha", title="two\nlines"), "bad_type"),
        (task("alpha", owner="robot"), "bad_type"),
        (task("alpha", priority=5), "bad_type"),
        (task("alpha", priority=0), "bad_type"),
        (task("alpha", priority=True), "bad_type"),
        (task("alpha", status="started"), "bad_type"),
        (task("alpha", size="xl"), "bad_type"),
        (task("alpha", issue=-1), "bad_type"),
        (task("alpha", issue="12"), "bad_type"),
        (task("alpha", depends_on="beta"), "bad_type"),
        (task("alpha", acceptance="one string"), "bad_type"),
        (task("alpha", meta="x"), "bad_type"),
        (task("alpha", whatever=1), "unknown_key"),
        (task("alpha", phase="p9"), "unknown_phase"),
        (task("alpha", depends_on=["alpha"]), "self_dependency"),
        (task("alpha", depends_on=["zeta-1"]), "unknown_dependency"),
        (task("alpha", acceptance=None), "missing_acceptance"),
        (task("alpha", acceptance=[]), "missing_acceptance"),
        (task("alpha", status="blocked"), "blocked_reason"),
        (task("alpha", status="blocked", blocked_reason="  "), "blocked_reason"),
        (task("alpha", blocked_reason="why"), "blocked_reason"),
        (task("alpha", paths=["../outside"]), "bad_path"),
        (task("alpha", paths=["/abs"]), "bad_path"),
        (task("alpha", paths=["src/*.py"]), "bad_path"),
        (task("alpha", paths=["C:/x"]), "bad_path"),
        (task("alpha", paths=[""]), "bad_path"),
    ],
)
def test_task_level_codes(block, code):
    assert code in codes(check(block))


def test_a_task_that_does_not_need_acceptance_may_leave_it_out():
    blocks = [
        task("a-you", owner="you", acceptance=None),
        task("a-done", status="done", acceptance=None),
        task("a-drop", status="dropped", acceptance=None),
        task("a-block", status="blocked", blocked_reason="waits on legal", acceptance=None),
    ]
    assert check(*blocks).errors == ()


def test_blocked_with_dependencies_needs_no_reason():
    result = check(task("alpha"), task("beta", status="blocked", depends_on=["alpha"]))
    assert result.errors == ()


def test_dependency_cycle_lists_the_cycle():
    result = check(
        task("aaa", depends_on=["bbb"]),
        task("bbb", depends_on=["ccc"]),
        task("ccc", depends_on=["aaa"]),
    )
    assert codes(result) == ["dependency_cycle"]
    assert "aaa -> bbb -> ccc -> aaa" in result.errors[0].message


def test_self_dependency_is_not_also_a_cycle():
    assert codes(check(task("alpha", depends_on=["alpha"]))) == ["self_dependency"]


def test_find_cycle_on_graphs():
    assert find_cycle({"a": ["b"], "b": []}) is None
    assert find_cycle({"a": ["b"], "b": ["a"]}) == ["a", "b", "a"]
    assert find_cycle({"a": ["b"], "b": ["c"], "c": ["b"]}) == ["b", "c", "b"]
    assert find_cycle({"a": ["b", "c"], "b": ["d"], "c": ["d"], "d": []}) is None


def test_missing_path_is_a_warning_not_an_error():
    result = check(
        task("alpha", paths=["src/here.py", "src/gone.py"]), exists=lambda p: "here" in p
    )
    assert result.errors == ()
    assert [(w.code, w.task) for w in result.warnings] == [("path_missing", "alpha")]
    assert "tasks[0].paths[1]" in result.warnings[0].message


def test_no_exists_function_skips_the_path_warning():
    assert check(task("alpha", paths=["nowhere.py"])).warnings == ()


def test_depending_on_a_dropped_task_warns():
    result = check(task("aaa", status="dropped"), task("bbb", depends_on=["aaa"]))
    assert result.errors == ()
    assert [w.code for w in result.warnings] == ["depends_on_dropped"]


def test_meta_is_passed_through_unchecked():
    text = HEAD + task("alpha") + '[tasks.meta]\nanything = [1, "two"]\n'
    result = parse_text(text, "tasks.toml")
    assert result.file is not None and result.file.tasks[0].meta == {"anything": [1, "two"]}


# --- derived state ---------------------------------------------------------------------------


def _pr(state="open", merged=False):
    return PullRequest(1, state, merged, False, "dev", "feat/alpha")


def _file(*blocks, head=HEAD):
    result = check(*blocks, head=head)
    assert result.file is not None, result.errors
    return result.file


def state(file, task_id, claim=None):
    by_id = file.by_id()
    return derive_state(by_id[task_id], file, claim or Claim())


def test_stored_statuses_pass_through():
    file = _file(
        task("aaa", status="done"),
        task("bbb", status="dropped"),
        task("ccc", status="blocked", blocked_reason="why"),
    )
    assert [state(file, i) for i in ("aaa", "bbb", "ccc")] == ["done", "dropped", "blocked"]


def test_ready_waiting_and_parked():
    head = HEAD + '[phases.later]\ntitle = "L"\norder = 9\nparked = true\n'
    file = _file(
        task("aaa"),
        task("bbb", depends_on=["aaa"]),
        task("ccc", phase="later"),
        task("ddd", status="done"),
        task("eee", depends_on=["ddd"]),
        task("fff", status="dropped"),
        task("ggg", depends_on=["fff"]),
        head=head,
    )
    assert state(file, "aaa") == "ready"
    assert state(file, "bbb") == "waiting"
    assert state(file, "ccc") == "parked"
    assert state(file, "eee") == "ready"  # done unblocks
    assert state(file, "ggg") == "ready"  # dropped unblocks


def test_a_blocked_dependency_keeps_the_task_waiting():
    file = _file(
        task("aaa", status="blocked", blocked_reason="why"), task("bbb", depends_on=["aaa"])
    )
    assert state(file, "bbb") == "waiting"


def test_claims_decide_in_progress_and_shipped():
    file = _file(task("alpha"), task("beta", depends_on=["alpha"]))
    assert state(file, "alpha", Claim(local=True)) == "in_progress"
    assert state(file, "alpha", Claim(remote=True)) == "in_progress"
    assert state(file, "alpha", Claim(pr=_pr())) == "in_progress"
    assert state(file, "alpha", Claim(local=True, pr=_pr("closed", True))) == "shipped"
    assert state(file, "beta", Claim(local=True)) == "in_progress"  # a claim beats waiting


def test_a_claim_on_a_closed_task_changes_nothing():
    file = _file(task("alpha", status="done"))
    assert state(file, "alpha", Claim(local=True, pr=_pr())) == "done"


# --- next ------------------------------------------------------------------------------------


def snap_of(file, states=None):
    states = states or {t.id: derive_state(t, file, Claim()) for t in file.tasks}
    return Snapshot(file, states, {}, True, "")


def order(file, owner="lead"):
    return [t.id for t in ready_tasks(snap_of(file), owner)]


def test_next_sorts_by_phase_then_priority_then_file_position():
    file = _file(
        task("p2-first", phase="p2", priority=1),
        task("p1-low", phase="p1", priority=4),
        task("p1-high-b", phase="p1", priority=2),
        task("p1-high-a", phase="p1", priority=2),
        task("no-phase", priority=1),
    )
    assert order(file) == ["p1-high-b", "p1-high-a", "p1-low", "p2-first", "no-phase"]


def test_phase_order_is_not_declaration_order():
    head = 'schema = 1\n[phases.z-last]\ntitle = "Z"\norder = 2\n'
    head += '[phases.a-first]\ntitle = "A"\norder = 1\n'
    file = _file(task("tzz", phase="z-last"), task("taa", phase="a-first"), head=head)
    assert order(file) == ["taa", "tzz"]


def test_next_leaves_out_parked_waiting_and_you_tasks():
    head = HEAD + '[phases.later]\ntitle = "L"\norder = 9\nparked = true\n'
    file = _file(
        task("parked", phase="later"),
        task("mine", owner="you", acceptance=None),
        task("base"),
        task("after", depends_on=["base"]),
        task("any-owner", owner="any"),
        head=head,
    )
    assert order(file) == ["base", "any-owner"]
    assert order(file, "you") == ["mine"]
    assert pick_next(snap_of(file)).id == "base"


def test_next_is_none_when_nothing_is_ready():
    assert pick_next(snap_of(_file(task("aaa", status="done")))) is None


def test_owner_matching():
    assert owner_matches("lead", "lead") and owner_matches("any", "lead")
    assert not owner_matches("you", "lead")
    assert owner_matches("you", "you") and not owner_matches("any", "you")
    assert owner_matches("any", "any") and not owner_matches("lead", "any")


# --- [tasks] config --------------------------------------------------------------------------


def _config(text):
    import tomllib
    from pathlib import Path

    return parse_repo_config(tomllib.loads(text), Path(".repo-kit.toml"))


def test_tasks_table_defaults_and_values():
    assert _config("").tasks.file == "tasks.toml" and _config("").tasks.render == ""
    config = _config('[tasks]\nfile = "docs/tasks.toml"\nrender = "TODO.md"\n')
    assert (config.tasks.file, config.tasks.render) == ("docs/tasks.toml", "TODO.md")
    assert dataclasses.is_dataclass(config.tasks)
    assert (config.tasks.stale_days, config.tasks.idle_claim_days) == (90, 14)
    config = _config("[tasks]\nstale_days = 0\nidle_claim_days = 30\n")
    assert (config.tasks.stale_days, config.tasks.idle_claim_days) == (0, 30)
    assert _config("").tasks.release_every == 5
    assert _config("[tasks]\nrelease_every = 0\n").tasks.release_every == 0


@pytest.mark.parametrize(
    "text",
    [
        "[tasks]\nbogus = 1\n",
        '[tasks]\nfile = "../x.toml"\n',
        '[tasks]\nfile = "/x.toml"\n',
        '[tasks]\nfile = ""\n',
        '[tasks]\nrender = "*.md"\n',
        '[tasks]\nrender = "C:/x.md"\n',
        '[tasks]\nrender = "tasks.toml"\n',
        '[tasks]\nrender = "CHANGELOG.md"\n',
        '[tasks]\nrender = "changelog.md"\n',
        '[tasks]\nrender = ".repo-kit.toml"\n',
        "[tasks]\nfile = 3\n",
        "[tasks]\nstale_days = -1\n",
        "[tasks]\nidle_claim_days = -5\n",
        '[tasks]\nstale_days = "90"\n',
        "[tasks]\nstale_days = true\n",
        "[tasks]\nrelease_every = -1\n",
        '[tasks]\nrelease_every = "5"\n',
        "[tasks]\nrelease_every = true\n",
    ],
)
def test_tasks_table_errors(text):
    with pytest.raises(ConfigError):
        _config(text)


def test_plain_relative_path_is_the_env_dirs_rule():
    assert plain_relative_path("src/a.py") and plain_relative_path(".venv")
    for bad in ("", " ", ".", "..", "a/../b", "/a", "\\a", "a/", "a:b", "x*", ".git", "a/.git"):
        assert not plain_relative_path(bad), bad


def test_shipped_prs_lists_only_open_tasks_with_a_merged_pr():
    from repo_kit.tasks import Snapshot, shipped_prs

    file = _file(task("aaa"), task("bbb"), task("ccc", status="done"))
    merged = PullRequest(7, "closed", True, False, "dev", "feat/aaa")
    opened = PullRequest(8, "open", False, False, "dev", "feat/bbb")
    claims = {"aaa": Claim(pr=merged), "bbb": Claim(pr=opened)}
    states = {t.id: state(file, t.id, claims.get(t.id)) for t in file.tasks}
    snap = Snapshot(file, states, claims, True, "")
    assert [(t.id, pr.number) for t, pr in shipped_prs(snap)] == [("aaa", 7)]
