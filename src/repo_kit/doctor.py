"""`rk doctor`: read-only health check.

Tools, both config files, the credentials file, the managed files, the plugin settings, the base
branch, both Apps' enrolment and stale worktrees. It writes nothing and doesn't fetch: remote
branches are read as of the last fetch. Repo settings and rulesets are compared with what the
config describes; the latest release comes later. See docs/adoption.md.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime
from enum import StrEnum
from pathlib import Path
from typing import Any

import repo_kit
from repo_kit import bootstrap, engine, files, git, github_config
from repo_kit.config import (
    REPO_CONFIG_NAME,
    RepoConfig,
    UserConfig,
    host_mount,
    load_repo_config,
    load_user_config,
    user_config_path,
)
from repo_kit.credentials import (
    APPS,
    MIN_SOPS,
    PR_BOT,
    App,
    Credentials,
    Sops,
    SopsCli,
    apps_for,
    conflict_copy_warning,
    deploy_secret_problems,
    environment_branch,
    key_fingerprint,
    load_credentials,
)
from repo_kit.errors import Problem, RkError
from repo_kit.github import GhCliGitHub, GitHub, NoGitHub, RepoSetup
from repo_kit.worktree import pr_state, prs_for, repo_dir, rk_worktrees

MIN_GH = (2, 40)
MIN_PYTHON = (3, 12)


class Status(StrEnum):
    OK = "OK"
    WARN = "WARN"
    FAIL = "FAIL"
    SKIP = "SKIP"


@dataclass(frozen=True)
class Check:
    status: Status
    label: str
    detail: str = ""
    id: str = ""  # a stable kebab-case slug for tools; the label is for people


def _ok(id: str, label: str, detail: str = "") -> Check:
    return Check(Status.OK, label, detail, id)


def _warn(id: str, label: str, detail: str = "") -> Check:
    return Check(Status.WARN, label, detail, id)


def _fail(id: str, label: str, detail: str = "") -> Check:
    return Check(Status.FAIL, label, detail, id)


def _skip(id: str, label: str, detail: str = "") -> Check:
    return Check(Status.SKIP, label, detail, id)


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def _dotted(version: tuple[int, ...]) -> str:
    return ".".join(map(str, version))


# --- tools ---------------------------------------------------------------------------------


def parse_gh_version(text: str) -> tuple[int, int]:
    """`gh version 2.63.0 (2024-11-27)` -> (2, 63)."""
    match = re.search(r"gh version (\d+)\.(\d+)", text)
    if not match:
        raise RkError(f"can't read the gh version from {text!r}")
    return int(match[1]), int(match[2])


def installed_gh_version() -> tuple[int, int] | None:
    """The `gh` on PATH, or None if there isn't one."""
    try:
        proc = subprocess.run(
            ["gh", "--version"], capture_output=True, text=True, encoding="utf-8", errors="replace"
        )
    except FileNotFoundError:
        return None
    return parse_gh_version(proc.stdout)


def check_tools(
    cwd: Path,
    gh_version: Callable[[], tuple[int, int] | None],
    sops_version: Callable[[], tuple[int, int] | None],
) -> Check:
    found: list[str] = []
    problems: list[str] = []
    failed = False
    try:
        have_git = git.version(cwd)
        found.append(f"git {_dotted(have_git)}")
        if have_git < git.MIN_GIT:
            problems.append(f"rk needs Git {_dotted(git.MIN_GIT)} or newer")
            failed = True
    except RkError as exc:
        found.append("git ?")
        problems.append(str(exc))
        failed = True
    try:
        have_gh = gh_version()
    except RkError as exc:
        have_gh = None
        problems.append(str(exc))
    if have_gh is None:
        found.append("gh missing")
        if not problems:
            problems.append(
                "install the GitHub CLI and `gh auth login`: `rk wt`, `configure` and "
                "`update-prs` need it"
            )
    else:
        found.append(f"gh {_dotted(have_gh)}")
        if have_gh < MIN_GH:
            problems.append(f"rk needs gh {_dotted(MIN_GH)} or newer")
            failed = True
    have_sops = sops_version()
    if have_sops is None:
        found.append("sops missing")
        problems.append("install sops and age: `rk configure` and `rk secrets` need them")
    else:
        found.append(f"sops {_dotted(have_sops)}")
        if have_sops < MIN_SOPS:
            problems.append(f"`rk configure` and `rk secrets` need sops {_dotted(MIN_SOPS)}+")
    py = sys.version_info[:2]
    found.append(f"Python {_dotted(py)}")
    if py < MIN_PYTHON:
        problems.append(f"rk needs Python {_dotted(MIN_PYTHON)} or newer")
        failed = True
    label = " / ".join(found)
    if failed:
        return _fail("tools", label, "\n".join(problems))
    return _warn("tools", label, "\n".join(problems)) if problems else _ok("tools", label)


