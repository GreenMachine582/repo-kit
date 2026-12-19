"""`rk install`, `rk configure`, `rk bootstrap` and `rk upgrade`.

`install` adopts a repo: it seeds `.repo-kit.toml`, syncs the shared files, adds the plugin
marketplace, and creates the profile's base branch when only the release branch exists.
`configure` enrols a repo for `gth-pr-bot` and `gth-release-bot`: the labels update-prs uses, and
each App's Client ID and private key, read from the encrypted credentials file, as an Actions
variable and secret. `bootstrap` runs both, then `doctor`. `upgrade`
moves the version pin to the running rk's release and re-renders; templates new in that release
are added. See docs/adoption.md.
"""

from __future__ import annotations

import json
import re
import shutil
import sys
import tomllib
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

import repo_kit
from repo_kit import engine, files, git, github, lock, tasks, unattended
from repo_kit.config import (
    REPO_CONFIG_NAME,
    ProjectConfig,
    RepoConfig,
    TasksConfig,
    UpdatePrsConfig,
    UserConfig,
    load_repo_config,
    load_user_config,
    user_config_path,
    with_version,
)
from repo_kit.credentials import (
    App,
    AppCredentials,
    Credentials,
    Sops,
    SopsCli,
    apps_for,
    deploy_secret_problems,
    environment_branch,
    key_fingerprint,
    load_credentials,
)
from repo_kit.errors import RkError
from repo_kit.github import GhCliGitHub, GitHub, NoGitHub, RepoSetup

SETTINGS_PATH = ".claude/settings.json"
SEED_RENDER = "TODO.md"  # `[tasks].render` in a freshly seeded `.repo-kit.toml`
MARKETPLACE = "repo-kit"
MARKETPLACE_SOURCE = {"source": "github", "repo": "GreenMachine582/repo-kit"}
PLUGIN = "repo-kit@repo-kit"  # <plugin>@<marketplace>

INSTALLATIONS_URL = "https://github.com/settings/installations"

# Colour and description for the labels rk knows; any other configured label gets the default.
_KNOWN_LABELS = {
    "needs-merge": ("d93f0b", "The base can't be merged in automatically: run rk wt sync"),
    "wip": ("fbca04", "A ready PR under rework: update-prs leaves it alone"),
    "no-auto-update": ("c5def5", "update-prs leaves this PR alone"),
}
_DEFAULT_LABEL = ("ededed", "Used by repo-kit's update-prs")


def label_specs(config: UpdatePrsConfig) -> list[tuple[str, str, str]]:
    """(name, colour, description) for each label update-prs uses, conflict label first."""
    names = dict.fromkeys([config.conflict_label, *config.skip_labels])
    return [(name, *_KNOWN_LABELS.get(name, _DEFAULT_LABEL)) for name in names]


def configure(
    setup: RepoSetup,
    repo_config: RepoConfig,
    credentials: Credentials,
    *,
    changed: list[str],
    dry_run: bool = False,
    replace_key: bool = False,
    say: Callable[[str], None] = print,
) -> None:
    """Enrol a repo for both Apps. Safe to re-run: only what's missing or different is written."""
    existing = set(setup.labels())
    for name, color, description in label_specs(repo_config.update_prs):
        if name in existing:
            continue
        if not dry_run:
            setup.create_label(name, color, description)
            changed.append(f"created label {name}")
        else:
            say(f"would create label {name}")

    apps = apps_for(repo_config)
    variables = setup.variables()
    repo_secrets = set(setup.secret_names())
    for app in apps:
        creds = credentials[app.key]
        if variables.get(app.client_id_variable) != creds.client_id:
            if not dry_run:
                setup.set_variable(app.client_id_variable, creds.client_id)
                changed.append(f"set variable {app.client_id_variable}")
            else:
                say(f"would set variable {app.client_id_variable}")
        _configure_key(
            setup,
            app,
            creds,
            environment_branch(app, repo_config),
            variables,
            repo_secrets,
            changed=changed,
            dry_run=dry_run,
            replace_key=replace_key,
            say=say,
        )

    _configure_deploy(setup, repo_config, repo_secrets, changed=changed, dry_run=dry_run, say=say)

    if apps:
        names = " and ".join(app.name for app in apps)
        say(
            f"rk can't check {names} are installed on this repo: confirm it at "
            f"{INSTALLATIONS_URL}, then run the update-prs caller with dry-run ticked to confirm "
            "the credentials work."
        )
    say("Rulesets and repo settings aren't part of configure: run `rk github apply` (needs admin).")


