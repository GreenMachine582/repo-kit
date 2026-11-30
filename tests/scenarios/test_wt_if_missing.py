"""`rk wt start --if-missing` (reuse, repair, refuse), the setup marker and the setup warning."""

import json
import os
import sys
from pathlib import Path

import pytest
from harness import commit, git
from jsonschema import Draft202012Validator

import repo_kit
from repo_kit.cli import main
from repo_kit.config import UserConfig
from repo_kit.errors import RkError
from repo_kit.worktree import Context, start_worktree

SCHEMAS = Path(repo_kit.__file__).parent / "schemas"


def _setup_script(tmp_path: Path) -> Path:
    """A setup command: appends a line to a counter file, then creates the files it's given."""
    script = tmp_path / "setup_script.py"
    script.write_text(
        "import sys\n"
        "from pathlib import Path\n"
        "with open(sys.argv[1], 'a') as f:\n"
        "    f.write('ran\\n')\n"
        "for name in sys.argv[2:]:\n"
        "    p = Path(name)\n"
        "    p.parent.mkdir(parents=True, exist_ok=True)\n"
        "    p.write_text('x')\n",
        encoding="utf-8",
    )
    return script


def _configure_setup(local: Path, tmp_path: Path, *files: str) -> Path:
    counter = tmp_path / "counter.txt"
    script = _setup_script(tmp_path).as_posix()
    args = " ".join([counter.as_posix(), *files])
    python = sys.executable.replace("\\", "/")
    commit(local, ".repo-kit.toml", f"[worktree]\nsetup = ['''{python} {script} {args}''']\n")
    git(local, "push", "-q", "origin", "HEAD:dev")
    return counter


def _lines(counter: Path) -> int:
    return len(counter.read_text().splitlines()) if counter.exists() else 0


def _git_dir(path: Path) -> Path:
    return Path(git(path, "rev-parse", "--absolute-git-dir"))


def test_reuse_returns_the_same_worktree(clone, make_ctx):
    local = clone("local")
    first = start_worktree(make_ctx(local), "feat/x", no_setup=True)
    branches = git(local, "branch", "--list")
    head = git(first.path, "rev-parse", "HEAD")

    ctx = make_ctx(local)
    again = start_worktree(ctx, "feat/x", no_setup=True, if_missing=True)

    assert again.existed and not first.existed
    assert again.path == first.path and again.base == "dev"
    assert again.setup == "skipped"
    assert ctx.changed == []
    assert git(local, "branch", "--list") == branches
    assert git(first.path, "rev-parse", "HEAD") == head


def test_no_worktree_yet_is_a_plain_start(clone, make_ctx):
    local = clone("local")
    result = start_worktree(make_ctx(local), "feat/x", no_setup=True, if_missing=True)
    assert not result.existed and result.path.is_dir()
    assert git(local, "config", "branch.feat/x.rkBase") == "dev"


def test_missing_base_is_repaired(clone, make_ctx):
    local = clone("local")
    start_worktree(make_ctx(local), "feat/x", no_setup=True)
    git(local, "config", "--unset", "branch.feat/x.rkBase")

    ctx = make_ctx(local)
    result = start_worktree(ctx, "feat/x", no_setup=True, if_missing=True)

    assert result.existed and result.base == "dev"
    assert git(local, "config", "branch.feat/x.rkBase") == "dev"
    assert ctx.changed == ["repaired branch.feat/x.rkBase = dev"]


def test_different_from_is_a_base_mismatch(clone, make_ctx):
    local = clone("local")
    start_worktree(make_ctx(local), "feat/x", no_setup=True)
    with pytest.raises(RkError) as caught:
        start_worktree(make_ctx(local), "feat/x", "main", no_setup=True, if_missing=True)
    assert caught.value.code == "base_mismatch"


def test_matching_from_is_accepted(clone, make_ctx):
    local = clone("local")
    start_worktree(make_ctx(local), "feat/x", "dev", no_setup=True)
    result = start_worktree(make_ctx(local), "feat/x", "dev", no_setup=True, if_missing=True)
    assert result.existed


def test_link_is_rewritten_on_reuse(clone, make_ctx):
    local = clone("local")
    start_worktree(make_ctx(local), "feat/y", no_setup=True)  # the linked worktree
    first = start_worktree(make_ctx(local), "feat/x", no_setup=True)
    ctx = make_ctx(local)
    start_worktree(ctx, "feat/x", links=["origin=feat/y"], no_setup=True, if_missing=True)
    assert "origin" in (first.path / ".repo-kit.local.toml").read_text()
    assert any("wrote .repo-kit.local.toml" in line for line in ctx.changed)


def test_branch_without_a_worktree_still_refuses(clone, make_ctx):
    local = clone("local")
    git(local, "branch", "feat/x", "origin/dev")
    with pytest.raises(RkError) as caught:
        start_worktree(make_ctx(local), "feat/x", no_setup=True, if_missing=True)
    assert caught.value.code == "branch_exists"


def test_worktree_elsewhere_still_refuses(clone, make_ctx, tmp_path):
    local = clone("local")
    git(local, "worktree", "add", "-b", "feat/x", str(tmp_path / "elsewhere"), "origin/dev")
    with pytest.raises(RkError) as caught:
        start_worktree(make_ctx(local), "feat/x", no_setup=True, if_missing=True)
    assert caught.value.code == "branch_exists"


def test_without_the_flag_an_existing_worktree_refuses(clone, make_ctx):
    local = clone("local")
    start_worktree(make_ctx(local), "feat/x", no_setup=True)
    with pytest.raises(RkError) as caught:
        start_worktree(make_ctx(local), "feat/x", no_setup=True)
    assert caught.value.code == "branch_exists"


