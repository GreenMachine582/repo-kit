import os
import re
import shutil
import subprocess

import pytest

from repo_kit.errors import RkError
from repo_kit.starters import kinds, render_starter

KINDS = ["python-lib", "python-service"]
# GitHub Actions `${{ ... }}` and `$PATH` are legitimate; `${lowercase}` is an unfilled placeholder.
LEFTOVER = re.compile(r"\$\{[a-z_]+\}")


def test_kinds():
    assert kinds() == KINDS


@pytest.mark.parametrize("kind", KINDS)
def test_render(kind, tmp_path):
    dest = tmp_path / "out"
    written = render_starter(kind, dest, name="my-tool")
    assert written
    assert all(p.is_file() and p.is_relative_to(dest) for p in written)
    assert (dest / "src" / "my_tool" / "__init__.py").is_file()
    assert (dest / "src" / "my_tool" / "py.typed").is_file()
    assert not (dest / "src" / "${package}").exists()
    assert 'name = "my-tool"' in (dest / "pyproject.toml").read_text(encoding="utf-8")
    for path in written:
        assert not LEFTOVER.search(path.relative_to(dest).as_posix()), path
        assert not LEFTOVER.search(path.read_text(encoding="utf-8")), path
    assert "${{ github.event_name" in (dest / ".github" / "workflows" / "ci.yml").read_text(
        encoding="utf-8"
    )
    assert not (dest / ".repo-kit.toml").exists()
    assert not (dest / "CONTRIBUTING.md").exists()


def test_service_files(tmp_path):
    render_starter("python-service", tmp_path / "svc", name="svc")
    dockerfile = (tmp_path / "svc" / "Dockerfile").read_text(encoding="utf-8")
    assert '"svc.app:app"' in dockerfile
    assert "$PATH" in dockerfile
    assert (tmp_path / "svc" / "src" / "svc" / "app.py").is_file()


@pytest.mark.parametrize("name", ["", "A", "my_tool", "-x", "x-", "1x", "a", "My-Tool", "a b"])
def test_bad_names(name, tmp_path):
    with pytest.raises(RkError, match="invalid name"):
        render_starter("python-lib", tmp_path / "out", name=name)


@pytest.mark.parametrize("kind", ["nope", "..", "python-lib/src", ""])
def test_unknown_kind(kind, tmp_path):
    with pytest.raises(RkError, match="unknown starter"):
        render_starter(kind, tmp_path / "out", name="ok")


def test_non_empty_dest(tmp_path):
    (tmp_path / "keep.txt").write_text("x", encoding="utf-8")
    with pytest.raises(RkError, match="not empty"):
        render_starter("python-lib", tmp_path, name="ok")
    assert [p.name for p in tmp_path.iterdir()] == ["keep.txt"]


def test_empty_existing_dest_ok(tmp_path):
    render_starter("python-lib", tmp_path, name="ok")
    assert (tmp_path / "pyproject.toml").is_file()


@pytest.mark.skipif(os.environ.get("RK_SLOW_TESTS") != "1", reason="set RK_SLOW_TESTS=1")
@pytest.mark.parametrize("kind", KINDS)
def test_starter_passes_its_own_checks(kind, tmp_path):
    dest = tmp_path / "proj"
    render_starter(kind, dest, name="demo-proj")
    outer = {"VIRTUAL_ENV", "UV_PROJECT_ENVIRONMENT"}  # this repo's venv, not the starter's
    env = {k: v for k, v in os.environ.items() if k not in outer}
    uv = shutil.which("uv")
    assert uv
    for cmd in (
        ["sync"],
        ["run", "ruff", "check", "."],
        ["run", "ruff", "format", "--check", "."],
        ["run", "mypy"],
        ["run", "pytest", "-q"],
    ):
        result = subprocess.run(
            [uv, *cmd], cwd=dest, env=env, capture_output=True, text=True, check=False
        )
        assert result.returncode == 0, f"uv {' '.join(cmd)}:\n{result.stdout}\n{result.stderr}"