# --- config --------------------------------------------------------------------------------


def check_repo_config(repo_root: Path) -> tuple[Check, RepoConfig | None, bool]:
    """The check, the config if it loaded, and whether its pin matches this rk's templates."""
    if not (repo_root / REPO_CONFIG_NAME).is_file():
        return _fail("repo-config", f"{REPO_CONFIG_NAME} missing", "run `rk install`"), None, False
    try:
        config = load_repo_config(repo_root)
    except RkError as exc:
        return _fail("repo-config", f"{REPO_CONFIG_NAME} invalid", str(exc)), None, False
    label = f"{REPO_CONFIG_NAME} valid (profile {config.profile}, version {config.version})"
    if not config.version:
        return _fail("repo-config", f"{REPO_CONFIG_NAME}: `version` is empty"), config, False
    try:
        bootstrap.parse_version(config.version)
    except RkError:
        detail = f'`{config.version}` isn\'t a release: fix it to `version = "X.Y.Z"`'
        return _fail("repo-config", f"{REPO_CONFIG_NAME}: bad version", detail), config, False
    engine = repo_kit.__version__
    if engine == files.UNRELEASED:
        detail = "this rk is an unreleased build: files are compared with its own templates"
        return _ok("repo-config", label, detail), config, True
    if files.engine_behind_pin(engine, config.version):
        detail = (
            f"this rk ({engine}) is older than the pin: it can't know what {config.version} "
            f"expects, so install rk {config.version} "
            f"({files.INSTALL_RK.format(version=config.version)}). The files can't be checked "
            f"until then."
        )
        return _warn("repo-config", label, detail), config, False
    if engine != config.version:
        detail = (
            f"this rk is {engine}: run `rk upgrade` to move the pin, or install rk "
            f"{config.version}. The files can't be checked until the two match."
        )
        return _warn("repo-config", label, detail), config, False
    # "latest X.Y.Z" needs a published release to compare against: Phase 1D.
    return _ok("repo-config", label), config, True


def check_user_config(source: Path) -> tuple[Check, UserConfig | None]:
    try:
        config = load_user_config(source)
    except RkError as exc:
        return _fail("user-config", "user config invalid", str(exc)), None
    where = str(source) if source.is_file() else f"{source} (not found, so the defaults)"
    return _ok("user-config", "user config valid", where), config


def check_credentials(
    user_config: UserConfig | None, source: Path, sops: Sops, config: RepoConfig | None = None
) -> tuple[Check, Credentials | None]:
    """The Apps this repo uses (every App without a valid repo config) must decrypt."""
    if user_config is None:
        return _skip("credentials", "credentials file", "need a valid user config"), None
    apps = apps_for(config) if config else APPS
    path = user_config.secrets_path
    conflict = conflict_copy_warning(path) if path else None
    try:
        credentials = load_credentials(user_config, source, sops, apps)
    except RkError as exc:
        detail = f"{exc}\n{conflict}" if conflict else str(exc)
        return _warn("credentials", "credentials file can't be read", detail), None
    names = ", ".join(app.name for app in apps)
    if conflict:
        return _warn(
            "credentials", f"credentials file: {names}, with a conflict copy", conflict
        ), credentials
    return _ok("credentials", f"credentials file: {names}", str(path)), credentials


