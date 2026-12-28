"""Memory layers: which files load for a repo, in what order, and within what budget."""

from __future__ import annotations

import io
import json
import sys
from pathlib import Path

import pytest
from harness import git
from jsonschema import Draft202012Validator

import repo_kit
from repo_kit import memory
from repo_kit.cli import main

SCHEMAS = Path(repo_kit.__file__).parent / "schemas"
PLUGIN = Path(__file__).parents[2] / "plugins" / "repo-kit"


def write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode("utf-8"))
    return path


@pytest.fixture
def roots(tmp_path, monkeypatch):
    plugin, local = tmp_path / "plugin", tmp_path / "local"
    monkeypatch.setenv(memory.ENV_DIR, str(local))
    monkeypatch.delenv(memory.ENV_PLUGIN_ROOT, raising=False)
    return plugin, local


def names(comp: memory.Composition) -> list[list[str]]:
    return [[f"{n.origin}:{n.name}" for n in layer.notes] for layer in comp.layers]


def test_layers_load_global_then_repo_plugin_before_local(roots):
    plugin, local = roots
    write(plugin / "memory" / "global" / "b.md", "plugin b")
    write(plugin / "memory" / "global" / "a.md", "plugin a")
    write(local / "global" / "c.md", "local c")
    write(local / "repos" / "o-r" / "x.md", "local x")
    write(local / "repos" / "o-other" / "y.md", "not this repo")
    comp = memory.compose({"plugin": plugin / "memory", "local": local}, "o-r")
    assert names(comp) == [["plugin:a", "plugin:b", "local:c"], ["local:x"]]
    text = comp.text(local)
    assert text.index("plugin a") < text.index("local c") < text.index("local x")
    assert "not this repo" not in text
    assert f"{local.as_posix()}/repos/o-r/" in text


def test_a_local_file_replaces_the_plugin_file_of_the_same_name(roots):
    plugin, local = roots
    write(plugin / "memory" / "global" / "pr-titles.md", "public rule")
    write(local / "global" / "pr-titles.md", "my rule")
    comp = memory.compose({"plugin": plugin / "memory", "local": local}, None)
    assert names(comp) == [["local:pr-titles"], []]
    assert "public rule" not in comp.text(local)


def test_a_repo_file_can_override_global_files(roots):
    plugin, local = roots
    write(plugin / "memory" / "global" / "pr-titles.md", "plain titles")
    write(plugin / "memory" / "global" / "keep.md", "kept")
    write(
        local / "repos" / "o-r" / "titles.md",
        "---\nname: titles\noverrides: [pr-titles.md, missing]\n---\nconventional titles here\n",
    )
    comp = memory.compose({"plugin": plugin / "memory", "local": local}, "o-r")
    assert names(comp) == [["plugin:keep"], ["local:titles"]]
    assert comp.layers[0].skipped == ["plugin:pr-titles"]
    text = comp.text(local)
    assert "conventional titles here" in text
    assert "overrides:" not in text  # frontmatter is dropped


def test_a_global_note_with_repos_loads_only_in_matching_repos(roots, capsys):
    plugin, local = roots
    write(local / "global" / "all.md", "everywhere")
    write(local / "global" / "family.md", "---\nrepos: [o-pkg-*, O-App]\n---\nfamily only")
    rooted = {"plugin": None, "local": local}
    assert names(memory.compose(rooted, "o-pkg-core"))[0] == ["local:all", "local:family"]
    assert names(memory.compose(rooted, "o-app"))[0] == ["local:all", "local:family"]
    assert names(memory.compose(rooted, "o-other"))[0] == ["local:all"]
    assert names(memory.compose(rooted, None))[0] == ["local:all"]
    # check lists a repo's global layer when the filter changes it
    write(local / "repos" / "o-pkg-core" / "x.md", "x")
    write(local / "repos" / "o-other" / "y.md", "y")
    assert main(["memory", "check", "--plugin-root", str(plugin), "--json"]) == 0
    layers = json.loads(capsys.readouterr().out)["result"]["layers"]
    assert [(e["repo"], e["layer"]) for e in layers] == [
        (None, "global"),
        ("o-other", "repo"),
        ("o-pkg-core", "global"),
        ("o-pkg-core", "repo"),
    ]