def _configure_key(
    setup: RepoSetup,
    app: App,
    creds: AppCredentials,
    branch: str,
    variables: dict[str, str],
    repo_secrets: set[str],
    *,
    changed: list[str],
    dry_run: bool,
    replace_key: bool,
    say: Callable[[str], None],
) -> None:
    """Keep the App's key in its environment, which only `branch` may use. A repo-level secret is
    readable by a workflow on any pushed branch, so an old one is deleted once the key has moved."""
    environment = app.environment
    allowed = setup.environment_branches(environment)
    if allowed != [branch]:
        verb, done = ("create", "created") if allowed is None else ("restrict", "restricted")
        if dry_run:
            say(f"would {verb} environment {environment}, usable only from branch {branch}")
        else:
            setup.ensure_environment(environment, branch)
            changed.append(f"{done} environment {environment}, usable only from branch {branch}")
    env_secrets = set(setup.environment_secret_names(environment)) if allowed is not None else set()

    # A secret can't be read back: it's only written when missing or when asked to replace it,
    # and always with its key's fingerprint, which tells later runs which key it holds.
    secret = app.private_key_secret
    where = f"secret {secret} in environment {environment}"
    fingerprint_variable = app.key_fingerprint_variable
    fingerprint = key_fingerprint(creds.private_key)
    stored = variables.get(fingerprint_variable)
    has_key = secret in env_secrets
    if has_key and not replace_key:
        if not stored:
            say(
                f"{where} is already set, but variable {fingerprint_variable} is missing, so rk "
                "can't tell which key it holds: `rk configure --replace-key` sets both"
            )
        elif stored != fingerprint:
            say(
                f"{where} holds a different key from your credentials file: "
                "`rk configure --replace-key` replaces it"
            )
        else:
            say(f"{where} is already set (--replace-key replaces it)")
    elif dry_run:
        say(f"would {'replace' if has_key else 'set'} {where}")
        if stored != fingerprint:
            say(f"would set variable {fingerprint_variable}")
    else:
        setup.set_environment_secret(environment, secret, creds.private_key)
        changed.append(f"{'replaced' if has_key else 'set'} {where}")
        if stored != fingerprint:
            setup.set_variable(fingerprint_variable, fingerprint)
            changed.append(f"set variable {fingerprint_variable}")

    if secret in repo_secrets:
        if dry_run:
            say(f"would delete repo-level secret {secret}, which any pushed branch can read")
        else:
            setup.delete_secret(secret)
            changed.append(
                f"deleted repo-level secret {secret}, which any pushed branch could read "
                f"(environment {environment} holds the key now)"
            )


def _configure_deploy(
    setup: RepoSetup,
    repo_config: RepoConfig,
    repo_secrets: set[str],
    *,
    changed: list[str],
    dry_run: bool,
    say: Callable[[str], None],
) -> None:
    """`[deploy].environment` (live): create it, or restrict it, so only the default branch may
    use it. Its secrets are the repo's own: rk names the ones to move and never writes a value."""
    environment = repo_config.deploy.environment
    if not environment:
        return
    branch = repo_config.default_base
    allowed = setup.environment_branches(environment)
    if allowed != [branch]:
        verb, done = ("create", "created") if allowed is None else ("restrict", "restricted")
        if dry_run:
            say(f"would {verb} environment {environment}, usable only from branch {branch}")
        else:
            setup.ensure_environment(environment, branch)
            changed.append(f"{done} environment {environment}, usable only from branch {branch}")
    env_secrets = set(setup.environment_secret_names(environment)) if allowed is not None else set()
    for problem in deploy_secret_problems(repo_config, env_secrets, repo_secrets):
        say(f"deploy: {problem}")