def check_key_age(
    credentials: Credentials | None, apps: tuple[App, ...], max_days: int, today: date
) -> Check:
    """WARN for an App key stored more than `max_days` ago. A key with no recorded date (stored
    by an rk from before dates were kept) is SKIP, never FAIL: storing it again starts the clock."""
    label = "App key age"
    if credentials is None:
        return _skip("key-age", label, "need the credentials file")
    old: list[str] = []
    undated: list[str] = []
    ages: list[str] = []
    for app in apps:
        found = credentials.get(app.key)
        if found is None:
            continue
        try:
            stored = date.fromisoformat(found.stored_at)
        except ValueError:
            undated.append(app.name)
            continue
        days = (today - stored).days
        ages.append(f"{app.name}: {days} days")
        if days > max_days:
            old.append(f"{app.name}'s key was stored {days} days ago ({found.stored_at})")
    if old:
        fix = f"older than {max_days} days: rotate it (docs/github-app.md#rotating-a-key)"
        detail = "\n".join([*old, fix])
        return _warn("key-age", f"{label}: {len(old)} over {max_days} days", detail)
    if undated:
        names = ", ".join(undated)
        detail = f"no stored date for {names}: `rk secrets set-app` again records one"
        return _skip("key-age", f"{label}: unknown for {names}", detail)
    return _ok("key-age", f"{label}: {', '.join(ages)} (limit {max_days})")


# --- files ---------------------------------------------------------------------------------

_OUT_OF_SYNC = {
    files.Action.CREATE: "missing",
    files.Action.UPDATE: "differs from the render",
    files.Action.ADOPT: "matches but isn't in the lock",
    files.Action.REFUSE: "edited by hand",
}


def check_files(
    repo_root: Path, config: RepoConfig, owner: str, repo: str, templates: Path | None
) -> list[Check]:
    try:
        plan = files.plan_sync(repo_root, config, owner, repo, templates)
    except RkError as exc:
        return [_fail("files", "managed files can't be checked", str(exc))]
    drifted = [f for f in plan.files if f.action in _OUT_OF_SYNC]
    in_sync = [f for f in plan.files if f.action is files.Action.UNCHANGED]
    label = f"managed files: {len(in_sync)} in sync, {len(drifted)} drifted"
    checks: list[Check] = []
    if drifted:
        lines = [
            f"{f.path}: {f.detail if f.action is files.Action.REFUSE else _OUT_OF_SYNC[f.action]}"
            for f in drifted
        ]
        lines.append("`rk sync --check` shows the diffs; `rk sync` fixes all but hand edits")
        checks.append(_fail("files", label, "\n".join(lines)))
    elif plan.lock_changed:
        checks.append(_fail("files", label, f"{files.LOCK_NAME} is out of date: run `rk sync`"))
    else:
        checks.append(_ok("files", label))
    for f in plan.files:
        if f.action is files.Action.ORPHAN:
            checks.append(_warn(f"orphan-{_slug(f.path)}", f"not a template: {f.path}", f.detail))
    return checks


def check_ref_pin(
    repo_root: Path,
    config: RepoConfig,
    release_sha: Callable[[str], str] | None,
) -> Check | None:
    """The callers name repo-kit by commit: is it the commit the tag points at? The lock holds the
    commit (so `rk sync --check` already catches a caller edited away from it); only the remote
    can say whether the tag still points there, so that part needs `release_sha`, and is a warning
    when it can't be reached."""
    callers = [p for p in files.CALLERS if p not in config.overrides.files]
    if not callers:
        return None  # repo-kit itself: its callers are the workflows, run as `uses: ./`
    try:
        lock = files.read_lock(repo_root)
    except RkError as exc:
        return _fail("ref-pin", "repo-kit pin: lock unreadable", str(exc))
    sha = files.lock_ref_sha(lock, config.version)
    if not sha:
        return _warn(
            "ref-pin",
            f"repo-kit pin: tag v{config.version} only",
            f"the callers don't name a commit. `rk sync` records one and re-renders them "
            f"({files.LOCK_NAME} has none for {config.version})",
        )
    if release_sha is None:
        return _skip("ref-pin", f"repo-kit pin: commit {sha[:12]}", "not checked against the tag")
    try:
        actual = release_sha(config.version)
    except RkError as exc:
        return _warn(
            "ref-pin", f"repo-kit pin: commit {sha[:12]}", f"couldn't check the tag: {exc}"
        )
    if actual != sha:
        return _fail(
            "ref-pin",
            f"repo-kit pin: commit doesn't match v{config.version}",
            f"the callers pin {sha}, but tag v{config.version} points at {actual}. A release tag "
            "must not move: find out why before running `rk upgrade` or `rk sync`",
        )
    return _ok("ref-pin", f"repo-kit pin: v{config.version} is commit {sha[:12]}")


