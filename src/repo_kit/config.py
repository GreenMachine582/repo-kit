"""`.repo-kit.toml` and the per-machine user config.

Parse with `tomllib`, reject unknown keys, apply defaults. See docs/configuration.md.

Each table is a frozen dataclass. One generic loader walks the parsed TOML against the dataclass
fields, so adding a key means adding a field: there is no second list of allowed keys to forget.
"""

from __future__ import annotations

import dataclasses
import os
import re
import tomllib
import typing
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any

from repo_kit.errors import RkError

REPO_CONFIG_NAME = ".repo-kit.toml"
USER_CONFIG_ENV = "REPO_KIT_CONFIG"

# The branch models rk builds (docs/configuration.md#profiles):
# - `dev-main` (the default): PRs into `dev`, releases on `main`, and a back-merge.
# - `main-only`: one trunk, `main`, which every PR targets; releases are cut on it.
# - `live`: one trunk, `main`, which is what runs: a merge goes live, and nothing is released.
PROFILES = ("dev-main", "main-only", "live")

# The branch `wt start` comes off when `--from` isn't given, per profile.
PROFILE_DEFAULT_BASE = {"dev-main": "dev", "main-only": "main", "live": "main"}

# The branch releases are cut from, per profile. In `dev-main` it only takes release PRs from the
# default base; in the trunk profiles it is the default base.
PROFILE_RELEASE_BRANCH = {"dev-main": "main", "main-only": "main", "live": "main"}

# Branches that only change through PRs, per profile: never a PR head that the bot updates.
PROFILE_LONG_LIVED = {"dev-main": ("dev", "main"), "main-only": ("main",), "live": ("main",)}

# Whether a profile cuts releases with release-please. The profile alone decides.
PROFILE_RELEASES = {"dev-main": True, "main-only": True, "live": False}

# Whether a PR must be up to date with its base before it merges (the ruleset's strict policy).
# `live` needs it: what merges goes live, so it must have been tested against what is live.
PROFILE_STRICT = {"dev-main": False, "main-only": False, "live": True}

# `[checks].pr_title`: whether a PR title must not, or must, be a conventional commit.
PR_TITLE_RULES = ("not-conventional", "conventional")

# `owner/name`, as GitHub spells them.
_SLUG = re.compile(r"^[A-Za-z0-9][A-Za-z0-9-]*/[A-Za-z0-9._-]+$")

# `[project].extra_files` types. Structured ones need a `jsonpath` to the version; `generic` reads
# `x-release-please-version` markers in the file instead.
EXTRA_FILE_TYPES = ("generic", "json", "toml", "yaml")

# `[project].release_type`: release-please's release types, the keys of `releasers` in its
# src/factory.ts. A typo here would only fail in the release workflow, after a merge.
RELEASE_TYPES = (
    "bazel", "dart", "dotnet-yoshi", "elixir", "expo", "go", "go-librarian", "go-yoshi", "helm",
    "java", "java-backport", "java-bom", "java-lts", "java-yoshi", "java-yoshi-mono-repo",
    "krm-blueprint", "maven", "node", "node-librarian", "ocaml", "php", "php-librarian",
    "php-yoshi", "python", "python-librarian", "r", "ruby", "ruby-librarian", "ruby-yoshi",
    "rust", "salesforce", "sfdx", "simple", "terraform-module",
)  # fmt: skip

# Folder names of sync clients that break venvs and Git internals.
_SYNCED_PREFIXES = ("onedrive", "dropbox", "icloud")


class ConfigError(RkError):
    """A config file that can't be read, or has unknown keys or wrong types."""


# Patched by tests: pure checks below take it as a parameter, so they run the same on any OS.
_IS_WINDOWS = os.name == "nt"

_WINDOWS_PATH = re.compile(r"^[A-Za-z]:[\\/]")
_HOST_MOUNT = re.compile(r"^(/mnt/[A-Za-z](/|$)|/run/desktop/mnt/host/)")


def _home_path(text: str) -> Path:
    """`Path(text).expanduser()`, but a missing home directory (a container user with no passwd
    entry) is a `ConfigError` that says what to set, not a `RuntimeError` traceback."""
    try:
        return Path(text).expanduser()
    except RuntimeError as exc:
        raise ConfigError(
            f"no home directory to expand `{text}`: set {USER_CONFIG_ENV} and `worktree_root` "
            "(such as /work/wt), and use absolute paths",
            code="no_home",
        ) from exc


