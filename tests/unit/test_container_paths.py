"""Container parity: no home, Windows paths on POSIX, host mounts and foreign worktrees."""

from __future__ import annotations

from pathlib import Path

import pytest

from repo_kit import config, doctor
from repo_kit.config import ConfigError, UserConfig, host_mount, is_windows_path, parse_user_config
from repo_kit.doctor import Status

SOURCE = Path("config.toml")


def _no_home(self):
    raise RuntimeError("Could not determine home directory.")


def test_no_home_directory_is_a_config_error(monkeypatch):
    monkeypatch.setattr(Path, "expanduser", _no_home)
    with pytest.raises(ConfigError) as exc:
        UserConfig()
    assert exc.value.code == "no_home"
    assert "REPO_KIT_CONFIG" in str(exc.value)
    assert "worktree_root" in str(exc.value)


def test_no_home_directory_in_the_config_path(monkeypatch):
    monkeypatch.delenv("REPO_KIT_CONFIG", raising=False)
    monkeypatch.setattr(Path, "expanduser", _no_home)
    with pytest.raises(ConfigError) as exc:
        config.user_config_path()
    assert exc.value.code == "no_home"


def test_an_absolute_worktree_root_needs_no_home(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "expanduser", lambda self: self)
    parsed = parse_user_config({"worktree_root": str(tmp_path / "wt")}, SOURCE)
    assert parsed.worktree_root == tmp_path / "wt"


@pytest.mark.parametrize("text", [r"C:\dev\wt", "c:/dev/wt", r"wt\sub", r"\\server\share"])
def test_windows_paths_are_foreign_on_posix(text):
    assert is_windows_path(text, windows=False)
    assert not is_windows_path(text, windows=True)


@pytest.mark.parametrize("text", ["/work/wt", "~/dev/wt", "relative/wt"])
def test_posix_paths_are_not_windows_paths(text):
    assert not is_windows_path(text, windows=False)


def test_a_windows_worktree_root_is_refused_on_posix(monkeypatch):
    monkeypatch.setattr(config, "_IS_WINDOWS", False)
    with pytest.raises(ConfigError) as exc:
        parse_user_config({"worktree_root": r"C:\dev\wt"}, SOURCE)
    assert exc.value.code == "foreign_path"
    assert "containers.md" in str(exc.value)


@pytest.mark.skipif(config.os.name != "nt", reason="a drive-letter path is only usable on Windows")
def test_a_windows_worktree_root_is_allowed_on_windows(monkeypatch):
    monkeypatch.setattr(config, "_IS_WINDOWS", True)
    parsed = parse_user_config({"worktree_root": r"C:\dev\wt"}, SOURCE)
    assert str(parsed.worktree_root).startswith("C:")


@pytest.mark.parametrize(
    ("text", "mount"),
    [
        ("/mnt/c/dev/wt", "/mnt/c"),
        ("/mnt/d", "/mnt/d"),
        ("/run/desktop/mnt/host/c/dev", "/run/desktop/mnt/host"),
        ("/work/wt", None),
        ("/mnt/data/wt", None),
        ("/home/me/wt", None),
    ],
)
def test_host_mount(text, mount):
    assert host_mount(text) == mount


@pytest.mark.parametrize("root", ["/mnt/c/dev/wt", "/run/desktop/mnt/host/c/wt"])
def test_worktree_root_on_a_host_mount_warns(root):
    check = doctor.check_worktree_root(root, windows=False)
    assert check is not None
    assert (check.id, check.status) == ("worktree-root-mount", Status.WARN)
    assert "containers.md" in check.detail


def test_a_plain_worktree_root_is_ok():
    check = doctor.check_worktree_root("/work/wt", windows=False)
    assert check is not None
    assert (check.id, check.status) == ("worktree-root-mount", Status.OK)


def test_the_mount_check_is_skipped_on_windows():
    assert doctor.check_worktree_root("/mnt/c/wt", windows=True) is None


@pytest.mark.parametrize(
    ("path", "windows", "foreign"),
    [
        ("C:/Users/me/wt/x", False, True),
        (r"c:\Users\me\wt\x", False, True),
        ("/work/wt/x", False, False),
        ("/work/wt/x", True, True),
        ("//server/share/x", True, False),
        ("C:/Users/me/wt/x", True, False),
    ],
)
def test_foreign_worktree(path, windows, foreign):
    assert doctor.foreign_worktree(path, windows) is foreign


def test_foreign_worktrees_warn_and_point_at_the_docs():
    check = doctor.check_foreign_worktrees(["/work/repo", "C:/dev/wt/x"], windows=False)
    assert check is not None
    assert (check.id, check.status) == ("worktree-foreign", Status.WARN)
    assert "C:/dev/wt/x" in check.detail
    assert "containers.md" in check.detail


def test_no_foreign_worktrees_gives_no_check():
    assert doctor.check_foreign_worktrees(["/work/repo", "/work/wt/x"], windows=False) is None