def test_setup_marker_stops_a_second_run(clone, make_ctx, tmp_path):
    local = clone("local")
    counter = _configure_setup(local, tmp_path)
    first = start_worktree(make_ctx(local), "feat/x")
    assert first.setup == "ran" and _lines(counter) == 1
    # The marker is in the worktree's git dir, so the tree stays clean.
    assert (_git_dir(first.path) / "rk-setup-done").exists()
    assert git(first.path, "status", "--porcelain") == ""

    again = start_worktree(make_ctx(local), "feat/x", if_missing=True)
    assert again.existed and again.setup == "already_done"
    assert _lines(counter) == 1


def test_missing_marker_runs_setup_again(clone, make_ctx, tmp_path):
    local = clone("local")
    counter = _configure_setup(local, tmp_path)
    first = start_worktree(make_ctx(local), "feat/x")
    (_git_dir(first.path) / "rk-setup-done").unlink()

    again = start_worktree(make_ctx(local), "feat/x", if_missing=True)
    assert again.setup == "ran" and _lines(counter) == 2


def test_failed_setup_leaves_no_marker(clone, make_ctx):
    local = clone("local")
    python = sys.executable.replace("\\", "/")
    commit(
        local,
        ".repo-kit.toml",
        f"[worktree]\nsetup = ['''{python} -c \"import sys; sys.exit(3)\"''']\n",
    )
    git(local, "push", "-q", "origin", "HEAD:dev")
    ctx = make_ctx(local)
    with pytest.raises(RkError) as caught:
        start_worktree(ctx, "feat/x")
    assert caught.value.code == "setup_failed"
    assert not (_git_dir(ctx.path_for("feat/x")) / "rk-setup-done").exists()


def test_untracked_file_from_setup_is_reported(clone, make_ctx, tmp_path):
    local = clone("local")
    _configure_setup(local, tmp_path, "left-behind.lock")
    ctx = make_ctx(local)
    said: list[str] = []
    ctx.say = said.append
    result = start_worktree(ctx, "feat/x")
    assert result.setup_changed == ("?? left-behind.lock",)
    assert result.setup_ignored == ()
    assert any("left-behind.lock" in line for line in said)
    assert sum("Warning: setup left" in line for line in said) == 1


def test_ignored_file_outside_env_dirs_is_reported(clone, make_ctx, tmp_path):
    local = clone("local")
    commit(local, ".gitignore", "build-out/\n")
    git(local, "push", "-q", "origin", "HEAD:dev")
    _configure_setup(local, tmp_path, "build-out/a.bin")
    result = start_worktree(make_ctx(local), "feat/x")
    assert result.setup_changed == ()
    assert result.setup_ignored == ("build-out/",)


def test_clean_setup_reports_nothing(clone, make_ctx, tmp_path):
    local = clone("local")
    _configure_setup(local, tmp_path)
    result = start_worktree(make_ctx(local), "feat/x")
    assert result.setup_changed == () and result.setup_ignored == ()


# --- JSON ----------------------------------------------------------------------------------


@pytest.fixture
def cli_env(monkeypatch, wt_root, github):
    real = Context.load.__func__

    def load(cls, cwd, github=None, user_config=None):
        return real(
            cls,
            cwd,
            github=github or fake,
            user_config=user_config or UserConfig(worktree_root=wt_root),
        )

    fake = github
    monkeypatch.setattr(Context, "load", classmethod(load))


def _run(cwd, capfd, *argv):
    old = Path.cwd()
    os.chdir(cwd)
    try:
        code = main(list(argv))
    finally:
        os.chdir(old)
    captured = capfd.readouterr()
    return code, json.loads(captured.out)


def _validate(doc):
    schema = json.loads((SCHEMAS / "wt-start.json").read_text(encoding="utf-8"))
    Draft202012Validator(schema).validate(doc["result"])


def test_json_start_and_reuse(clone, cli_env, capfd, tmp_path):
    local = clone("local")
    _configure_setup(local, tmp_path, "left-behind.lock")
    code, doc = _run(local, capfd, "wt", "start", "feat/j", "--json")
    _validate(doc)
    assert code == 0 and doc["result"]["existed"] is False and doc["result"]["setup"] == "ran"
    assert doc["result"]["setup_left"] == {"changed": ["?? left-behind.lock"], "ignored": []}

    code, doc = _run(local, capfd, "wt", "start", "feat/j", "--if-missing", "--json")
    _validate(doc)
    assert code == 0 and doc["result"]["existed"] is True
    assert doc["result"]["setup"] == "already_done"
    assert doc["changed"] == []


def test_json_refusal_without_the_flag(clone, cli_env, capfd):
    local = clone("local")
    code, doc = _run(local, capfd, "wt", "start", "feat/j", "--no-setup", "--json")
    _validate(doc)
    assert doc["result"]["setup"] == "skipped"
    assert doc["result"]["setup_left"] == {"changed": [], "ignored": []}
    code, doc = _run(local, capfd, "wt", "start", "feat/j", "--no-setup", "--json")
    assert code == 1 and doc["errors"][0]["code"] == "branch_exists"


def test_json_base_mismatch(clone, cli_env, capfd):
    local = clone("local")
    _run(local, capfd, "wt", "start", "feat/j", "--no-setup", "--json")
    code, doc = _run(
        local, capfd, "wt", "start", "feat/j", "--from", "main", "--if-missing", "--json"
    )
    assert code == 1 and doc["errors"][0]["code"] == "base_mismatch"