def is_windows_path(text: str, windows: bool) -> bool:
    """True when `text` is a Windows path (a drive letter or a backslash) and this isn't Windows."""
    return not windows and (bool(_WINDOWS_PATH.match(text)) or "\\" in text)


def host_mount(text: str) -> str | None:
    """The Windows-host mount prefix `text` lies under (WSL's /mnt/c, Docker Desktop's
    /run/desktop/mnt/host), or None."""
    match = _HOST_MOUNT.match(text)
    return match.group(0).rstrip("/") if match else None


@dataclass(frozen=True)
class ExtraFile:
    """One file release-please bumps next to the release type's own: its `extra-files` entry."""

    path: str
    type: str = "generic"
    # Where the version is, for the structured types (json, toml, yaml); empty for generic.
    jsonpath: str = ""


@dataclass(frozen=True)
class ProjectConfig:
    name: str = ""
    release_type: str = "python"
    extra_files: tuple[ExtraFile, ...] = ()


@dataclass(frozen=True)
class ChecksConfig:
    required: tuple[str, ...] = ()
    pr_title: str = "not-conventional"
    commit_header_max: int = 100


@dataclass(frozen=True)
class ReleaseConfig:
    app: str = "gth-release-bot"
    # The App's numeric ID, for ruleset bypass lists: a private App can't be looked up by name.
    app_id: int = 5058502
    back_merge: bool = True


@dataclass(frozen=True)
class DeployConfig:
    """`live` only: the GitHub environment a deploy workflow runs in, which only `main` may use."""

    environment: str = ""
    # Secrets that belong in that environment, never at repo level, where any branch reads them.
    secrets: tuple[str, ...] = ()


@dataclass(frozen=True)
class RulesetsConfig:
    # Signed commits on every long-lived branch (dev and main, or main). Both in dev-main, not main
    # alone: a commit that reaches dev unsigned would block every later release PR, and rk never
    # rebases it away.
    require_signatures: bool = True


@dataclass(frozen=True)
class UpdatePrsConfig:
    enabled: bool = True
    skip_labels: tuple[str, ...] = ("no-auto-update", "wip")
    conflict_label: str = "needs-merge"


@dataclass(frozen=True)
class WorktreeConfig:
    setup: tuple[str, ...] = ()
    check: str = ""
    env_dirs: tuple[str, ...] = (".venv",)


@dataclass(frozen=True)
class ExtrasConfig:
    use_local_gth: bool = False
    gth_packages: tuple[str, ...] = ()


@dataclass(frozen=True)
class TasksConfig:
    # The task file (docs/tasks.md): a plain relative path from the repo root.
    file: str = "tasks.toml"
    # A Markdown file with a generated tasks block that `rk tasks render` keeps in sync ("" = none).
    render: str = ""
    # Warn about an open or blocked task not edited in the task file for this many days (0 = off).
    stale_days: int = 90
    # Warn about a task in progress whose branch has had no commit for this many days (0 = off).
    idle_claim_days: int = 14
    # Warn `release_due` once this many feat/fix commits have landed since the latest tag (0 = off).
    release_every: int = 5


# Who `next-task` may take work for (`rk tasks next --owner`).
PLUGIN_OWNERS = ("lead", "you", "any")


@dataclass(frozen=True)
class PluginConfig:
    # Files the plugin's `next-task` skill reads before it plans: plain relative paths.
    read: tuple[str, ...] = ("CLAUDE.md",)
    # Rules the `open-pr` skill audits the diff against, one sentence each ("" list = none).
    audit: tuple[str, ...] = ()
    # `rk tasks next --owner`: which owner's tasks `next-task` picks up.
    owner: str = "lead"