def run_configure(cwd: Path, *, changed: list[str], dry_run: bool, replace_key: bool) -> None:
    """The command: enrol the repo whose `origin` is in `cwd`."""
    git.require_version(cwd)
    main = git.main_checkout(cwd)
    url = git.remote_url(main)
    if not git.is_github_url(url):
        raise RkError(f"origin isn't on GitHub ({url}), so there's nothing to configure")
    owner, repo = git.parse_owner_repo(url)
    source = user_config_path()
    repo_config = load_repo_config(main)
    credentials = load_credentials(
        load_user_config(source), source, SopsCli(), apps_for(repo_config)
    )
    configure(
        GhCliGitHub(owner, repo),
        repo_config,
        credentials,
        changed=changed,
        dry_run=dry_run,
        replace_key=replace_key,
    )


ShaResolver = Callable[[str], str]  # release version -> the commit its tag points at


def resolve_ref(
    repo_root: Path, version: str, resolve_sha: ShaResolver | None, say: Callable[[str], None]
) -> str | files._Keep:
    """The commit to record for `version`: left alone without a resolver; "" (the callers pin the
    tag only) if the tag can't be resolved; refused if it moved since it was recorded."""
    if resolve_sha is None:
        return files.KEEP
    try:
        sha = resolve_sha(version)
    except RkError as exc:
        say(
            f"warning: couldn't find the commit of v{version}, so the callers pin the tag only "
            f"(re-run `rk upgrade` with network access to pin the commit too):\n{exc}"
        )
        return ""
    recorded = files.lock_ref_sha(files.read_lock(repo_root), version)
    if recorded and recorded != sha:
        raise RkError(
            f"tag v{version} now points at {sha}, but {files.LOCK_NAME} recorded {recorded}: "
            "a release tag must not move. Find out why before going on; if it was deliberate, "
            f"remove ref_sha and ref_sha_version from {files.LOCK_NAME} and re-run."
        )
    return sha


# --- install -------------------------------------------------------------------------------


def detect_release_type(repo_root: Path) -> str:
    """The release-please release type a fresh `.repo-kit.toml` starts with."""
    if (repo_root / "pyproject.toml").is_file():
        return "python"
    if (repo_root / "package.json").is_file():
        return "node"
    return "simple"


def seed_config(repo_root: Path, repo: str, profile: str) -> RepoConfig:
    """The config a repo without `.repo-kit.toml` starts with, pinned to the running rk."""
    engine = repo_kit.__version__
    if engine == files.UNRELEASED:
        raise RkError(
            f"this rk is an unreleased build, so there is no release to pin in {REPO_CONFIG_NAME}. "
            "Install a release (`uv tool install git+https://github.com/GreenMachine582/repo-kit"
            f'@vX.Y.Z`), or write {REPO_CONFIG_NAME} with `version = "X.Y.Z"` yourself first.'
        )
    project = ProjectConfig(name=repo, release_type=detect_release_type(repo_root))
    config = RepoConfig(
        version=engine, profile=profile, project=project, tasks=TasksConfig(render=SEED_RENDER)
    )
    # The seeded file spells out `[tasks]`, which is what adds the tasks layer to the sync.
    object.__setattr__(config, "tasks_set", True)
    return config


def plan_seeded_todo(
    repo_root: Path, config: RepoConfig, plan: files.SyncPlan, say: Callable[[str], None]
) -> tasks.RenderPlan | None:
    """The render of a task file this sync is creating, or None when it isn't (the repo already
    had one, or has no `[tasks].render`). A render file that can't take the block is left, with a
    note: the seeded task file is still valid, and `rk tasks render` says what to add."""
    seeded = next(
        (
            f.write
            for f in plan.files
            if f.path == config.tasks.file and f.action is files.Action.CREATE and f.write
        ),
        None,
    )
    if seeded is None or not config.tasks.render:
        return None
    parsed = tasks.parse_text(seeded, config.tasks.file)
    if parsed.errors or parsed.file is None:
        why = parsed.errors[0].message if parsed.errors else "no tasks"
        raise RkError(f"the seeded {config.tasks.file} is invalid: {why}")
    rel = config.tasks.render
    path = repo_root / rel
    raw = path.read_bytes().decode("utf-8") if path.is_file() else None
    try:
        return tasks.plan_render_text(parsed.file, rel, path, raw)
    except RkError as exc:
        say(f"Left {rel} as it is, and `rk tasks check` fails until it has the block. {exc}")
        return None