_WORKFLOW_CALL = re.compile(r"^\s+workflow_call:", re.MULTILINE)


def _is_reusable_workflow(path: Path) -> bool:
    """A `workflow_call:` trigger: the workflow itself, which a generated caller never is."""
    try:
        return bool(_WORKFLOW_CALL.search(path.read_text(encoding="utf-8")))
    except (OSError, UnicodeDecodeError):
        return False


def check_overrides(repo_root: Path, config: RepoConfig) -> list[Check]:
    """WARN for each override, except on a reusable workflow: in repo-kit the callers' paths are
    the workflows themselves, so those overrides are expected."""
    checks: list[Check] = []
    for path, mode in sorted(config.overrides.files.items()):
        if _is_reusable_workflow(repo_root / path):
            checks.append(
                _ok(
                    f"override-{_slug(path)}",
                    f"override: {path} is {mode}",
                    "a reusable workflow itself, not a caller",
                )
            )
        else:
            checks.append(_warn(f"override-{_slug(path)}", f"override in use: {path} is {mode}"))
    return checks


def check_plugin(repo_root: Path, home: Path | None = None) -> Check:
    try:
        missing = bootstrap.plan_plugin_settings(repo_root) is not None
    except RkError as exc:
        return _fail("plugin", f"plugin: {bootstrap.SETTINGS_PATH} can't be read", str(exc))
    if missing:
        return _warn(
            "plugin",
            f"plugin: {bootstrap.SETTINGS_PATH} lacks the repo-kit marketplace or plugin",
            "run `rk install`",
        )
    if _plugin_installed(home) is False:
        return _warn(
            "plugin",
            f"plugin: repo-kit is enabled in {bootstrap.SETTINGS_PATH} but not installed for you",
            f"it is skipped silently until you run `claude plugin install {bootstrap.PLUGIN}`",
        )
    return _ok("plugin", f"plugin: repo-kit is in {bootstrap.SETTINGS_PATH}")


def _plugin_installed(home: Path | None) -> bool | None:
    """Whether `~/.claude/plugins/installed_plugins.json` lists the plugin; None when it can't
    tell (no home, no file, unreadable). Only ever read."""
    try:
        path = (home or Path.home()) / ".claude" / "plugins" / "installed_plugins.json"
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, RuntimeError, ValueError):
        return None
    plugins = data.get("plugins", data) if isinstance(data, dict) else None
    return bootstrap.PLUGIN in plugins if isinstance(plugins, dict) else None


def check_rk_path(uv: engine.Uv, which: Callable[[str], str | None] = shutil.which) -> Check:
    """WARN when the rk first on PATH isn't the one uv installed (an activated venv, say), naming
    both: `rk upgrade` installs into uv's folder, so a shadowing rk runs the old release."""
    mismatch = engine.path_mismatch(uv, which)
    if mismatch is None:
        return _ok("rk-path", "rk on PATH is the one uv installed (or there is none to compare)")
    found, installed = mismatch
    return _warn(
        "rk-path",
        "the rk on PATH isn't the one uv installed",
        f"on PATH: {found}\nuv's:    {installed}\n{engine.mismatch_text(found, installed)}",
    )