@dataclass(frozen=True)
class OverridesConfig:
    # Path -> ownership mode. "unmanaged" is the only mode an override can set.
    files: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class RepoConfig:
    version: str = ""
    profile: str = "dev-main"
    project: ProjectConfig = field(default_factory=ProjectConfig)
    checks: ChecksConfig = field(default_factory=ChecksConfig)
    release: ReleaseConfig = field(default_factory=ReleaseConfig)
    deploy: DeployConfig = field(default_factory=DeployConfig)
    rulesets: RulesetsConfig = field(default_factory=RulesetsConfig)
    update_prs: UpdatePrsConfig = field(default_factory=UpdatePrsConfig)
    worktree: WorktreeConfig = field(default_factory=WorktreeConfig)
    extras: ExtrasConfig = field(default_factory=ExtrasConfig)
    tasks: TasksConfig = field(default_factory=TasksConfig)
    plugin: PluginConfig = field(default_factory=PluginConfig)
    overrides: OverridesConfig = field(default_factory=OverridesConfig)
    # Whether `.repo-kit.toml` spells out a `[tasks]` table: set by the parser, never a config key.
    # The rulesets require `pr-checks / tasks` only for a repo that opted in.
    tasks_set: bool = field(default=False, init=False)

    @property
    def default_base(self) -> str:
        return PROFILE_DEFAULT_BASE[self.profile]

    @property
    def release_branch(self) -> str:
        return PROFILE_RELEASE_BRANCH[self.profile]

    @property
    def long_lived_branches(self) -> tuple[str, ...]:
        return PROFILE_LONG_LIVED[self.profile]

    @property
    def releases(self) -> bool:
        """Whether this repo cuts releases with release-please: the profile decides."""
        return PROFILE_RELEASES[self.profile]

    @property
    def strict_checks(self) -> bool:
        """Whether a PR must be up to date with its base before it merges."""
        return PROFILE_STRICT[self.profile]

    @property
    def back_merges(self) -> bool:
        """Whether a release is merged back into the default base: only with releases, a
        separate release branch (`dev-main`), and `[release].back_merge` on."""
        return (
            self.releases and self.default_base != self.release_branch and self.release.back_merge
        )


def with_version(config: RepoConfig, version: str) -> RepoConfig:
    """`config` with another pin. `dataclasses.replace` alone would reset `tasks_set`, which is
    set by the parser and not an init field, and so drop the `extras/tasks` layer."""
    moved = dataclasses.replace(config, version=version)
    object.__setattr__(moved, "tasks_set", config.tasks_set)
    return moved


@dataclass(frozen=True)
class FleetConfig:
    """The repos `rk fleet` works across: `owner/name` -> where this machine keeps its checkout."""

    repos: dict[str, Path] = field(default_factory=dict)


@dataclass(frozen=True)
class UserConfig:
    worktree_root: Path = field(default_factory=lambda: _home_path("~/dev/wt"))
    # The sops-encrypted credentials file (docs/github-app.md). Encrypted, so it may be synced.
    secrets_file: str = ""
    # `doctor` warns when an App key was stored longer ago than this (days).
    key_max_age_days: int = 365
    fleet: FleetConfig = field(default_factory=FleetConfig)

    @property
    def secrets_path(self) -> Path | None:
        return _home_path(self.secrets_file) if self.secrets_file else None


def _type_name(tp: Any) -> str:
    return getattr(tp, "__name__", str(tp))


def _convert(value: Any, tp: Any, key: str, source: Path) -> Any:
    """Check `value` against the annotation `tp` and convert lists to tuples."""
    origin = typing.get_origin(tp)
    if isinstance(tp, type) and dataclasses.is_dataclass(tp):
        if not isinstance(value, dict):
            raise ConfigError(f"{source}: `{key}` must be a table")
        return _build(tp, value, source, prefix=f"{key}.")
    if origin is tuple:
        (item_tp, _ellipsis) = typing.get_args(tp)
        if not isinstance(value, list):
            raise ConfigError(f"{source}: `{key}` must be a list of {_type_name(item_tp)}")
        return tuple(_convert(v, item_tp, f"{key}[{i}]", source) for i, v in enumerate(value))
    if origin is dict:
        key_tp, val_tp = typing.get_args(tp)
        if not isinstance(value, dict):
            raise ConfigError(f"{source}: `{key}` must be a table")
        return {k: _convert(v, val_tp, f'{key}."{k}"', source) for k, v in value.items()}
    if tp is Path:
        if not isinstance(value, str):
            raise ConfigError(f"{source}: `{key}` must be a path string")
        return _home_path(value)
    # bool is a subclass of int: don't let `true` through as an int, or 1 as a bool.
    if tp is int and isinstance(value, bool) or not isinstance(value, tp):
        raise ConfigError(f"{source}: `{key}` must be {_type_name(tp)}, got {value!r}")
    return value


