"""The `rk/1` envelope, and how `cli.main` maps errors to exit codes."""

import json

import pytest

from repo_kit import cli, output
from repo_kit.errors import EnvironmentProblem, Problem, RkError


def test_envelope_shape():
    doc = output.envelope("wt start", True, ["did a thing"], {"branch": "feat/x"})
    assert doc == {
        "schema": "rk/1",
        "command": "wt start",
        "ok": True,
        "changed": ["did a thing"],
        "result": {"branch": "feat/x"},
        "errors": [],
    }


def test_envelope_errors_carry_code_message_and_override():
    doc = output.envelope("wt done", False, [], None, [Problem("unpushed", "lost", "--x")])
    assert doc["errors"] == [{"code": "unpushed", "message": "lost", "override": "--x"}]


def test_emit_prints_one_json_document():
    said: list[str] = []
    output.emit(output.envelope("c", True, [], {"a": "é"}), said.append)
    assert len(said) == 1
    assert json.loads(said[0])["result"] == {"a": "é"}
    assert "é" in said[0]  # not escaped


def test_rkerror_defaults_and_keywords():
    plain = RkError("nope")
    assert (plain.code, plain.override, plain.exit_code) == ("refused", None, 1)
    assert plain.errors == [Problem("refused", "nope", None)]
    coded = RkError("nope", code="branch_exists", override="--force")
    assert coded.errors == [Problem("branch_exists", "nope", "--force")]


def test_collected_problems_are_the_errors():
    problems = [Problem("a", "one"), Problem("b", "two", "--b")]
    assert RkError("both", problems=problems).errors == problems


@pytest.mark.parametrize(
    ("error", "code"),
    [(RkError("refused"), 1), (EnvironmentProblem("no git"), 3)],
)
def test_main_exit_codes(monkeypatch, capsys, error, code):
    def boom(_args):
        raise error

    monkeypatch.setattr(cli, "_update_prs", boom)
    assert cli.main(["update-prs"]) == code
    assert str(error) in capsys.readouterr().err


def test_usage_error_exits_2():
    with pytest.raises(SystemExit) as exc:
        cli.main(["wt", "start"])
    assert exc.value.code == 2
