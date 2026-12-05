"""The commit and PR title rules in `checks.py`."""

from __future__ import annotations

from pathlib import Path

import pytest

from repo_kit.checks import (
    TYPES,
    check_header,
    check_pr_title,
    check_zizmor_suppressions,
    header_of,
    parse_header,
    run_zizmor_reasons,
)


@pytest.mark.parametrize("kind", TYPES)
def test_every_type_parses(kind):
    header = parse_header(f"{kind}: do the thing")
    assert header is not None
    assert (header.type, header.scope, header.breaking) == (kind, None, False)


def test_scope_and_breaking_mark():
    header = parse_header("feat(api)!: drop v1")
    assert header is not None
    assert (header.type, header.scope, header.breaking, header.subject) == (
        "feat",
        "api",
        True,
        "drop v1",
    )


@pytest.mark.parametrize(
    ("line", "problem"),
    [
        ("Add a thing", "not a conventional commit"),
        ("feature: add a thing", "unknown type `feature`"),
        ("Feat: add a thing", "the type must be lower case: `feat`"),
        ("feat:add a thing", "put a space after the `:`"),
        ("feat:  add a thing", "use exactly one space after the `:`"),
        ("feat: ", "the description after `: ` is empty"),
        ("feat(api) add a thing", "not a conventional commit"),
        ("", "the first line is empty"),
        ('Revert "feat: add a thing"', "not a conventional commit"),
    ],
)
def test_bad_headers_say_why(line, problem):
    assert parse_header(line) is None
    (found,) = check_header(line, 100)
    assert found.startswith(problem)


def test_header_length_limit():
    at_limit = "feat: " + "x" * 94
    assert len(at_limit) == 100
    assert check_header(at_limit, 100) == []
    assert check_header(at_limit + "x", 100) == ["the first line is 101 characters, over 100"]


def test_a_long_bad_header_reports_both_problems():
    assert len(check_header("x" * 120, 100)) == 2


@pytest.mark.parametrize(
    ("message", "header"),
    [
        ("feat: x\n\nbody\n", "feat: x"),
        ("\n\n  \nfeat: x\n", "feat: x"),
        ("# Please enter the commit message\nfeat: x\n# comment\n", "feat: x"),
        ("feat: x\r\n\r\nbody\r\n", "feat: x"),
        ("feat: x  \n", "feat: x"),
        ("# only comments\n", ""),
        (
            "# ------------------------ >8 ------------------------\ndiff --git a b\n",
            "",
        ),
    ],
)
def test_header_of_reads_the_first_line_git_keeps(message, header):
    assert header_of(message) == header


@pytest.mark.parametrize(
    "title", ["Add the folder picker", "Fix the flaky test", "Feature flags: a first cut"]
)
def test_plain_titles_pass_not_conventional(title):
    assert check_pr_title(title, "not-conventional") is None


@pytest.mark.parametrize("title", ["feat: add x", "Feat: add x", "fix(api)!: y", "CHORE: z"])
def test_conventional_titles_fail_not_conventional(title):
    problem = check_pr_title(title, "not-conventional")
    assert problem is not None
    assert "count that change twice" in problem


@pytest.mark.parametrize("rule", ["not-conventional", "conventional"])
@pytest.mark.parametrize("title", ["release: 1.4.0", "chore(main): release 1.4.0"])
def test_release_titles_pass_either_rule(rule, title):
    assert check_pr_title(title, rule) is None


@pytest.mark.parametrize("rule", ["not-conventional", "conventional"])
def test_dependabot_titles_pass_either_rule(rule):
    title = "ci: Bump actions/checkout from 7.0.0 to 7.0.1"
    assert check_pr_title(title, rule, "dependabot[bot]") is None


@pytest.mark.parametrize("author", [None, "octocat", "dependabot", "Dependabot[bot]"])
def test_only_dependabots_own_login_is_exempt(author):
    assert check_pr_title("ci: Bump x from 1 to 2", "not-conventional", author) is not None


def test_the_conventional_rule_requires_a_conventional_title():
    assert check_pr_title("feat: add x", "conventional") is None
    problem = check_pr_title("Add x", "conventional")
    assert problem is not None
    assert problem.startswith("the PR title must be a conventional commit")


def wf(*lines: str) -> dict[str, str]:
    return {".github/workflows/a.yml": "\n".join(lines)}


def test_zizmor_ignore_with_a_reason_passes():
    ok = wf("on: # zizmor: ignore[dangerous-triggers] -- nothing from the trigger run reaches this")
    assert check_zizmor_suppressions(ok) == []
    many = wf("uses: x # zizmor: ignore[a,b] -- both are fine here")
    assert check_zizmor_suppressions(many) == []


@pytest.mark.parametrize(
    "line",
    [
        "on: # zizmor: ignore[dangerous-triggers]",
        "on: # zizmor: ignore[dangerous-triggers] because",
        "on: # zizmor: ignore[dangerous-triggers] --",
        "on: # zizmor: ignore[dangerous-triggers]   ",
    ],
)
def test_zizmor_ignore_without_a_reason_fails(line):
    [problem] = check_zizmor_suppressions(wf("name: a", line))
    assert problem.startswith(".github/workflows/a.yml:2:")
    assert "reason" in problem


@pytest.mark.parametrize("line", ["on: # zizmor: ignore -- why", "on: # zizmor: ignore[] -- why"])
def test_zizmor_ignore_must_name_a_rule(line):
    [problem] = check_zizmor_suppressions(wf(line))
    assert "name the rule" in problem


def test_a_zizmor_config_may_not_disable_an_audit():
    config = "rules:\n  unpinned-uses:\n    config:\n      policies:\n        '*': ref-pin\n"
    assert check_zizmor_suppressions({}, config) == []
    off = "rules:\n  template-injection:\n    disable: true\n"
    [problem] = check_zizmor_suppressions({}, off)
    assert ".github/zizmor.yml:3:" in problem
    assert check_zizmor_suppressions({}, "rules:\n  x:\n    disable: false\n") == []
    assert check_zizmor_suppressions({}, "rules:\n  x:\n    # disable: true\n") == []


def test_run_zizmor_reasons_scans_the_workflows_folder(tmp_path):
    import subprocess

    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    folder = tmp_path / ".github" / "workflows"
    folder.mkdir(parents=True)
    (folder / "ok.yml").write_text("on: # zizmor: ignore[r] -- fine\n", encoding="utf-8")
    out: list[str] = []
    assert run_zizmor_reasons(tmp_path, say=out.append) == 0
    (folder / "bad.yaml").write_text("on: # zizmor: ignore[r]\n", encoding="utf-8")
    found: dict[str, object] = {}
    assert run_zizmor_reasons(tmp_path, say=out.append, found=found) == 1
    assert found["files"] == 2
    assert "bad.yaml:1" in out[-1]


def test_repo_kits_own_suppressions_all_give_reasons():
    root = Path(__file__).parents[2]
    workflows = {
        p.relative_to(root).as_posix(): p.read_text(encoding="utf-8")
        for p in (root / ".github" / "workflows").glob("*.yml")
    }
    assert check_zizmor_suppressions(workflows) == []