def check_commit_signing(repo_root: Path, config: RepoConfig) -> Check:
    """With `[rulesets].require_signatures`, the long-lived branches refuse unsigned commits, so
    a PR made from this machine can't merge unless git signs what it commits here."""
    label = "commit signing"
    if not config.rulesets.require_signatures:
        return _skip("commit-signing", label, "`[rulesets].require_signatures` is off")
    if (git.config_get(repo_root, "commit.gpgsign") or "").lower() != "true":
        return _warn(
            "commit-signing",
            f"{label}: git doesn't sign commits here, and "
            f"{' and '.join(config.long_lived_branches)} require signed commits",
            "a PR with an unsigned commit can't merge: set up a signing key, then\n"
            "`git config --global commit.gpgsign true` (and `gpg.format ssh` for an SSH key)",
        )
    fmt = git.config_get(repo_root, "gpg.format") or "openpgp"
    key = git.config_get(repo_root, "user.signingkey")
    if fmt == "ssh" and key and not key.startswith(("key::", "ssh-")):
        path = (repo_root / Path(key).expanduser()).resolve()
        if not path.is_file():
            return _warn(
                "commit-signing",
                f"{label}: the SSH signing key file is missing, so commits here fail to sign",
                f"user.signingkey is {key}, which isn't a file on this machine. Fix the path, or\n"
                "drop a stale per-repo one with `git config --unset user.signingkey`",
            )
    return _ok("commit-signing", f"{label}: git signs commits here ({fmt})")


def check_base_branch(repo_root: Path, config: RepoConfig) -> Check:
    """FAIL when origin lacks the profile's base branch. Asks origin, not just the last fetch:
    GitHub deletes a merged PR's head branch, and the tracking ref of a `dev` it deleted stays
    until the next `git fetch --prune`."""
    base = config.default_base
    live = git.remote_has_branch(repo_root, base)
    if live is True or (live is None and git.remote_branch_exists(repo_root, base)):
        return _ok(
            "base-branch",
            f"base branch: origin/{base} exists"
            + (" (as of the last fetch)" if live is None else ""),
        )
    return _fail(
        "base-branch",
        f"base branch: origin/{base} missing" + (" (as of the last fetch)" if live is None else ""),
        f"GitHub deletes a merged PR's head branch, so merging `{base}` into "
        f"`{config.release_branch}` can take `{base}` with it. Recreate it from "
        f"`{config.release_branch}` with `rk install` "
        "(a plain push, never forced), then `git fetch --prune`; `rk github apply` restores it as "
        "the default branch if the repo's default moved",
    )


# --- GitHub --------------------------------------------------------------------------------


def check_enrolment(
    setup: RepoSetup, config: RepoConfig, credentials: Credentials | None
) -> list[Check]:
    """One check per App. Client IDs are compared only when the credentials file decrypted."""
    try:
        labels = set(setup.labels())
        variables = setup.variables()
        secrets = set(setup.secret_names())
        allowed = {app.environment: setup.environment_branches(app.environment) for app in APPS}
        env_secrets = {
            env: set(setup.environment_secret_names(env)) if branches is not None else set()
            for env, branches in allowed.items()
        }
    except RkError as exc:
        return [
            _warn(
                "app-enrolment",
                "Apps: can't read the repo's labels, variables, secrets and environments",
                str(exc),
            )
        ]
    checks: list[Check] = []
    for app in APPS:
        problems: list[str] = []
        if app is PR_BOT:
            if not config.update_prs.enabled:
                checks.append(
                    _skip(
                        f"app-{app.name}", f"{app.name}: update-prs is disabled in .repo-kit.toml"
                    )
                )
                continue
            problems += [
                f"label {name} is missing"
                for name, _color, _desc in bootstrap.label_specs(config.update_prs)
                if name not in labels
            ]
        elif not config.releases:
            checks.append(
                _skip(
                    f"app-{app.name}", f"{app.name}: the {config.profile} profile cuts no releases"
                )
            )
            continue
        client_id = variables.get(app.client_id_variable)
        found = credentials.get(app.key) if credentials else None
        wanted = found.client_id if found else ""
        if not client_id:
            problems.append(f"variable {app.client_id_variable} is missing")
        elif wanted and client_id != wanted:
            problems.append(
                f"variable {app.client_id_variable} isn't the Client ID in your credentials file"
            )
        # The key lives in an environment only one branch may use: as a repo-level secret, a
        # workflow on any pushed branch could read it.
        environment, branch = app.environment, environment_branch(app, config)
        branches = allowed[environment]
        if branches is None:
            problems.append(f"environment {environment} is missing")
        elif branches != [branch]:
            problems.append(
                f"environment {environment} allows {', '.join(branches)}, not only branch {branch}"
            )
        if app.private_key_secret in secrets:
            problems.append(
                f"secret {app.private_key_secret} is a repo-level secret, which a workflow on any "
                "pushed branch can read"
            )
        enrolled = not problems
        # A secret can't be read back: its fingerprint variable says which key it holds.
        secret, fingerprint_variable = app.private_key_secret, app.key_fingerprint_variable
        fingerprint = variables.get(fingerprint_variable)
        replace_key = False
        unknown_key = ""
        if secret not in env_secrets[environment]:
            problems.append(f"secret {secret} is missing from environment {environment}")
            enrolled = False
        elif not fingerprint:
            unknown_key = (
                f"variable {fingerprint_variable} is missing, so rk can't tell which key "
                f"secret {secret} holds"
            )
            replace_key = True
        elif found and fingerprint != key_fingerprint(found.private_key):
            if fingerprint == found.previous_fingerprint:
                problems.append(f"secret {secret} still holds the key `rk secrets rotate` replaced")
            else:
                problems.append(f"secret {secret} holds an older key than your credentials file")
            replace_key = True
        fix = "run `rk configure --replace-key`" if replace_key else "run `rk configure`"
        if problems:
            label = f"{app.name} not enrolled" if not enrolled else f"{app.name}: older key"
            lines = [*problems, unknown_key] if unknown_key else problems
            checks.append(_fail(f"app-{app.name}", label, "\n".join([*lines, fix])))
        elif unknown_key:
            checks.append(
                _warn(f"app-{app.name}", f"{app.name}: key unknown", f"{unknown_key}: {fix}")
            )
        else:
            what = "labels, " if app is PR_BOT else ""
            label = (
                f"{app.name}: {what}Client ID variable present, private key in environment "
                f"{environment} (branch {branch} only)"
            )
            if found:
                label += ", key fingerprint matches"
            checks.append(_ok(f"app-{app.name}", label))
    return checks