def _build(cls: type, data: dict[str, Any], source: Path, prefix: str = "") -> Any:
    hints = typing.get_type_hints(cls)
    names = {f.name for f in dataclasses.fields(cls) if f.init}
    unknown = sorted(set(data) - names)
    if unknown:
        keys = ", ".join(f"`{prefix}{k}`" for k in unknown)
        raise ConfigError(f"{source}: unknown key {keys}")
    kwargs = {k: _convert(v, hints[k], f"{prefix}{k}", source) for k, v in data.items()}
    return cls(**kwargs)


def _read_toml(path: Path) -> dict[str, Any]:
    try:
        with path.open("rb") as f:
            return tomllib.load(f)
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"{path}: {exc}") from exc


def plain_relative_path(entry: str) -> bool:
    """True when `entry` names a path inside the repo, and nothing cleverer: no `.`, `..`, absolute
    path, pattern or magic character, and not `.git`. The one rule behind `[worktree].env_dirs`,
    `[tasks]` paths and a task's `paths`."""
    parts = entry.replace("\\", "/").split("/")
    return not (
        not entry.strip()
        or PureWindowsPath(entry).is_absolute()
        or PurePosixPath(entry).is_absolute()
        or entry.startswith(("/", "\\"))
        or any(c in entry for c in "*?[]:")
        or any(p in ("", ".", "..", ".git") or p != p.strip() for p in parts)
    )


def _check_env_dir(entry: str, source: Path) -> None:
    """`[worktree].env_dirs` entries are deleted by `wt done` and excluded from its dirty check, so
    each must name one folder inside the worktree: no `.`, `..`, absolute path, pattern or magic."""
    if not plain_relative_path(entry):
        raise ConfigError(
            f"{source}: `worktree.env_dirs` entry {entry!r} must be a plain relative folder name "
            "such as `.venv`: no `.` or `..`, no absolute path, no `*`/`?`/`[`/`:`, not `.git`"
        )


# Files rk or release-please own: `[tasks].render` may never name one of them.
_TASKS_RENDER_FORBIDDEN = ("changelog.md", REPO_CONFIG_NAME.lower())


def _check_tasks(tasks: TasksConfig, source: Path) -> None:
    """`[tasks].file` is read and `[tasks].render` is written (part 2), so both must be plain
    relative paths. `render` may not be the task file, `CHANGELOG.md` or `.repo-kit.toml`."""
    for key, value in (("file", tasks.file), ("render", tasks.render)):
        if key == "render" and not value:
            continue  # "" means don't render
        if not plain_relative_path(value):
            raise ConfigError(
                f"{source}: `tasks.{key}` {value!r} must be a plain relative file path: no "
                "absolute path, `.` or `..`, pattern or `:`, and not `.git`"
            )
    if not tasks.file.strip():
        raise ConfigError(f"{source}: `tasks.file` can't be empty")
    counts = (
        ("stale_days", tasks.stale_days),
        ("idle_claim_days", tasks.idle_claim_days),
        ("release_every", tasks.release_every),
    )
    for key, number in counts:
        if number < 0:
            raise ConfigError(f"{source}: `tasks.{key}` must be 0 (off) or more, got {number}")
    if tasks.render:
        norm = tasks.render.replace("\\", "/").lower()
        if norm == tasks.file.replace("\\", "/").lower():
            raise ConfigError(f"{source}: `tasks.render` can't be the task file itself")
        if norm in _TASKS_RENDER_FORBIDDEN:
            raise ConfigError(
                f"{source}: `tasks.render` can't be {tasks.render!r}: rk never writes that file"
            )


def _check_plugin(plugin: PluginConfig, source: Path) -> None:
    for entry in plugin.read:
        if not plain_relative_path(entry):
            raise ConfigError(
                f"{source}: `plugin.read` entry {entry!r} must be a plain relative file path: no "
                "absolute path, `.` or `..`, pattern or `:`, and not `.git`"
            )
    for rule in plugin.audit:
        if not rule.strip():
            raise ConfigError(f"{source}: `plugin.audit` entries can't be empty")
    if plugin.owner not in PLUGIN_OWNERS:
        known = ", ".join(f'"{o}"' for o in PLUGIN_OWNERS)
        raise ConfigError(f"{source}: `plugin.owner` must be one of {known}")


