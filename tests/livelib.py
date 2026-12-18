"""Helpers for tests/live, the owner-run suite against real GitHub (docs/testing.md#live-suite).

Nothing here talks to GitHub unless a live test calls it, so the unit tests can import the pure
parts. Secrets stay inside `Secret` (its repr and str say nothing), reach `rk` and `gh` only through
the environment of one subprocess, and never appear in argv or in an error message. Every secret
value is also kept in a registry, so conftest can scrub any failure report that still holds one.
"""

from __future__ import annotations

import base64
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from repo_kit import credentials
from repo_kit.config import UserConfig, load_user_config, user_config_path
from repo_kit.errors import RkError

API = "https://api.github.com"
RULESET_NAME = "rk-live-signed"
DEFAULT_REPO = "GreenMachine582/rk-scratch"
TOKEN_VARS = ("GH_TOKEN", "GITHUB_TOKEN")
GIT_ENV = {"GIT_TERMINAL_PROMPT": "0"}


class LiveError(AssertionError):
    """A live setup or API step failed. The message never holds a secret."""


# Every secret value this process has held: a failure report is scrubbed of each (see conftest).
_KNOWN: set[str] = set()
# A PEM is also registered line by line, so a cut-off repr of it still has nothing to show. Real
# tokens and keys are longer than this; a shorter value would scrub ordinary words.
_MIN_PART = 16


def register_secret(value: str) -> None:
    if len(value) < _MIN_PART:
        return
    _KNOWN.add(value)
    for line in value.splitlines():
        if len(line.strip()) >= _MIN_PART and not line.startswith("-----"):
            _KNOWN.add(line.strip())


def known_secrets() -> list[str]:
    """The registered values, longest first, so a whole key goes before one of its lines."""
    return sorted(_KNOWN, key=len, reverse=True)


class Secret:
    """A token or key that prints as nothing, so a failure's output can't show it."""

    __slots__ = ("_value",)

    def __init__(self, value: str) -> None:
        self._value = value
        register_secret(value)

    def reveal(self) -> str:
        return self._value

    def __repr__(self) -> str:
        return "Secret(<redacted>)"

    __str__ = __repr__

    def __bool__(self) -> bool:
        return bool(self._value)


def redact(text: str, secrets: Iterable[Secret | str]) -> str:
    for secret in secrets:
        value = secret.reveal() if isinstance(secret, Secret) else secret
        if value:
            text = text.replace(value, "<redacted>")
    return text


def redact_report(report: Any, secrets: Iterable[str]) -> None:
    """Scrub a pytest report in place: its failure text and its captured output."""
    secrets = list(secrets)
    longrepr = report.longrepr
    if isinstance(longrepr, tuple):  # a skip: (path, line, reason)
        report.longrepr = (*longrepr[:2], redact(str(longrepr[2]), secrets))
    elif longrepr is not None:
        text = str(longrepr)
        if redact(text, secrets) != text:
            report.longrepr = redact(text, secrets)
    report.sections = [(title, redact(body, secrets)) for title, body in report.sections]


# --- the App's identity -------------------------------------------------------------------------


def app_jwt_claims(client_id: str, now: int | None = None) -> dict[str, Any]:
    """The claims of an App JWT: issued 60 s ago (clock drift), valid 9 minutes (the cap is 10)."""
    issued = int(time.time() if now is None else now)
    return {"iat": issued - 60, "exp": issued + 9 * 60, "iss": client_id}


def make_app_jwt(client_id: str, key_pem: str, now: int | None = None) -> Secret:
    import jwt  # the `live` extra: pyjwt[crypto]

    register_secret(key_pem)
    try:
        encoded = jwt.encode(app_jwt_claims(client_id, now), key_pem, algorithm="RS256")
    except Exception:  # its traceback would hold the key, so it goes no further
        raise LiveError(
            f"the App key for {client_id} could not sign a JWT: check it with `rk secrets show`"
        ) from None
    return Secret(encoded)


# --- the opt-in, and the App from the rk secrets store -----------------------------------------

OPT_IN = "RK_LIVE"
APP_VAR = "RK_LIVE_APP"
REPO_VAR = "RK_LIVE_REPO"
SKIP_REASON = f"live suite: set {OPT_IN}=1"
# Set by Claude Code in its shells, and by rk's unattended mode: then the suite stays shut.
AGENT_VARS = ("CLAUDECODE", "RK_UNATTENDED")
SCRATCH_SUFFIX = "-scratch"


def live_enabled(env: Mapping[str, str]) -> bool:
    """The suite runs only with RK_LIVE=1: a bare `pytest tests/live` decrypts nothing."""
    return env.get(OPT_IN) == "1"