def write_seeded_todo(repo_root: Path, plan: tasks.RenderPlan, changed: list[str]) -> None:
    if plan.in_sync:
        return
    if plan.current is not None:
        backup = files.new_backup_root(repo_root) / plan.rel
        backup.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(plan.path, backup)
        changed.append(f"backed up {plan.rel} to {backup}")
    plan.path.parent.mkdir(parents=True, exist_ok=True)
    text = plan.wanted.replace("\n", "\r\n") if plan.crlf else plan.wanted
    plan.path.write_bytes(text.encode("utf-8"))
    changed.append(f"{'created' if plan.current is None else 'updated'} {plan.rel} (tasks block)")


def plan_plugin_settings(repo_root: Path) -> str | None:
    """The new text of `.claude/settings.json`, or None when nothing needs adding.

    Only the repo-kit marketplace and plugin are added, and only where missing: a source or an
    on/off choice the repo already made is kept, as is every other key and their order.
    """
    current, problem = files.read_target(repo_root, SETTINGS_PATH)
    if problem:
        raise RkError(f"{SETTINGS_PATH} {problem}, so the plugin marketplace can't be added")
    data: Any = {}
    if current is not None:
        try:
            data = json.loads(current)
        except json.JSONDecodeError as exc:
            raise RkError(f"{SETTINGS_PATH} isn't valid JSON ({exc}): fix it and re-run") from exc
    if not isinstance(data, dict):
        raise RkError(f"{SETTINGS_PATH} must hold a JSON object")
    before = json.dumps(data)
    for key, name, value in (
        ("extraKnownMarketplaces", MARKETPLACE, {"source": dict(MARKETPLACE_SOURCE)}),
        ("enabledPlugins", PLUGIN, True),
    ):
        table = data.setdefault(key, {})
        if not isinstance(table, dict):
            raise RkError(f"{SETTINGS_PATH}: `{key}` must be an object")
        table.setdefault(name, value)
    if json.dumps(data) == before:
        return None
    return json.dumps(data, indent=2, ensure_ascii=False) + "\n"


def write_plugin_settings(repo_root: Path, text: str, changed: list[str]) -> None:
    target = repo_root / SETTINGS_PATH
    if target.is_file():
        backup = files.new_backup_root(repo_root) / SETTINGS_PATH
        backup.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(target, backup)
        changed.append(f"backed up {SETTINGS_PATH} to {backup}")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8", newline="\n")
    changed.append(f"added the repo-kit plugin marketplace to {SETTINGS_PATH}")


HOOK_MARKER = "# Installed by `rk install --hooks`"


def _hook_text(name: str, purpose: str, command: str) -> str:
    return f"""#!/bin/sh
{HOOK_MARKER}: {purpose}.
if ! command -v rk >/dev/null 2>&1; then
  echo "rk isn't on PATH: {name} check skipped" >&2
  exit 0
fi
exec {command}
"""


# The hooks `rk install --hooks` writes, by name: the line each runs, which is also the line to add
# by hand to another tool's hook.
HOOK_COMMANDS = {
    "commit-msg": 'rk check commit-msg "$1"',
    "pre-commit": "rk check pre-commit",
}
_HOOK_PURPOSES = {
    "commit-msg": "repo-kit's commit rules (checks.py)",
    "pre-commit": "the task file and its render file go in together",
}
HOOKS = {
    name: _hook_text(name, _HOOK_PURPOSES[name], command) for name, command in HOOK_COMMANDS.items()
}


def plan_hooks(repo_root: Path) -> list[tuple[str, Path]]:
    """The hooks that must be written, and where: those already there and unchanged are left out.

    Refuses, before anything is written, when another tool's hook is in the way.
    """
    wanted = []
    for name, text in HOOKS.items():
        path = git.git_path(repo_root, f"hooks/{name}")
        if not path.is_file():
            wanted.append((name, path))
            continue
        current = files.lf(path.read_text(encoding="utf-8", errors="replace"))
        if current == text:
            continue
        if HOOK_MARKER not in current:
            raise RkError(
                f"{path} is another tool's {name} hook, so rk won't replace it. Add "
                f"`{HOOK_COMMANDS[name]}` to it by hand, or remove it and re-run "
                "`rk install --hooks`."
            )
        wanted.append((name, path))
    return wanted


