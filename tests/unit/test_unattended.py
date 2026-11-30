"""Unattended mode: env parsing, the flag, the guard, and the prompts it replaces."""

import json
import os

import pytest

from repo_kit import bootstrap, unattended
from repo_kit.cli import build_parser, main
from repo_kit.errors import RkError


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    # `main` writes the prompt variables into os.environ: have monkeypatch put them back.
    for name in (unattended.ENV, "GIT_TERMINAL_PROMPT", "GH_PROMPT_DISABLED"):
        monkeypatch.setenv(name, "")
    unattended.set_flag(False)
    yield
    unattended.set_flag(False)


@pytest.mark.parametrize("value", ["1", "true", "TRUE", "yes", " 1 "])
def test_env_on(monkeypatch, value):
    monkeypatch.setenv(unattended.ENV, value)
    assert unattended.enabled()


@pytest.mark.parametrize("value", ["", "0", "false", "no", "  "])
def test_env_off(monkeypatch, value):
    monkeypatch.setenv(unattended.ENV, value)
    assert not unattended.enabled()


def test_env_unset_is_off(monkeypatch):
    monkeypatch.delenv(unattended.ENV)
    assert not unattended.enabled()


def test_env_bad_value(monkeypatch):
    monkeypatch.setenv(unattended.ENV, "maybe")
    with pytest.raises(RkError) as caught:
        unattended.enabled()
    assert caught.value.code == "bad_unattended"


def test_flag_turns_it_on():
    unattended.set_flag(True)
    assert unattended.enabled()


def test_main_flag_sets_it_and_the_prompt_variables(monkeypatch):
    seen = []
    monkeypatch.setattr("repo_kit.cli._status", lambda args: seen.append(unattended.enabled()) or 0)
    assert main(["--unattended", "status"]) == 0
    assert seen == [True]
    assert os.environ["GIT_TERMINAL_PROMPT"] == "0"
    assert os.environ["GH_PROMPT_DISABLED"] == "1"


def test_main_follows_argv_for_the_flag(monkeypatch):
    monkeypatch.setattr("repo_kit.cli._status", lambda args: 0)
    unattended.set_flag(True)
    assert main(["status"]) == 0
    assert not unattended.enabled()


def test_prompt_variables_untouched_when_off(monkeypatch):
    monkeypatch.delenv("GIT_TERMINAL_PROMPT")
    monkeypatch.setattr("repo_kit.cli._status", lambda args: 0)
    main(["status"])
    assert "GIT_TERMINAL_PROMPT" not in os.environ


def test_bad_env_is_refused_by_main(monkeypatch, capsys):
    monkeypatch.setenv(unattended.ENV, "maybe")
    assert main(["status"]) == 1
    assert "RK_UNATTENDED" in capsys.readouterr().err


@pytest.fixture
def boom(monkeypatch):
    """Every handler that must not run raises loudly."""

    def fail(*a, **k):
        raise AssertionError("a person-only handler ran")

    for module, names in {
        "bootstrap": ["run_configure", "run_bootstrap", "install", "run_install"],
        "credentials": [
            "run_init",
            "run_set_app",
            "run_rotate",
            "run_add_recipient",
            "run_remove_recipient",
            "run_show",
            "run_recipients",
        ],
        "fleet": ["run_configure"],
        "worktree": ["remove_worktree", "done"],
    }.items():
        mod = __import__(f"repo_kit.{module}", fromlist=["x"])
        for name in names:
            if hasattr(mod, name):
                monkeypatch.setattr(mod, name, fail)
    monkeypatch.setattr("repo_kit.cli._github", lambda apply: fail)


@pytest.mark.parametrize(
    "argv",
    [
        ["github", "apply"],
        ["configure"],
        ["configure", "--replace-key"],
        ["bootstrap"],
        ["secrets", "init"],
        ["secrets", "show"],
        ["secrets", "recipients"],
        ["fleet", "configure"],
        ["secrets", "remove-recipient", "x", "--include-self"],
    ],
)
def test_person_only_refused(argv, boom, capsys):
    assert main(["--unattended", *argv]) == 1
    assert "for a person" in capsys.readouterr().err


def test_person_only_via_env(boom, monkeypatch):
    monkeypatch.setenv(unattended.ENV, "1")
    assert main(["github", "apply"]) == 1


def test_override_refusal_is_an_envelope(boom, capsys):
    assert main(["--unattended", "wt", "done", "--json", "--discard-changes"]) == 1
    doc = json.loads(capsys.readouterr().out)
    assert doc["command"] == "wt done" and not doc["ok"] and doc["result"] is None
    assert doc["errors"][0]["code"] == "unattended_override"
    assert "--discard-changes" in doc["errors"][0]["message"]


@pytest.mark.parametrize(
    "flags",
    [
        ["--allow-unmerged"],
        ["--discard-changes"],
        ["--delete-unpushed"],
        ["--allow-unmerged", "--delete-unpushed"],
    ],
)
def test_overrides_refused(flags, boom, capsys):
    assert main(["--unattended", "wt", "done", "x", *flags]) == 1
    err = capsys.readouterr().err
    for flag in flags:
        assert flag in err


@pytest.mark.parametrize(
    "argv",
    [
        ["wt", "done"],
        ["wt", "done", "feat/x"],
        ["wt", "start", "feat/x"],
        ["wt", "sync"],
        ["wt", "list"],
        ["status"],
        ["doctor"],
        ["github"],
        ["github", "diff"],
        ["sync", "--check"],
    ],
)
def test_guard_lets_these_through(argv):
    unattended.guard(build_parser().parse_args(["--unattended", *argv]))


def test_ask_needs_a_person_when_on():
    unattended.set_flag(True)
    with pytest.raises(RkError) as caught:
        bootstrap.ask("Take over x?")
    assert caught.value.code == "needs_person"
    assert "Take over x?" in str(caught.value)


def test_ask_unchanged_when_off(monkeypatch, capsys):
    monkeypatch.setattr("sys.stdin", type("S", (), {"isatty": lambda self: False})())
    assert bootstrap.ask("Q?") is False
    assert "Not asked" in capsys.readouterr().out