def agent_refusal(env: Mapping[str, str]) -> str | None:
    """Why this looks like an agent or unattended run, or None. A guard rail, not a lock: the
    real boundary is that only this machine's owner holds the age key."""
    found = [name for name in AGENT_VARS if env.get(name)]
    if not found:
        return None
    return (
        f"live suite: {' and '.join(found)} {'is' if len(found) == 1 else 'are'} set, and the "
        "suite is owner-run: "
        "run it in your own terminal"
    )


def live_on(env: Mapping[str, str]) -> bool:
    return live_enabled(env) and agent_refusal(env) is None


def live_repo(env: Mapping[str, str]) -> str:
    """RK_LIVE_REPO, or rk-scratch. Only a `*-scratch` repo: the suite adds a ruleset that requires
    signatures on every branch, and deletes branches."""
    repo = env.get(REPO_VAR) or DEFAULT_REPO
    owner, _, name = repo.partition("/")
    if not owner or not name or "/" in name or not name.endswith(SCRATCH_SUFFIX):
        raise LiveError(
            f"{REPO_VAR}={repo!r}: the live suite runs only on an owner/<name>{SCRATCH_SUFFIX} repo"
        )
    return repo


def live_app(env: Mapping[str, str]) -> credentials.App:
    """gth-release-bot, or the App named by RK_LIVE_APP (`pr-bot` or `release-bot`)."""
    try:
        return credentials.app_by_arg(env.get(APP_VAR) or credentials.RELEASE_BOT.arg)
    except RkError as exc:
        raise LiveError(str(exc)) from None


@dataclass
class AppKey:
    """An App's client id and private key. The key prints as nothing."""

    client_id: str
    key: Secret

    def __repr__(self) -> str:
        return f"AppKey(client_id={self.client_id!r}, key={self.key!r})"


def load_app_key(
    app: credentials.App,
    sops: credentials.Sops | None = None,
    source: Path | None = None,
    user_config: UserConfig | None = None,
) -> AppKey:
    """The App from the rk secrets store, decrypted in memory by sops with this machine's age key
    (rk's own loader, nothing written). A failure carries rk's message, which names the fix."""
    source = source or user_config_path()
    try:
        config = user_config if user_config is not None else load_user_config(source)
        found = credentials.load_credentials(
            config, source, sops or credentials.SopsCli(), apps=(app,)
        )
    except RkError as exc:
        raise LiveError(str(exc)) from None
    entry = found[app.key]
    return AppKey(entry.client_id, Secret(entry.private_key))  # Secret registers the key


def find_rk() -> str | None:
    """The `rk` next to the running Python (the venv's own), else the first on PATH."""
    name = "rk.exe" if sys.platform == "win32" else "rk"
    beside = Path(sys.executable).parent / name
    if beside.is_file():
        return str(beside)
    return shutil.which("rk")


def rk_description(rk: str | None) -> str:
    """`rk <version> (<path>)`, for the results file."""
    if not rk:
        return "rk not found"
    proc = subprocess.run([rk, "--version"], capture_output=True, text=True)
    return f"{proc.stdout.strip() or 'unknown'} ({rk})"


# --- GitHub's REST API --------------------------------------------------------------------------