def write_hook(repo_root: Path, name: str, path: Path, changed: list[str]) -> None:
    if path.is_file():
        backup = files.new_backup_root(repo_root) / "hooks" / path.name
        backup.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, backup)
        changed.append(f"backed up the old {name} hook to {backup}")
        verb = "updated"
    else:
        verb = "installed"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(HOOKS[name], encoding="utf-8", newline="\n")
    path.chmod(0o755)
    changed.append(f"{verb} the {name} hook at {path}")


def base_branch_missing(repo_root: Path, config: RepoConfig) -> bool:
    """Whether origin lacks the profile's base branch. Refuses if it can't be created either."""
    git.fetch(repo_root)
    base, release = config.default_base, config.release_branch
    if git.remote_branch_exists(repo_root, base):
        return False
    if base == release:  # main-only and live: the one branch can't be made from another
        raise RkError(
            f"origin has no `{base}`: the {config.profile} profile needs it, so push it first"
        )
    if not git.remote_branch_exists(repo_root, release):
        raise RkError(
            f"origin has neither `{base}` nor `{release}`: the {config.profile} profile creates "
            f"`{base}` from `{release}`, so push `{release}` first"
        )
    return True


def create_base_branch(
    repo_root: Path, config: RepoConfig, changed: list[str], say: Callable[[str], None]
) -> None:
    base, release = config.default_base, config.release_branch
    git.create_remote_branch(repo_root, base, f"refs/remotes/origin/{release}")
    changed.append(f"created `{base}` on origin from `{release}`")
    git.fetch(repo_root)
    say(
        f"`{base}` isn't the default branch yet: run `rk github apply` (needs admin rights) to "
        "set it, with the rulesets and the other repo settings."
    )


def retarget_prs(
    github: GitHub,
    config: RepoConfig,
    *,
    changed: list[str],
    confirm: Callable[[str], bool],
    say: Callable[[str], None],
) -> None:
    """Offer to move open PRs off the release branch, which only takes release PRs.

    It looks at the PRs as they are now, not at whether the base branch was just created, so a
    run that was declined or cut short can be finished by running install again.
    """
    base, release = config.default_base, config.release_branch
    if base == release:
        return  # main-only and live: every PR belongs on the one branch
    prs = [pr for pr in github.list_open_prs() if pr.base_ref == release and pr.head_ref != base]
    if not prs:
        return
    say(f"Open PRs that target `{release}`, which only takes release PRs from `{base}`:")
    for pr in prs:
        say(f"  #{pr.number}  {pr.head_ref}")
    if not confirm(f"Retarget these {len(prs)} to `{base}`?"):
        say("Left as they are. Run `rk install` again to retarget them.")
        return
    for pr in prs:
        github.retarget(pr.number, base)
        changed.append(f"retargeted #{pr.number} ({pr.head_ref}) to `{base}`")


def ask(question: str) -> bool:
    """Yes only when a person types it: with no terminal to ask on, the answer is no.

    Unattended, nobody can answer: refuse with `needs_person` instead of a silent no.
    """
    if unattended.enabled():
        raise RkError(f"{question} Needs a person to answer.", code="needs_person")
    if not sys.stdin.isatty():
        print(f"{question} Not asked: there is no terminal to answer on.")
        return False
    try:
        answer = input(f"{question} [y/N] ")
    except EOFError:
        # Windows reports the null device as a terminal, so isatty() alone doesn't catch it.
        print("\nNo answer: nothing to read the answer from.")
        return False
    return answer.strip().lower() in ("y", "yes")