def check_deploy_environment(setup: RepoSetup, config: RepoConfig) -> Check | None:
    """`[deploy]` (live): the environment exists, only the default branch may use it, and its
    secrets are in it, not at repo level. None when the repo has no `[deploy]`."""
    environment = config.deploy.environment
    if not environment:
        return None
    branch = config.default_base
    try:
        branches = setup.environment_branches(environment)
        env_secrets = (
            set(setup.environment_secret_names(environment)) if branches is not None else set()
        )
        repo_secrets = set(setup.secret_names())
    except RkError as exc:
        return _warn(
            "deploy-environment", f"deploy: can't read environment {environment}", str(exc)
        )
    if branches is None:
        return _fail(
            "deploy-environment",
            f"deploy: environment {environment} is missing",
            "run `rk configure`",
        )
    if branches != [branch]:
        return _fail(
            "deploy-environment",
            f"deploy: environment {environment} allows {', '.join(branches) or 'every branch'}, "
            f"not only branch {branch}",
            "run `rk configure`",
        )
    problems = deploy_secret_problems(config, env_secrets, repo_secrets)
    if problems:
        return _warn(
            "deploy-environment",
            f"deploy: environment {environment} (branch {branch} only), secrets to move",
            "\n".join(problems),
        )
    held = f", holding {', '.join(config.deploy.secrets)}" if config.deploy.secrets else ""
    return _ok(
        "deploy-environment", f"deploy: environment {environment} (branch {branch} only){held}"
    )


def check_github(setup: RepoSetup, config: RepoConfig) -> Check:
    try:
        result = github_config.plan(config, setup)
    except RkError as exc:
        return _warn("github-config", "repo settings and rulesets: can't read them", str(exc))
    if result.drift:
        lines = [*github_config.render(result), "see `rk github diff`, then `rk github apply`"]
        return _warn(
            "github-config",
            "repo settings or rulesets differ from .repo-kit.toml",
            "\n".join(lines),
        )
    names = ", ".join(r.name for r in result.rulesets.rulesets)
    return _ok("github-config", f"repo settings and rulesets match: {names}")