def _check_extra_file(entry: ExtraFile, source: Path) -> None:
    """`[project].extra_files` ends up in `release-please-config.json`, so each must be a plain
    relative path (release-please resolves it from the repo root) and a type it understands."""
    where = f"{source}: `project.extra_files` entry {entry.path!r}"
    path = entry.path.replace("\\", "/")
    parts = path.split("/")
    if (
        not entry.path.strip()
        or PureWindowsPath(entry.path).is_absolute()
        or path.startswith("/")
        or any(p in ("", ".", "..") for p in parts)
        or any(c in path for c in "*?[]")
    ):
        raise ConfigError(
            f"{where} must be a plain relative file path: no absolute path, `.` or `..`, or pattern"
        )
    if entry.type not in EXTRA_FILE_TYPES:
        known = ", ".join(f'"{t}"' for t in EXTRA_FILE_TYPES)
        raise ConfigError(f"{where} has type {entry.type!r}: it must be one of {known}")
    if entry.type == "generic" and entry.jsonpath:
        raise ConfigError(f"{where}: `jsonpath` only applies to json, toml and yaml files")
    if entry.type != "generic" and not entry.jsonpath.startswith("$"):
        raise ConfigError(f'{where} needs a `jsonpath` to the version, such as "$.version"')


def _check_profile_keys(config: RepoConfig, data: dict[str, Any], source: Path) -> None:
    """Keys that don't fit the profile: no setting may contradict what the profile decides."""
    release = data.get("release", {})
    tasks = data.get("tasks", {})
    if config.profile == "live":
        if release:
            raise ConfigError(
                f"{source}: `[release]` doesn't apply to the live profile, which cuts no releases: "
                "a merge to `main` is what goes live. Delete the table, or use "
                '`profile = "main-only"` to release from `main`'
            )
        if isinstance(tasks, dict) and "release_every" in tasks:
            raise ConfigError(
                f"{source}: `tasks.release_every` doesn't apply to the live profile, which cuts no "
                "releases: delete it"
            )
    elif config.profile == "main-only" and isinstance(release, dict) and release.get("back_merge"):
        raise ConfigError(
            f"{source}: `release.back_merge` doesn't apply to the main-only profile: releases are "
            "cut on `main`, the one branch, so there is nothing to merge them back into"
        )
    deploy = config.deploy
    if "deploy" in data and config.profile != "live":
        raise ConfigError(
            f"{source}: `[deploy]` only applies to the live profile, where a merge to `main` goes "
            "live"
        )
    if deploy.secrets and not deploy.environment.strip():
        raise ConfigError(f"{source}: `deploy.secrets` needs `deploy.environment` to keep them in")
    for name in deploy.secrets:
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name):
            raise ConfigError(f"{source}: `deploy.secrets` entry {name!r} isn't a secret name")


def parse_repo_config(data: dict[str, Any], source: Path) -> RepoConfig:
    config: RepoConfig = _build(RepoConfig, data, source)
    if config.profile not in PROFILES:
        known = ", ".join(PROFILES)
        raise ConfigError(f"{source}: unknown profile {config.profile!r} (known: {known})")
    _check_profile_keys(config, data, source)
    if config.checks.pr_title not in PR_TITLE_RULES:
        known = ", ".join(f'"{rule}"' for rule in PR_TITLE_RULES)
        raise ConfigError(f"{source}: `checks.pr_title` must be one of {known}")
    if config.project.release_type not in RELEASE_TYPES:
        raise ConfigError(
            f"{source}: `project.release_type` {config.project.release_type!r} isn't a "
            'release-please release type, such as "python", "node" or "simple"'
        )
    for extra in config.project.extra_files:
        _check_extra_file(extra, source)
    for entry in config.worktree.env_dirs:
        _check_env_dir(entry, source)
    _check_tasks(config.tasks, source)
    _check_plugin(config.plugin, source)
    object.__setattr__(config, "tasks_set", "tasks" in data)
    for path, mode in config.overrides.files.items():
        if mode != "unmanaged":
            raise ConfigError(f'{source}: `overrides.files."{path}"` must be "unmanaged"')
    return config