def install(
    repo_root: Path,
    owner: str,
    repo: str,
    github: GitHub,
    *,
    profile: str,
    changed: list[str],
    hooks: bool = False,
    confirm: Callable[[str], bool] = ask,
    say: Callable[[str], None] = print,
    templates: Path | None = None,
    resolve_sha: ShaResolver | None = None,
) -> RepoConfig:
    """Adopt the repo at `repo_root`. Safe to re-run: only what's missing is written.

    Everything that can refuse is checked before the first write, and the working tree is
    written before anything on origin or GitHub changes.
    """
    if (repo_root / REPO_CONFIG_NAME).is_file():
        config = load_repo_config(repo_root)
    else:
        # `.repo-kit.toml` is itself a seeded template, so the sync below creates it.
        config = seed_config(repo_root, repo, profile)
    files.require_pin(config)
    ref_sha = resolve_ref(repo_root, config.version, resolve_sha, say)
    plan = files.plan_sync(repo_root, config, owner, repo, templates, ref_sha)
    say(files.summary(plan))
    files.raise_if_refused(plan)
    settings = plan_plugin_settings(repo_root)
    wanted_hooks = plan_hooks(repo_root) if hooks else []
    create_base = base_branch_missing(repo_root, config)

    todo = plan_seeded_todo(repo_root, config, plan, say)

    files.apply_plan(repo_root, plan, changed)
    if todo is not None:
        write_seeded_todo(repo_root, todo, changed)
    if settings is not None:
        write_plugin_settings(repo_root, settings, changed)
    for name, path in wanted_hooks:
        write_hook(repo_root, name, path, changed)
    if create_base:
        create_base_branch(repo_root, config, changed, say)
    retarget_prs(github, config, changed=changed, confirm=confirm, say=say)
    return config


def _origin(cwd: Path) -> tuple[Path, str, str, str]:
    """The checkout rk was run in, its origin URL, and the owner and repo that names."""
    git.require_version(cwd)
    repo_root = git.toplevel(cwd)
    url = git.remote_url(repo_root)
    owner, repo = git.parse_owner_repo(url)
    return repo_root, url, owner, repo


def run_install(cwd: Path, *, profile: str, changed: list[str], hooks: bool = False) -> None:
    """The command: adopt the checkout `cwd` is in."""
    repo_root, url, owner, repo = _origin(cwd)
    github: GitHub = GhCliGitHub(owner, repo) if git.is_github_url(url) else NoGitHub()
    install(
        repo_root, owner, repo, github, profile=profile, changed=changed, hooks=hooks,
        resolve_sha=git.resolve_release_sha,
    )  # fmt: skip


# --- upgrade -------------------------------------------------------------------------------

_VERSION_RE = re.compile(r"v?(\d+)\.(\d+)\.(\d+)")
_PIN_LINE = re.compile(r"^(\s*version\s*=\s*)([\"'])([^\"'\r\n]*)\2(.*)$", re.DOTALL)
_PIN_KEY = re.compile(r"^\s*version\s*=")


def parse_version(text: str) -> tuple[int, int, int]:
    """`X.Y.Z` or `vX.Y.Z` as numbers. Anything else is refused."""
    match = _VERSION_RE.fullmatch(text.strip())
    if not match:
        raise RkError(f"`{text}` isn't a release: expected vX.Y.Z or X.Y.Z, such as v1.2.3")
    major, minor, patch = match.groups()
    return int(major), int(minor), int(patch)


def set_pin_text(text: str, version: str) -> str:
    """`text` with its one top-level `version` line moved to `version`, all else kept."""
    lines = text.splitlines(keepends=True)
    found: list[int] = []
    for number, line in enumerate(lines):
        if line.lstrip().startswith("["):
            break  # the top-level keys end at the first table
        if _PIN_KEY.match(line):
            found.append(number)
    if len(found) != 1:
        raise RkError(
            f'{REPO_CONFIG_NAME} must have exactly one top-level `version = "X.Y.Z"` line '
            f"(found {len(found)}): fix it by hand, then re-run"
        )
    match = _PIN_LINE.match(lines[found[0]])
    if not match:
        raise RkError(
            f"the `version` line in {REPO_CONFIG_NAME} isn't a plain quoted string: "
            'write it as `version = "X.Y.Z"`, then re-run'
        )
    head, quote, _old, rest = match.groups()
    lines[found[0]] = f"{head}{quote}{version}{quote}{rest}"
    new_text = "".join(lines)
    # The line scan doesn't know TOML (a multi-line string can hold a `version = …` line), so
    # check the result parses to the new pin before anything is written.
    try:
        parsed = tomllib.loads(new_text)
    except tomllib.TOMLDecodeError as exc:
        raise RkError(
            f"moving the pin would leave {REPO_CONFIG_NAME} invalid ({exc}): "
            'write the pin as a plain top-level `version = "X.Y.Z"` line, then re-run'
        ) from None
    if parsed.get("version") != version:
        raise RkError(
            f"couldn't move the pin in {REPO_CONFIG_NAME} safely: the line rk found isn't its "
            'top-level `version` key. Write it as a plain `version = "X.Y.Z"` line, then re-run'
        )
    return new_text