def api(
    method: str,
    path: str,
    token: Secret,
    body: Mapping[str, Any] | None = None,
    *,
    scheme: str = "Bearer",
    ok_status: tuple[int, ...] = (),
) -> tuple[int, Any]:
    """One REST call, in-process: the token is only in the Authorization header. Returns
    `(status, json)`; a status outside 2xx and `ok_status` raises with a redacted message."""
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(  # noqa: S310  (a fixed https base)
        f"{API}{path}",
        data=data,
        method=method,
        headers={
            "Authorization": f"{scheme} {token.reveal()}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "repo-kit-live-suite",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:  # noqa: S310
            raw = resp.read()
            status = resp.status
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        status = exc.code
    except OSError as exc:  # URLError, a reset, a timeout: http.client's frames hold the header
        reason = getattr(exc, "reason", None) or exc
        raise LiveError(
            redact(f"{method} {path} failed: {type(exc).__name__}: {reason}", [token])
        ) from None
    payload = json.loads(raw) if raw else None
    if not 200 <= status < 300 and status not in ok_status:
        message = payload.get("message", "") if isinstance(payload, dict) else ""
        raise LiveError(redact(f"{method} {path} -> {status}: {message}", [token]))
    return status, payload


def gh_user(
    args: list[str], body: Mapping[str, Any] | None = None
) -> subprocess.CompletedProcess[str]:
    """`gh <args>` with the user's own gh login. A body goes in on stdin, never in argv."""
    return subprocess.run(
        ["gh", *args],
        input=json.dumps(body) if body is not None else None,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )


def gh_user_api(
    method: str, path: str, body: Mapping[str, Any] | None = None, *, missing_ok: bool = False
) -> Any:
    args = ["api", "-X", method, path]
    if body is not None:
        args += ["--input", "-"]
    proc = gh_user(args, body)
    if proc.returncode != 0:
        if missing_ok and "404" in proc.stderr + proc.stdout:
            return None
        raise LiveError(f"gh api {method} {path} failed: {proc.stderr.strip()[:300]}")
    return json.loads(proc.stdout) if proc.stdout.strip() else None


def user_token() -> Secret:
    """The user's own gh token, for the 'a plain user token' case. Captured, never echoed."""
    proc = gh_user(["auth", "token"])
    if proc.returncode != 0 or not proc.stdout.strip():
        raise LiveError("gh has no login: run `gh auth login`")
    return Secret(proc.stdout.strip())


# What the suite and `rk wt publish` need: the Git Data and Contents APIs, and the PR lookup.
# Metadata read comes with every token.
TOKEN_PERMISSIONS = {"contents": "write", "pull_requests": "read"}


def token_request(repo: str) -> dict[str, Any]:
    """An installation token for the scratch repo alone, not every repo the App is on."""
    return {"repositories": [repo.split("/", 1)[1]], "permissions": dict(TOKEN_PERMISSIONS)}


def installation_token(client_id: str, key: Secret, repo: str) -> Secret:
    app = make_app_jwt(client_id, key.reveal())
    status, found = api("GET", f"/repos/{repo}/installation", app, ok_status=(404,))
    if status == 404:
        raise LiveError(f"install gth-release-bot on {repo}")
    path = f"/app/installations/{found['id']}/access_tokens"
    _, made = api("POST", path, app, token_request(repo))
    return Secret(made["token"])


# --- the scratch repo ---------------------------------------------------------------------------


SEED_README = b"# rk-scratch\n\nScratch repo for repo-kit's live suite.\n"


def repo_is_empty(repo: str) -> bool:
    """Whether `repo` has no commits: GitHub answers 409 "Git Repository is empty"."""
    proc = gh_user(["api", "-X", "GET", f"/repos/{repo}/commits?per_page=1"])
    if proc.returncode == 0:
        return False
    text = (proc.stderr + proc.stdout).lower()
    return "http 409" in text and "empty" in text


def ensure_repo(repo: str, token: Secret) -> list[str]:
    """Make `repo` private with a first commit, a `dev` branch and the signed-commits ruleset, if
    they are missing. `token` is the App's: it signs the first commit. Returns what it made."""
    made: list[str] = []
    if gh_user_api("GET", f"/repos/{repo}", missing_ok=True) is None:
        proc = gh_user(["repo", "create", repo, "--private", "--add-readme"])
        if proc.returncode != 0:
            raise LiveError(f"gh repo create {repo} failed: {proc.stderr.strip()[:300]}")
        made.append(f"created {repo}")
    if repo_is_empty(repo):
        # A README through the Contents API as the App: signed, and it creates the default branch.
        api(
            "PUT",
            f"/repos/{repo}/contents/README.md",
            token,
            {
                "message": "test: seed the scratch repo",
                "content": base64.b64encode(SEED_README).decode(),
            },
        )
        made.append("seeded the empty repo with a README")
    info = gh_user_api("GET", f"/repos/{repo}")
    if gh_user_api("GET", f"/repos/{repo}/git/ref/heads/dev", missing_ok=True) is None:
        base = gh_user_api("GET", f"/repos/{repo}/git/ref/heads/{info['default_branch']}")
        gh_user_api(
            "POST",
            f"/repos/{repo}/git/refs",
            {"ref": "refs/heads/dev", "sha": base["object"]["sha"]},
        )
        made.append("created dev")
    rulesets = gh_user_api("GET", f"/repos/{repo}/rulesets") or []
    found = next((r for r in rulesets if r["name"] == RULESET_NAME), None)
    if found is None:
        gh_user_api("POST", f"/repos/{repo}/rulesets", ruleset_body())
        made.append(f"created ruleset {RULESET_NAME}")
    else:
        current = gh_user_api("GET", f"/repos/{repo}/rulesets/{found['id']}")
        if ruleset_differs(current, ruleset_body()):
            gh_user_api("PUT", f"/repos/{repo}/rulesets/{found['id']}", ruleset_body())
            made.append(f"updated ruleset {RULESET_NAME}")
    return made


# Every branch the suite makes: `rk wt start` wants `<type>/<description>` with a Conventional
# Commits type, so they are `test/livecheck-<label>-<ts>`.
BRANCH_PREFIX = "test/livecheck-"
OLD_BRANCH_PREFIX = "livecheck/"  # earlier runs, before rk's branch rule was checked
LABELS = ("control", "app", "user", "notoken")
# The one branch the ruleset leaves unprotected: it shows that publishing with a plain user token
# works and warns. Every other branch proves that signing is enforced.
USER_BRANCH_PATTERN = f"{BRANCH_PREFIX}user-"


def live_branch(label: str, stamp: int) -> str:
    return f"{BRANCH_PREFIX}{label}-{stamp}"


def user_config_text(worktrees: Path) -> str:
    """The user config the `rk` subprocesses read (REPO_KIT_CONFIG): just the worktree root."""
    return f'worktree_root = "{worktrees.as_posix()}"' + chr(10)


def ruleset_body() -> dict[str, Any]:
    return {
        "name": RULESET_NAME,
        "target": "branch",
        "enforcement": "active",
        "conditions": {
            "ref_name": {
                "include": ["~ALL"],
                "exclude": [f"refs/heads/{USER_BRANCH_PATTERN}*"],
            }
        },
        "rules": [{"type": "required_signatures"}],
    }


def ruleset_differs(current: Mapping[str, Any], wanted: Mapping[str, Any]) -> bool:
    """Whether a ruleset read from GitHub differs from `wanted` in what the suite relies on."""
    have_ref = current.get("conditions", {}).get("ref_name", {})
    want_ref = wanted["conditions"]["ref_name"]
    return (
        current.get("enforcement") != wanted["enforcement"]
        or sorted(have_ref.get("include", [])) != sorted(want_ref["include"])
        or sorted(have_ref.get("exclude", [])) != sorted(want_ref["exclude"])
        or sorted(r["type"] for r in current.get("rules", []))
        != sorted(r["type"] for r in wanted["rules"])
    )


def advance_dev(repo: str, token: Secret, stamp: str) -> str:
    """Move `dev` on with a signed commit (a file written through the Contents API as the App).
    Returns the new commit's sha."""
    path = f"live/dev-{stamp}.txt"
    _, doc = api(
        "PUT",
        f"/repos/{repo}/contents/{path}",
        token,
        {
            "message": f"test: move dev on ({stamp})",
            "content": base64.b64encode(stamp.encode()).decode(),
            "branch": "dev",
        },
    )
    return str(doc["commit"]["sha"])


def delete_branch(repo: str, token: Secret, branch: str) -> None:
    """Delete `branch` on origin. One that was never pushed (404 or 422) is not an error."""
    api("DELETE", f"/repos/{repo}/git/refs/heads/{branch}", token, ok_status=(404, 422))


def leftover_branches(repo: str, token: Secret) -> list[str]:
    """The suite's branches still on origin, from this or an earlier run."""
    found: list[str] = []
    for prefix in (BRANCH_PREFIX, OLD_BRANCH_PREFIX):
        _, refs = api(
            "GET", f"/repos/{repo}/git/matching-refs/heads/{prefix}", token, ok_status=(404,)
        )
        found += [r["ref"].removeprefix("refs/heads/") for r in refs or []]
    return found


# --- git and rk, locally ------------------------------------------------------------------------


def git(cwd: Path, *args: str, check: bool = True, env: Mapping[str, str] | None = None) -> str:
    proc = subprocess.run(
        ["git", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env={**os.environ, **GIT_ENV, **(env or {})},
    )
    if check and proc.returncode != 0:
        raise LiveError(f"git {' '.join(args)} failed: {proc.stderr.strip()[:300]}")
    return proc.stdout.strip() if check else proc.stdout + proc.stderr


def configure_clone(clone: Path) -> None:
    """Identity and settings that keep tree shas the same on every OS: no CRLF conversion, and a
    symlink is a plain file holding its target (core.symlinks=false), so no OS symlink is needed."""
    for key, value in (
        ("user.name", "Live Suite"),
        ("user.email", "live-suite@example.com"),
        ("core.autocrlf", "false"),
        ("core.symlinks", "false"),
        ("commit.gpgsign", "false"),
    ):
        git(clone, "config", key, value)


def rk_env(token: Secret | None, config_file: Path) -> dict[str, str]:
    """The environment for one `rk` run: no inherited token, then `token` as GH_TOKEN if given."""
    env = {k: v for k, v in os.environ.items() if k not in TOKEN_VARS}
    env.update(GIT_ENV)
    env["REPO_KIT_CONFIG"] = str(config_file)
    if token is not None:
        env["GH_TOKEN"] = token.reveal()
    return env


@dataclass
class RkRun:
    code: int
    stdout: str
    stderr: str
    doc: dict[str, Any] | None

    @property
    def error_codes(self) -> list[str]:
        return [e["code"] for e in (self.doc or {}).get("errors", [])]


def run_rk(
    args: list[str], cwd: Path, token: Secret | None, config_file: Path, rk: str = "rk"
) -> RkRun:
    try:
        proc = subprocess.run(
            [rk, *args],
            cwd=cwd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=rk_env(token, config_file),
        )
    except OSError as exc:  # subprocess's frames hold the env, GH_TOKEN included
        raise LiveError(f"could not run {rk}: {type(exc).__name__}: {exc.strerror}") from None
    doc = None
    if "--json" in args:
        try:
            doc = json.loads(proc.stdout)
        except json.JSONDecodeError:
            doc = None
    secrets = [token] if token is not None else []
    return RkRun(proc.returncode, redact(proc.stdout, secrets), redact(proc.stderr, secrets), doc)


# --- the publish scenario -----------------------------------------------------------------------

EXEC_PATH = "bin/run.sh"
NESTED_PATH = "deep/er/nested.txt"
LINK_PATH = "link-to-nested"
LINK_TARGET = "deep/er/nested.txt"
DELETED_PATH = "to-delete.txt"


def _commit(repo: Path, message: str) -> None:
    git(repo, "-c", "commit.gpgsign=false", "commit", "-q", "-m", message)


def build_publish_scenario(repo: Path) -> list[str]:
    """Commit, in `repo`, an executable file, a nested file, a symlink (mode 120000, with no OS
    symlink) and then a deletion. Returns the commit messages, oldest first."""
    (repo / "bin").mkdir(exist_ok=True)
    (repo / EXEC_PATH).write_text("#!/bin/sh\necho live\n", encoding="utf-8", newline="\n")
    (repo / "deep" / "er").mkdir(parents=True, exist_ok=True)
    (repo / NESTED_PATH).write_text("nested\n", encoding="utf-8", newline="\n")
    (repo / DELETED_PATH).write_text("to be deleted\n", encoding="utf-8", newline="\n")
    # With core.symlinks=false a link is a file holding its target text.
    (repo / LINK_PATH).write_text(LINK_TARGET, encoding="utf-8", newline="\n")
    git(repo, "add", EXEC_PATH, NESTED_PATH, DELETED_PATH)
    git(repo, "update-index", "--chmod=+x", EXEC_PATH)
    (repo / EXEC_PATH).chmod(0o755)  # so a filesystem that keeps modes sees no change
    blob = subprocess.run(
        ["git", "hash-object", "-w", "--stdin"],
        cwd=repo,
        input=LINK_TARGET,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    git(repo, "update-index", "--add", "--cacheinfo", f"120000,{blob},{LINK_PATH}")
    _commit(repo, "test: add an executable, a nested file and a symlink")
    git(repo, "rm", "-q", DELETED_PATH)
    _commit(repo, "test: delete a file")
    return ["test: add an executable, a nested file and a symlink", "test: delete a file"]


# --- results ------------------------------------------------------------------------------------


@dataclass
class Results:
    repo: str
    rk_version: str
    outcomes: dict[str, str] = field(default_factory=dict)
    notes: dict[str, str] = field(default_factory=dict)

    def render(self, secrets: Iterable[Secret | str] = (), when: datetime | None = None) -> str:
        stamp = (when or datetime.now(UTC)).strftime("%Y-%m-%d %H:%M UTC")
        lines = [
            f"# Live suite results: {self.repo}",
            "",
            f"- Date: {stamp}",
            f"- rk: {self.rk_version}",
            f"- Repo: {self.repo}",
            "",
            "| Test | Result |",
            "|---|---|",
        ]
        lines += [f"| `{name}` | {outcome} |" for name, outcome in self.outcomes.items()]
        if self.notes:
            lines += ["", "## Recorded", ""]
            lines += [f"- {key}: {value}" for key, value in self.notes.items()]
        return redact("\n".join(lines) + "\n", secrets)

    def filename(self, when: datetime | None = None) -> str:
        day = (when or datetime.now(UTC)).strftime("%Y-%m-%d")
        return f"{day}-{self.repo.replace('/', '-')}.md"