def foreign_worktree(path: str, windows: bool) -> bool:
    """True when a worktree's recorded `path` is in the other OS's format: a drive letter on
    Linux, or a leading `/` (not a UNC `//`) on Windows. Pure, so it runs the same on any OS."""
    text = path.replace("\\", "/")
    if windows:
        return text.startswith("/") and not text.startswith("//")
    return bool(re.match(r"^[A-Za-z]:/", text))


def check_worktree_root(root: str, windows: bool) -> Check | None:
    """WARN when `worktree_root` is on a Windows drive mount (None on Windows)."""
    if windows:
        return None
    mount = host_mount(root)
    if mount is None:
        return _ok("worktree-root-mount", "worktree root is on this machine's own disk", root)
    return _warn(
        "worktree-root-mount",
        f"worktree root is on a Windows drive mount ({mount})",
        f"{root}: it is slow there, and the write lock isn't reliable across that boundary.\n"
        "keep it on a container volume: see docs/containers.md",
    )


def check_foreign_worktrees(paths: list[str], windows: bool) -> Check | None:
    """WARN when a worktree path is in the other OS's format: the repo is shared across a host
    and a container, and neither can follow the other's paths."""
    foreign = [p for p in paths if foreign_worktree(p, windows)]
    if not foreign:
        return None
    count = len(foreign)
    return _warn(
        "worktree-foreign",
        f"{count} worktree{'s' if count > 1 else ''} with the other OS's paths",
        "\n".join(
            [
                *foreign,
                "this repo is shared between a host and a container: give each its own clone, "
                "see docs/containers.md",
            ]
        ),
    )


def check_worktrees(
    repo_root: Path, owner: str, repo: str, github: GitHub, user_config: UserConfig
) -> list[Check]:
    windows = sys.platform == "win32"
    extra = [check_worktree_root(str(user_config.worktree_root), windows)]
    try:
        paths = [wt.path.as_posix() for wt in git.worktree_list(repo_root)]
        extra.append(check_foreign_worktrees(paths, windows))
    except RkError:
        pass  # the worktrees check below reports an unreadable list
    found = [c for c in extra if c]
    return [*found, *_check_stale(repo_root, owner, repo, github, user_config)]


def _check_stale(
    repo_root: Path, owner: str, repo: str, github: GitHub, user_config: UserConfig
) -> list[Check]:
    ours = rk_worktrees(repo_root, repo_dir(user_config.worktree_root, owner, repo))
    try:
        prs = prs_for([branch for _, branch in ours], github)
    except RkError as exc:
        return [_warn("worktrees", f"worktrees: {len(ours)}; can't look up their PRs", str(exc))]
    stale = [
        f"{path} ({branch}: PR #{pr.number} {pr_state(pr)})"
        for (path, branch), pr in zip(ours, prs, strict=True)
        if pr and pr.finished
    ]
    if not stale:
        return [_ok("worktrees", f"worktrees: {len(ours)}, none stale")]
    label = f"{len(stale)} stale worktree{'s' if len(stale) > 1 else ''}"
    detail = "\n".join([*stale, "remove each with `rk wt done <branch>`"])
    return [_warn("worktrees", label, detail)]


# --- the report ----------------------------------------------------------------------------