@dataclass(frozen=True)
class UpgradeResult:
    """What an upgrade moved (or, with `dry_run`, would move)."""

    current: str  # the pin before
    target: str  # the pin after
    files: tuple[str, ...]  # the shared files it creates or updates


def _with_pin_row(plan: files.SyncPlan, version: str) -> files.SyncPlan:
    """A copy of `plan` for display, with `.repo-kit.toml` shown as updated: the sync never
    touches that seeded file, but the upgrade is about to move its pin line."""
    row = files.FilePlan(
        REPO_CONFIG_NAME, "seeded", files.Action.UPDATE, detail=f"version pin moves to {version}"
    )
    rows = [f for f in plan.files if f.path != REPO_CONFIG_NAME]
    rows.append(row)
    rows.sort(key=lambda f: f.path)
    return replace(plan, files=rows)


def upgrade(
    repo_root: Path,
    owner: str,
    repo: str,
    target: str | None,
    *,
    changed: list[str],
    say: Callable[[str], None] = print,
    templates: Path | None = None,
    dry_run: bool = False,
    resolve_sha: ShaResolver | None = None,
) -> UpgradeResult:
    """Move the pin to `target` (the running rk's release) and re-render the shared files.

    Everything that can refuse is checked, and the sync planned, before the first write. With
    `dry_run` it stops there: nothing is written, and a refusal still raises.
    """
    engine = repo_kit.__version__
    if target is None:
        if engine == files.UNRELEASED:
            raise RkError(
                "this rk is an unreleased build, so it has no release to upgrade to: "
                "give the version explicitly, such as `rk upgrade v1.2.3`"
            )
        target = engine
    wanted = parse_version(target)
    version = ".".join(str(n) for n in wanted)
    if engine == files.UNRELEASED:
        say(
            f"warning: this rk is an unreleased build, so the files rendered now are this build's "
            f"templates, which may differ from release {version}. CI's pinned engine may then "
            f"report drift: prefer installing rk {version} and upgrading with it."
        )
    elif version != engine:
        raise RkError(
            f"can't upgrade to {version}: this rk is {engine}, and the templates come with the "
            f"engine. Install rk {version} first, then run `rk upgrade`."
        )

    config = load_repo_config(repo_root)
    if not config.version:
        raise RkError(f"`version` is empty in {REPO_CONFIG_NAME}")
    try:
        current = parse_version(config.version)
    except RkError:
        raise RkError(
            f"the current pin in {REPO_CONFIG_NAME}, `{config.version}`, isn't a release: "
            'fix it by hand to `version = "X.Y.Z"`, then re-run'
        ) from None
    if wanted < current:
        raise RkError(
            f"can't downgrade from {config.version} to {version}: rk upgrade only moves forward"
        )
    if wanted == current:
        say(f"already at {version}")

    config_path = repo_root / REPO_CONFIG_NAME
    old_text = config_path.read_bytes().decode("utf-8")  # not read_text: keep CRLF as written
    new_text = set_pin_text(old_text, version)

    ref_sha = resolve_ref(repo_root, version, resolve_sha, say)
    plan = files.plan_sync(
        repo_root, with_version(config, version), owner, repo, templates, ref_sha
    )
    say(files.summary(_with_pin_row(plan, version) if new_text != old_text else plan))
    files.raise_if_refused(plan)
    result = UpgradeResult(
        config.version,
        version,
        tuple(f.path for f in plan.files if f.action in (files.Action.CREATE, files.Action.UPDATE)),
    )
    if dry_run:
        return result

    # The pin is written last: if applying the plan fails, the old pin stays and a re-run finishes.
    backup_root = files.new_backup_root(repo_root)
    files.apply_plan(repo_root, plan, changed, backup_root=backup_root)
    if new_text != old_text:
        backup = backup_root / REPO_CONFIG_NAME
        backup.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(config_path, backup)
        config_path.write_text(new_text, encoding="utf-8", newline="")
        changed.append(f"moved the version pin in {REPO_CONFIG_NAME} to {version}")
        changed.append(f"backed up the old {REPO_CONFIG_NAME} to {backup}")
    say(
        "Migration notes aren't built yet (Phase 1D): see the release notes at "
        "https://github.com/GreenMachine582/repo-kit/releases. Run `rk github diff` too: the "
        "release may change the rulesets or repo settings. Renamed or removed templates are left "
        "in place: move them by hand."
    )
    return result