def test_crlf_and_bom_are_normalised(roots):
    _, local = roots
    write(local / "global" / "a.md", "\ufeff---\r\nname: a\r\n---\r\nline one\r\nline two\r\n")
    text = memory.compose({"plugin": None, "local": local}, None).text(local)
    assert "\r" not in text
    assert '<memory layer="global" source="local:a">\nline one\nline two\n</memory>' in text


def test_over_budget_files_are_indexed_with_their_description(roots, monkeypatch):
    _, local = roots
    monkeypatch.setitem(memory.BUDGETS, "global", 120)
    write(local / "global" / "a.md", "x" * 50)
    write(local / "global" / "b.md", '---\ndescription: "why b matters"\n---\n' + "y" * 50)
    write(local / "global" / "c.md", "z")
    comp = memory.compose({"plugin": None, "local": local}, None)
    assert names(comp)[0] == ["local:a"]
    assert [n.label for n in comp.layers[0].dropped] == ["local:b", "local:c"]
    text = comp.text(local)
    assert "y" * 50 not in text
    assert f"- local:b: why b matters ({(local / 'global' / 'b.md').as_posix()})" in text
    assert "- local:c (" in text


def test_the_index_stops_with_a_count_when_the_cap_is_near(roots, monkeypatch):
    _, local = roots
    monkeypatch.setitem(memory.BUDGETS, "repo", 10)
    monkeypatch.setattr(memory, "CAP", 1500)
    for i in range(40):
        write(local / "repos" / "o-r" / f"note-{i:02}.md", "---\ndescription: d\n---\nbody")
    text = memory.compose({"plugin": None, "local": local}, "o-r").text(local)
    assert len(text) <= 1500
    assert "- local:note-00: d" in text
    assert "more, in " in text
    assert "note-39" not in text


def test_nothing_to_load_prints_nothing(roots):
    plugin, local = roots
    assert memory.compose({"plugin": plugin, "local": local}, "o-r").text(local) == ""


def test_budgets_and_rules_fit_the_session_start_cap():
    long_path = Path("C:/Users/someone-with-a-long-name/.claude/memory")
    rules = memory.SAVE_RULE.format(local=long_path.as_posix(), slug="x" * 60 + "-" + "y" * 60)
    assert sum(memory.BUDGETS.values()) + len(rules) + 400 < 10_000


@pytest.mark.parametrize(
    "url",
    [
        "https://github.com/Owner/Name.git",
        "git@github.com:Owner/Name.git",
        "https://github.com/Owner/Name",
    ],
)
def test_slug_comes_from_origin(tmp_path, url):
    git(tmp_path, "init", "-q")
    git(tmp_path, "remote", "add", "origin", url)
    assert memory.repo_slug(tmp_path) == "Owner-Name"
    sub = tmp_path / "deep" / "dir"
    sub.mkdir(parents=True)
    assert memory.repo_slug(sub) == "Owner-Name"


def test_no_slug_without_a_github_origin(tmp_path):
    assert memory.repo_slug(tmp_path) is None
    git(tmp_path, "init", "-q")
    assert memory.repo_slug(tmp_path) is None
    git(tmp_path, "remote", "add", "origin", "https://gitlab.com/o/r.git")
    assert memory.repo_slug(tmp_path) is None


def test_hook_reads_cwd_from_stdin_and_never_fails(roots, tmp_path, capsys):
    plugin, local = roots
    write(local / "repos" / "o-r" / "x.md", "repo note")
    repo = tmp_path / "clone"
    repo.mkdir()
    git(repo, "init", "-q")
    git(repo, "remote", "add", "origin", "https://github.com/o/r.git")
    assert memory.run_hook(plugin, io.StringIO(json.dumps({"cwd": str(repo)}))) == 0
    assert "repo note" in capsys.readouterr().out
    payload = "﻿" + json.dumps({"cwd": str(repo)})
    assert memory.run_hook(plugin, io.StringIO(payload)) == 0
    assert "repo note" in capsys.readouterr().out
    assert memory.run_hook(plugin, io.StringIO("not json")) == 0
    assert "rk memory:" in capsys.readouterr().err