def parse_repo_config_text(text: str, source: Path) -> RepoConfig:
    """Parse `.repo-kit.toml` text that didn't come from a local file, such as from the API."""
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"{source}: {exc}") from exc
    return parse_repo_config(data, source)


def load_repo_config(repo_root: Path) -> RepoConfig:
    """Read `.repo-kit.toml` at `repo_root`; a missing file means every default."""
    path = repo_root / REPO_CONFIG_NAME
    if not path.is_file():
        return RepoConfig()
    return parse_repo_config(_read_toml(path), path)


def has_repo_config_table(repo_root: Path, name: str) -> bool:
    """Whether `.repo-kit.toml` at `repo_root` spells out the `[name]` table (defaults don't)."""
    path = repo_root / REPO_CONFIG_NAME
    return path.is_file() and name in _read_toml(path)


def user_config_path() -> Path:
    env = os.environ.get(USER_CONFIG_ENV)
    if env:
        return _home_path(env)
    return _home_path("~/.config/repo-kit/config.toml")


def synced_folder(path: Path) -> str | None:
    """Return the synced folder `path` lies in (OneDrive, Dropbox, iCloud), or None."""
    resolved = path.expanduser().resolve()
    for var in ("OneDrive", "OneDriveConsumer", "OneDriveCommercial"):
        root = os.environ.get(var)
        if root and resolved.is_relative_to(Path(root).resolve()):
            return root
    for part in resolved.parts:
        if part.lower().startswith(_SYNCED_PREFIXES):
            return part
    return None


def _pr_bot_value(table: object, key: str, placeholder: str) -> str:
    """One `[pr_bot]` value for the migration command, or a placeholder if it's unusable."""
    value = table.get(key) if isinstance(table, dict) else None
    if not isinstance(value, str) or not value.strip() or "BEGIN" in value:
        return placeholder  # never echo key material, only a path
    return f'"{value}"' if " " in value else value


def _pr_bot_migration(table: object, source: Path) -> str:
    client_id = _pr_bot_value(table, "client_id", "<client_id>")
    pem = _pr_bot_value(table, "private_key", "<path to gth-pr-bot .pem>")
    return (
        f"{source}: `[pr_bot]` is replaced by the encrypted credentials file. To move:\n"
        f"  1. Delete the `[pr_bot]` table from {source}.\n"
        "  2. rk secrets init\n"
        f"  3. rk secrets set-app pr-bot --client-id {client_id} --pem {pem}\n"
        "  4. rk secrets set-app release-bot --client-id <client_id> --pem <path to .pem>\n"
        "  5. rk secrets show, and once it lists both Apps, delete the .pem files.\n"
        "See docs/github-app.md#moving-from-pr_bot."
    )


def parse_user_config(data: dict[str, Any], source: Path) -> UserConfig:
    if "pr_bot" in data:
        raise ConfigError(_pr_bot_migration(data["pr_bot"], source))
    config: UserConfig = _build(UserConfig, data, source)
    if config.key_max_age_days < 1:
        raise ConfigError(f"{source}: `key_max_age_days` must be at least 1")
    for slug in config.fleet.repos:
        if not _SLUG.match(slug):
            raise ConfigError(
                f'{source}: `fleet.repos` key "{slug}" must be a GitHub slug, such as '
                f'"GreenMachine582/PyFinBot"'
            )
    if is_windows_path(str(config.worktree_root), _IS_WINDOWS):
        raise ConfigError(
            f"{source}: `worktree_root` ({config.worktree_root}) is a Windows path, and this "
            "isn't Windows. Use a path on this machine (in a container, such as /work/wt). "
            "See docs/containers.md.",
            code="foreign_path",
        )
    synced = synced_folder(config.worktree_root)
    if synced:
        raise ConfigError(
            f"{source}: `worktree_root` ({config.worktree_root}) is inside a synced folder "
            f"({synced}). Venvs and Git internals don't survive syncing: choose a local path."
        )
    return config


def load_user_config(path: Path | None = None) -> UserConfig:
    """Read the user config (`REPO_KIT_CONFIG`, else `~/.config/repo-kit/config.toml`)."""
    path = path or user_config_path()
    data = _read_toml(path) if path.is_file() else {}
    return parse_user_config(data, path)