def run_upgrade(
    cwd: Path,
    version: str | None,
    *,
    changed: list[str],
    say: Callable[[str], None] = print,
    latest: bool = False,
    uv: engine.Uv | None = None,
    latest_release: Callable[[], str] | None = None,
    source: Callable[[], str | None] | None = None,
) -> UpgradeResult | engine.Delegated:
    """The command: move the pin of the checkout `cwd` is in.

    When the release asked for (`version`, or the newest with `latest`) isn't the running rk's,
    install that rk with `uv tool install --force` and run `rk upgrade` with it by absolute path:
    the result is then a `Delegated` (its exit code and `--json` document). The repo lock is
    taken by the rk that does the upgrade, never held across the install. A uv given as `uv`
    also checks the rk on PATH is uv's, and says so if not.
    """
    repo_root, _url, owner, repo = _origin(cwd)
    release = latest_release or github.latest_release
    target = engine.target_version(version, latest, release)
    if uv is not None and (mismatch := engine.path_mismatch(uv)):
        say(f"warning: {engine.mismatch_text(*mismatch)}")
    running = repo_kit.__version__
    if target is not None and running not in (files.UNRELEASED, target):
        args = ["upgrade", target, "--json"]
        return engine.install_and_run(
            target, args, cwd=cwd, changed=changed, uv=uv or engine.UvCli(), capture=True,
            say=say, source=source or engine.source_install,
        )  # fmt: skip
    with lock.repo_lock(repo_root, command="upgrade"):
        return upgrade(
            repo_root, owner, repo, target, changed=changed, say=say,
            resolve_sha=git.resolve_release_sha,
        )  # fmt: skip


def bootstrap(
    repo_root: Path,
    owner: str,
    repo: str,
    github: GitHub,
    setup: RepoSetup,
    user_config: UserConfig,
    sops: Sops,
    *,
    source: Path,
    profile: str,
    changed: list[str],
    confirm: Callable[[str], bool] = ask,
    say: Callable[[str], None] = print,
    templates: Path | None = None,
    resolve_sha: ShaResolver | None = None,
) -> None:
    """`install`, then `configure`, then `doctor`. The Apps' credentials are decrypted first, so a
    machine that can't enrol the repo stops before anything is written."""
    from repo_kit import doctor  # here, not at the top: doctor imports this module

    # An existing .repo-kit.toml says which Apps the repo uses; without one, install seeds the
    # defaults, which use both.
    apps = apps_for(load_repo_config(repo_root))
    credentials = load_credentials(user_config, source, sops, apps)
    config = install(
        repo_root,
        owner,
        repo,
        github,
        profile=profile,
        changed=changed,
        confirm=confirm,
        say=say,
        templates=templates,
        resolve_sha=resolve_sha,
    )
    configure(setup, config, credentials, changed=changed, say=say)
    checks = doctor.doctor(
        repo_root,
        owner,
        repo,
        github,
        setup,
        user_source=source,
        user_config=user_config,
        sops=sops,
        templates=templates,
        release_sha=resolve_sha,
    )
    say(doctor.render(checks))
    if doctor.failed(checks):
        say("Fix the [FAIL] items above, then re-run `rk doctor`.")


def run_bootstrap(cwd: Path, *, profile: str, changed: list[str]) -> None:
    """The command: install, then enrol the repo for both Apps."""
    repo_root, url, owner, repo = _origin(cwd)
    if not git.is_github_url(url):
        raise RkError(
            f"origin isn't on GitHub ({url}), so there's nothing to configure: use `rk install`"
        )
    client = GhCliGitHub(owner, repo)
    bootstrap(
        repo_root,
        owner,
        repo,
        client,
        client,
        load_user_config(),
        SopsCli(),
        source=user_config_path(),
        profile=profile,
        changed=changed,
        resolve_sha=git.resolve_release_sha,
    )