def test_hook_writes_utf8_even_on_a_cp1252_stdout(roots, monkeypatch):
    plugin, local = roots
    write(local / "global" / "x.md", "a `feat: …` title → twice")
    raw = io.BytesIO()
    stdout = io.TextIOWrapper(raw, encoding="cp1252", newline="")
    monkeypatch.setattr(sys, "stdout", stdout)
    assert memory.run_hook(plugin, io.StringIO("{}")) == 0
    stdout.flush()
    assert "a `feat: …` title → twice" in raw.getvalue().decode("utf-8")


def test_unreadable_file_is_an_error(roots):
    _, local = roots
    (local / "global").mkdir(parents=True)
    (local / "global" / "bad.md").write_bytes(b"\xff\xfe\x00bad")
    with pytest.raises(repo_kit.errors.RkError, match="not UTF-8"):
        memory.compose({"plugin": None, "local": local}, None)


def test_the_hook_skips_an_unreadable_file_and_keeps_the_rest(roots, capsys):
    plugin, local = roots
    write(local / "global" / "good.md", "good note")
    (local / "global" / "bad.md").write_bytes(b"\xff\xfe\x00bad")
    assert memory.run_hook(plugin, io.StringIO("{}")) == 0
    out, err = capsys.readouterr()
    assert "good note" in out
    assert "skipped" in err and "bad.md" in err


def _valid(schema: str, doc: dict) -> None:
    for name, part in (("envelope.json", doc), (schema, doc["result"])):
        Draft202012Validator(json.loads((SCHEMAS / name).read_text(encoding="utf-8"))).validate(
            part
        )


def test_show_json(roots, capsys):
    plugin, local = roots
    write(plugin / "memory" / "global" / "a.md", "a")
    write(local / "repos" / "o-r" / "b.md", "b")
    assert main(["memory", "show", "--repo", "o/r", "--plugin-root", str(plugin), "--json"]) == 0
    doc = json.loads(capsys.readouterr().out)
    _valid("memory-show.json", doc)
    assert doc["result"]["repo"] == "o-r"
    assert [layer["files"] for layer in doc["result"]["layers"]] == [["plugin:a"], ["local:b"]]


def test_show_rejects_a_bad_repo(roots, capsys):
    assert main(["memory", "show", "--repo", "nope"]) == 1
    assert "owner/name" in capsys.readouterr().err


def test_check_json_reports_every_repo_folder(roots, capsys, monkeypatch):
    plugin, local = roots
    monkeypatch.setitem(memory.BUDGETS, "repo", 80)
    write(local / "global" / "a.md", "a")
    write(local / "repos" / "o-r" / "b.md", "b")
    write(local / "repos" / "o-big" / "c.md", "c" * 100)
    # A local layer over budget is indexed, not an error.
    assert main(["memory", "check", "--plugin-root", str(plugin), "--json"]) == 0
    doc = json.loads(capsys.readouterr().out)
    _valid("memory-check.json", doc)
    assert [(e["repo"], e["layer"], e["dropped"]) for e in doc["result"]["layers"]] == [
        (None, "global", []),
        ("o-big", "repo", ["local:c"]),
        ("o-r", "repo", []),
    ]
    # The plugin's layer must fit.
    write(plugin / "memory" / "repos" / "o-r" / "big.md", "p" * 100)
    assert main(["memory", "check", "--plugin-root", str(plugin), "--json"]) == 1
    doc = json.loads(capsys.readouterr().out)
    assert [e["code"] for e in doc["errors"]] == ["memory_over_budget"]
    assert "plugin:big" in doc["errors"][0]["message"]


def test_the_shipped_public_layer_is_within_budget(roots, capsys):
    assert main(["memory", "check", "--plugin-root", str(PLUGIN), "--no-local"]) == 0
    assert "global:" in capsys.readouterr().out