def doctor(
    repo_root: Path,
    owner: str,
    repo: str,
    github: GitHub,
    setup: RepoSetup | None,
    *,
    user_source: Path,
    user_config: UserConfig | None = None,
    templates: Path | None = None,
    gh_version: Callable[[], tuple[int, int] | None] | None = None,
    sops: Sops | None = None,
    today: date | None = None,
    release_sha: Callable[[str], str] | None = None,
    uv: engine.Uv | None = None,
) -> list[Check]:
    """Every check, in report order. Reads only: nothing is written, fetched or pushed. (With
    `release_sha`, one `git ls-remote` asks repo-kit's remote where the release tag points.)

    `user_config` is the one already loaded from `user_source`, when the caller has it.
    """
    sops = sops or SopsCli()
    checks = [check_tools(repo_root, gh_version or installed_gh_version, sops.version)]
    if uv is not None:
        checks.append(check_rk_path(uv))

    repo_check, config, pin_matches = check_repo_config(repo_root)
    if user_config is None:
        user_check, user_config = check_user_config(user_source)
    else:
        user_check = _ok("user-config", "user config valid", str(user_source))
    credentials_check, credentials = check_credentials(user_config, user_source, sops, config)
    max_age = (user_config or UserConfig()).key_max_age_days
    age_check = check_key_age(
        credentials,
        apps_for(config) if config else APPS,
        max_age,
        today or datetime.now(UTC).date(),
    )
    checks += [repo_check, user_check, credentials_check, age_check]

    if config is None:
        needs = "managed files, plugin, base branch, App enrolment"
        checks.append(_skip("config-dependent", needs, "need a valid config"))
    else:
        if pin_matches:
            checks += check_files(repo_root, config, owner, repo, templates)
        else:
            checks.append(_skip("files", "managed files", "need the pin to match this rk"))
        pin_check = check_ref_pin(repo_root, config, release_sha) if pin_matches else None
        if pin_check:
            checks.append(pin_check)
        checks += check_overrides(repo_root, config)
        checks.append(check_plugin(repo_root))
        checks.append(check_commit_signing(repo_root, config))
        checks.append(check_base_branch(repo_root, config))
        if setup is None:
            checks.append(_skip("app-enrolment", "App enrolment", "origin isn't on GitHub"))
        else:
            checks += check_enrolment(setup, config, credentials)
            deploy_check = check_deploy_environment(setup, config)
            if deploy_check:
                checks.append(deploy_check)

    if setup is not None:
        checks.append(
            _skip(
                "apps-installed",
                "Apps installed and token mint",
                f"can't be checked from here: confirm at {bootstrap.INSTALLATIONS_URL}, then "
                "run the update-prs caller with dry-run ticked",
            )
        )
    if config is None or setup is None:
        checks.append(
            _skip(
                "github-config",
                "repo settings and rulesets",
                "need a valid config and a GitHub origin",
            )
        )
    else:
        checks.append(check_github(setup, config))

    if user_config is None:
        checks.append(_skip("worktrees", "worktrees", "need a valid user config"))
    else:
        checks += check_worktrees(repo_root, owner, repo, github, user_config)
    return checks


def failed(checks: list[Check]) -> bool:
    return any(c.status is Status.FAIL for c in checks)


def render(checks: list[Check]) -> str:
    lines = []
    for c in checks:
        lines.append(f"{'[' + c.status + ']':<7}{c.label}")
        lines += [f"{'':7}{line}" for line in c.detail.splitlines()]
    return "\n".join(lines)


def check_dict(check: Check) -> dict[str, str]:
    """A check as the JSON documents of `doctor --json` and `status --json` show it."""
    return {
        "id": check.id,
        "name": check.label,
        "status": str(check.status),
        "detail": check.detail,
    }


def result(checks: list[Check]) -> dict[str, Any]:
    """The `result` of `rk doctor --json`: `status` is OK, WARN, FAIL or SKIP; `name` is the
    report label and `detail` its text underneath, or "" if none."""
    return {"checks": [check_dict(c) for c in checks]}


def failures(checks: list[Check]) -> list[Problem]:
    """One error per FAILed check, so `ok` is false exactly when the exit code is 1."""
    return [
        Problem("doctor_failed", f"{c.label} ({c.id})" + (f": {c.detail}" if c.detail else ""))
        for c in checks
        if c.status is Status.FAIL
    ]


def run_checks(cwd: Path) -> list[Check]:
    """Every check for the repo at `cwd`, against the real GitHub client. Raises `RkError` if
    there's no repo or origin to check."""
    repo_root = git.toplevel(cwd)
    url = git.remote_url(repo_root)
    owner, repo = git.parse_owner_repo(url)
    if git.is_github_url(url):
        client = GhCliGitHub(owner, repo)
        github: GitHub = client
        setup: RepoSetup | None = client
    else:
        github, setup = NoGitHub(), None
    return doctor(
        repo_root, owner, repo, github, setup, user_source=user_config_path(),
        release_sha=git.resolve_release_sha, uv=engine.UvCli(),
    )  # fmt: skip


def run_doctor(cwd: Path, *, say: Callable[[str], None] = print) -> int:
    """The command. Returns 1 if any check failed, else 0."""
    checks = run_checks(cwd)
    say(render(checks))
    return 1 if failed(checks) else 0
