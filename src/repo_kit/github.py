"""The GitHub interface: PRs, labels, comments, rulesets and repo settings, through `gh api`.

Everything that talks to GitHub goes through the `GitHub` protocol, so scenario tests swap in a
fake PR store (`tests/fakes.py`). `wt sync` and `wt done` read one PR and clear a label;
`update-prs` lists every open PR and updates, labels and comments on them.
"""

from __future__ import annotations

import base64
import json
import subprocess
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Protocol
from urllib.parse import quote

from repo_kit.errors import EnvironmentProblem, RkError

_PAGE_SIZE = 100


IMMUTABLE_RELEASES = "immutable_releases"  # a repo setting rk manages that PATCH can't set


class GitHubError(RkError):
    """A GitHub API call failed."""


def _error_entry(entry: Any) -> str:
    if not isinstance(entry, dict):
        return str(entry)
    if entry.get("message"):
        return str(entry["message"])
    return ", ".join(f"{k}: {v}" for k, v in entry.items())


def failure_detail(proc: subprocess.CompletedProcess[str]) -> str:
    """Why a `gh` call failed: its stderr line, plus GitHub's error body from stdout.

    `gh api` prints only a summary (`gh: Validation Failed (HTTP 422)`) on stderr; the reason,
    such as which ruleset field GitHub rejected, is in the JSON body it prints on stdout.
    """
    lines = [proc.stderr.strip()] if proc.stderr.strip() else []
    body = (proc.stdout or "").strip()
    if not body:
        return "\n".join(lines)
    try:
        data = json.loads(body)
    except json.JSONDecodeError:
        return "\n".join([*lines, body])
    if not isinstance(data, dict):
        return "\n".join([*lines, body])
    message = data.get("message")
    if message and not any(str(message) in line for line in lines):
        lines.append(str(message))
    lines.extend(f"- {_error_entry(entry)}" for entry in data.get("errors") or [])
    if data.get("documentation_url"):
        lines.append(f"see {data['documentation_url']}")
    return "\n".join(lines)


class GhMissing(GitHubError, EnvironmentProblem):
    """The `gh` CLI isn't installed (exit 3)."""

    exit_code = 3


@dataclass(frozen=True)
class PullRequest:
    number: int
    state: str  # "open" or "closed"
    merged: bool
    draft: bool
    base_ref: str
    head_ref: str
    labels: tuple[str, ...] = field(default=())
    head_sha: str = ""
    from_fork: bool = False

    @property
    def finished(self) -> bool:
        """Merged or closed: the branch's work is done with."""
        return self.merged or self.state == "closed"


class BaseStatus(StrEnum):
    """How a PR's head stands against its live base."""

    CURRENT = "current"  # already has every base commit
    BEHIND = "behind"  # missing base commits, and they merge cleanly
    CONFLICTING = "conflicting"  # missing base commits, and they conflict
    UNKNOWN = "unknown"  # GitHub hasn't worked out mergeability yet


@dataclass(frozen=True)
class UpdateResult:
    """Whether GitHub took an update-branch request. A refusal is a result, not an error."""

    ok: bool
    detail: str = ""


@dataclass(frozen=True)
class TreeEntry:
    """One path of a Git Data API tree: a blob (or submodule commit), or a deletion (`sha` None)."""

    path: str
    mode: str
    sha: str | None
    type: str = "blob"


@dataclass(frozen=True)
class CreatedCommit:
    """A commit made through the Git Data API, and whether GitHub signed it."""

    sha: str
    verified: bool
    reason: str = ""


class GitHub(Protocol):
    def pr_for_branch(self, branch: str) -> PullRequest | None:
        """The PR whose head is `branch` in this repo: the open one, else the most recent."""
        ...

    def prs_for_branch(self, branch: str) -> list[PullRequest]:
        """Every PR whose head is `branch` in this repo, in any state, with its head SHA."""
        ...

    def pr(self, number: int) -> PullRequest | None:
        """PR `number` as it is now, or None if there is no such PR."""
        ...

    def remove_label(self, number: int, label: str) -> None:
        """Remove `label` from PR `number`; a label that isn't there is not an error."""
        ...

    def list_open_prs(self) -> list[PullRequest]:
        """Every open PR in this repo, across all pages."""
        ...

    def base_status(self, pr: PullRequest) -> BaseStatus:
        """How `pr`'s head stands against its live base."""
        ...

    def update_branch(self, number: int, expected_head_sha: str) -> UpdateResult:
        """Merge PR `number`'s base into its head, only if the head is still `expected_head_sha`."""
        ...

    def add_label(self, number: int, label: str) -> None:
        """Add `label` to PR `number`."""
        ...

    def upsert_comment(self, number: int, marker: str, body: str) -> bool:
        """Keep one comment on PR `number`, found again by the hidden `marker`.

        True if it created or edited the comment, False if it was already as wanted.
        """
        ...

    def read_file(self, path: str) -> str | None:
        """The text of `path` on the default branch, or None if it isn't there."""
        ...

    def retarget(self, number: int, base: str) -> None:
        """Change PR `number`'s base branch to `base`."""
        ...

    def create_pr(
        self, head: str, base: str, title: str, body: str, *, draft: bool = False
    ) -> PullRequest:
        """Open a PR from branch `head` (already pushed) into `base`."""
        ...

    # The Git Data API, for `rk wt publish`: GitHub signs the commits an App makes here.

    def create_blob(self, data: bytes) -> str:
        """Store `data` as a blob; its SHA."""
        ...

    def create_tree(self, base_tree: str | None, entries: list[TreeEntry]) -> str:
        """A tree of `base_tree` with `entries` applied (a whole tree without a base); its SHA."""
        ...

    def create_commit(self, message: str, tree: str, parents: list[str]) -> CreatedCommit:
        """A commit with no author or committer given, so an App's commit is signed."""
        ...

    def create_ref(self, branch: str, sha: str) -> bool:
        """Create branch `branch` at `sha`. False if it already exists."""
        ...

    def update_ref(self, branch: str, sha: str) -> bool:
        """Move `branch` to `sha`, fast-forward only. False if that isn't a fast-forward."""
        ...


def pick_pr(prs: list[PullRequest]) -> PullRequest | None:
    """Prefer an open PR; otherwise the most recent (highest number)."""
    open_prs = [pr for pr in prs if pr.state == "open"]
    candidates = open_prs or prs
    return max(candidates, key=lambda pr: pr.number, default=None)


def pr_from_api(data: dict[str, Any]) -> PullRequest:
    # A deleted fork leaves `head.repo` null.
    head_repo = data["head"].get("repo")
    return PullRequest(
        number=data["number"],
        state=data["state"],
        merged=bool(data.get("merged_at")),
        draft=bool(data.get("draft")),
        base_ref=data["base"]["ref"],
        head_ref=data["head"]["ref"],
        labels=tuple(label["name"] for label in data.get("labels", [])),
        head_sha=data["head"]["sha"],
        from_fork=head_repo is None or head_repo["full_name"] != data["base"]["repo"]["full_name"],
    )


class NoGitHub:
    """For an origin that isn't on GitHub (a local or other remote): there are no PRs."""

    def pr_for_branch(self, branch: str) -> PullRequest | None:
        return None

    def prs_for_branch(self, branch: str) -> list[PullRequest]:
        return []

    def pr(self, number: int) -> PullRequest | None:
        return None

    def remove_label(self, number: int, label: str) -> None:
        return None

    def list_open_prs(self) -> list[PullRequest]:
        return []

    def base_status(self, pr: PullRequest) -> BaseStatus:
        raise GitHubError("origin isn't on GitHub, so there are no PRs to check")

    def update_branch(self, number: int, expected_head_sha: str) -> UpdateResult:
        raise GitHubError("origin isn't on GitHub, so there are no PRs to update")

    def add_label(self, number: int, label: str) -> None:
        return None

    def upsert_comment(self, number: int, marker: str, body: str) -> bool:
        return False

    def read_file(self, path: str) -> str | None:
        return None

    def retarget(self, number: int, base: str) -> None:
        raise GitHubError("origin isn't on GitHub, so there are no PRs to retarget")

    def create_pr(
        self, head: str, base: str, title: str, body: str, *, draft: bool = False
    ) -> PullRequest:
        raise GitHubError("origin isn't on GitHub, so there is nowhere to open a PR")

    def _no_publish(self) -> GitHubError:
        return GitHubError("origin isn't on GitHub, so there is nowhere to publish to")

    def create_blob(self, data: bytes) -> str:
        raise self._no_publish()

    def create_tree(self, base_tree: str | None, entries: list[TreeEntry]) -> str:
        raise self._no_publish()

    def create_commit(self, message: str, tree: str, parents: list[str]) -> CreatedCommit:
        raise self._no_publish()

    def create_ref(self, branch: str, sha: str) -> bool:
        raise self._no_publish()

    def update_ref(self, branch: str, sha: str) -> bool:
        raise self._no_publish()


class RepoSetup(Protocol):
    """The repo-level settings `rk configure` reads and writes."""

    def labels(self) -> list[str]:
        """The names of every label in the repo."""
        ...

    def create_label(self, name: str, color: str, description: str) -> None: ...

    def variables(self) -> dict[str, str]:
        """Every Actions variable in the repo, by name."""
        ...

    def set_variable(self, name: str, value: str) -> None: ...

    def secret_names(self) -> list[str]:
        """The names of the repo's Actions secrets. Their values can't be read back."""
        ...

    def rulesets(self) -> list[dict[str, Any]]:
        """The repo's own rulesets (not inherited ones), each in full detail."""
        ...

    def create_ruleset(self, payload: dict[str, Any]) -> None: ...

    def update_ruleset(self, ruleset_id: int, payload: dict[str, Any]) -> None: ...

    def delete_ruleset(self, ruleset_id: int) -> None:
        """Only for a stale `repo-kit: …` ruleset, after `rk github apply` has asked."""
        ...

    def repo_settings(self) -> dict[str, Any]:
        """`GET /repos/{o}/{r}`: some settings are only there for an admin."""
        ...

    def update_repo_settings(self, values: dict[str, Any]) -> None: ...

    def set_secret(self, name: str, value: str) -> None:
        """Store an Actions secret. The value goes to `gh` on stdin, never as an argument."""
        ...

    def delete_secret(self, name: str) -> None:
        """Delete a repo-level Actions secret."""
        ...

    def environment_branches(self, environment: str) -> list[str] | None:
        """The branches allowed to use an environment: None if it doesn't exist, `["*"]` if any
        branch may, `["<protected>"]` if any protected branch may, else each allowed name pattern
        (a tag pattern as `tag:<pattern>`)."""
        ...

    def ensure_environment(self, environment: str, branch: str) -> None:
        """Create the environment if needed, and let exactly `branch` use it."""
        ...

    def environment_secret_names(self, environment: str) -> list[str]:
        """The names of an existing environment's secrets."""
        ...

    def set_environment_secret(self, environment: str, name: str, value: str) -> None:
        """Store an environment secret. The value goes to `gh` on stdin, never as an argument."""
        ...


class RepoCreator(Protocol):
    """Making a repo: what `rk new` needs from GitHub, apart from one repo's own PRs."""

    def default_owner(self) -> str:
        """The account the signed-in user creates repos under."""
        ...

    def repo_exists(self, owner: str, name: str) -> bool: ...

    def create_repo(self, owner: str, name: str, *, private: bool) -> str:
        """Create an empty repo (no README, no template) and return its clone URL."""
        ...

    def clone_url(self, owner: str, name: str) -> str:
        """The URL `origin` takes for a repo, whether or not it exists yet."""
        ...


ANY_BRANCH = "*"
PROTECTED_BRANCHES = "<protected>"


class GhCliGitHub:
    """`GitHub` and `RepoSetup` backed by the `gh` CLI, which handles auth and hosts."""

    def __init__(self, owner: str, repo: str) -> None:
        self.owner = owner
        self.repo = repo

    @property
    def _repo(self) -> str:
        return f"repos/{self.owner}/{self.repo}"

    def _gh(self, *args: str, stdin: str | None = None) -> subprocess.CompletedProcess[str]:
        """Run `gh <args>`. Anything secret goes in `stdin`, never in `args`."""
        try:
            return subprocess.run(
                ["gh", *args],
                input=stdin,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
        except FileNotFoundError as exc:
            raise GhMissing(
                "gh is not on PATH: install the GitHub CLI and `gh auth login`",
                code="gh_missing",
            ) from exc

    def _gh_ok(self, *args: str, stdin: str | None = None) -> str:
        proc = self._gh(*args, stdin=stdin)
        if proc.returncode != 0:
            raise GitHubError(f"`gh {' '.join(args)}` failed:\n{failure_detail(proc)}")
        return proc.stdout

    def _run(self, *args: str, stdin: str | None = None) -> subprocess.CompletedProcess[str]:
        return self._gh("api", *args, stdin=stdin)

    def _api(self, *args: str, allow_404: bool = False, stdin: str | None = None) -> Any:
        proc = self._run(*args, stdin=stdin)
        if proc.returncode != 0:
            if allow_404 and "HTTP 404" in proc.stderr:
                return None
            raise GitHubError(f"`gh api {' '.join(args)}` failed:\n{failure_detail(proc)}")
        return json.loads(proc.stdout) if proc.stdout.strip() else None

    def latest_release_tag(self) -> str:
        """The tag of this repo's newest published release."""
        data = self._api(f"{self._repo}/releases/latest")
        tag = data.get("tag_name") if isinstance(data, dict) else None
        if not isinstance(tag, str) or not tag:
            raise GitHubError(f"{self.owner}/{self.repo} has no latest release with a tag")
        return tag

    def _paged(self, path: str) -> list[Any]:
        """Every item of a list endpoint."""
        separator = "&" if "?" in path else "?"
        items: list[Any] = []
        page = 1
        while True:
            batch = self._api(f"{path}{separator}per_page={_PAGE_SIZE}&page={page}") or []
            items.extend(batch)
            if len(batch) < _PAGE_SIZE:
                return items
            page += 1

    def pr_for_branch(self, branch: str) -> PullRequest | None:
        return pick_pr(self.prs_for_branch(branch))

    def prs_for_branch(self, branch: str) -> list[PullRequest]:
        head = quote(f"{self.owner}:{branch}", safe="")
        # A head filter matches a handful of PRs at most, so one page is enough.
        data = self._api(f"repos/{self.owner}/{self.repo}/pulls?head={head}&state=all&per_page=100")
        return [pr_from_api(item) for item in data or []]

    def pr(self, number: int) -> PullRequest | None:
        data = self._api(f"{self._repo}/pulls/{number}", allow_404=True)
        return None if data is None else pr_from_api(data)

    def remove_label(self, number: int, label: str) -> None:
        self._api(
            "-X",
            "DELETE",
            f"repos/{self.owner}/{self.repo}/issues/{number}/labels/{quote(label, safe='')}",
            allow_404=True,
        )

    def list_open_prs(self) -> list[PullRequest]:
        return [pr_from_api(item) for item in self._paged(f"{self._repo}/pulls?state=open")]

    def base_status(self, pr: PullRequest) -> BaseStatus:
        base = quote(pr.base_ref, safe="/")
        head = quote(pr.head_ref, safe="/")
        compare = self._api(f"{self._repo}/compare/{base}...{head}?per_page=1")
        if compare["behind_by"] == 0:
            return BaseStatus.CURRENT
        mergeable = self._api(f"{self._repo}/pulls/{pr.number}")["mergeable"]
        if mergeable is None:
            return BaseStatus.UNKNOWN
        return BaseStatus.BEHIND if mergeable else BaseStatus.CONFLICTING

    def update_branch(self, number: int, expected_head_sha: str) -> UpdateResult:
        # 422 is GitHub refusing this update, such as the head having moved. Anything else, such as
        # a missing App permission, is a failure that must be seen.
        args = (
            "-X",
            "PUT",
            f"{self._repo}/pulls/{number}/update-branch",
            "-f",
            f"expected_head_sha={expected_head_sha}",
        )
        proc = self._run(*args)
        if proc.returncode == 0:
            return UpdateResult(ok=True)
        if "HTTP 422" in proc.stderr:
            return UpdateResult(ok=False, detail=failure_detail(proc))
        raise GitHubError(f"`gh api {' '.join(args)}` failed:\n{failure_detail(proc)}")

    def add_label(self, number: int, label: str) -> None:
        self._api("-X", "POST", f"{self._repo}/issues/{number}/labels", "-f", f"labels[]={label}")

    def upsert_comment(self, number: int, marker: str, body: str) -> bool:
        text = f"{marker}\n{body}"
        path = f"{self._repo}/issues/{number}/comments"
        existing = next((c for c in self._paged(path) if marker in c["body"]), None)
        if existing is None:
            self._api("-X", "POST", path, "-f", f"body={text}")
            return True
        if existing["body"] == text:
            return False
        comment = f"{self._repo}/issues/comments/{existing['id']}"
        self._api("-X", "PATCH", comment, "-f", f"body={text}")
        return True

    def read_file(self, path: str) -> str | None:
        data = self._api(f"{self._repo}/contents/{quote(path)}", allow_404=True)
        if data is None:
            return None
        return base64.b64decode(data["content"]).decode("utf-8")

    def retarget(self, number: int, base: str) -> None:
        self._api("-X", "PATCH", f"{self._repo}/pulls/{number}", "-f", f"base={base}")

    def create_pr(
        self, head: str, base: str, title: str, body: str, *, draft: bool = False
    ) -> PullRequest:
        data = self._api(
            "-X",
            "POST",
            f"{self._repo}/pulls",
            "-f",
            f"head={head}",
            "-f",
            f"base={base}",
            "-f",
            f"title={title}",
            "-f",
            f"body={body}",
            "-F",
            f"draft={'true' if draft else 'false'}",
        )
        return pr_from_api(data)

    # --- the Git Data API ---

    def _post_json(self, path: str, payload: dict[str, Any]) -> Any:
        # On stdin, so a large blob's base64 never meets an argument-length limit.
        return self._api("-X", "POST", path, "--input", "-", stdin=json.dumps(payload))

    def create_blob(self, data: bytes) -> str:
        content = base64.b64encode(data).decode("ascii")
        body = {"content": content, "encoding": "base64"}
        return str(self._post_json(f"{self._repo}/git/blobs", body)["sha"])

    def create_tree(self, base_tree: str | None, entries: list[TreeEntry]) -> str:
        payload: dict[str, Any] = {
            "tree": [
                {"path": e.path, "mode": e.mode, "type": e.type, "sha": e.sha} for e in entries
            ]
        }
        if base_tree:
            payload["base_tree"] = base_tree
        return str(self._post_json(f"{self._repo}/git/trees", payload)["sha"])

    def create_commit(self, message: str, tree: str, parents: list[str]) -> CreatedCommit:
        # No author or committer: GitHub signs an App's commit only when neither is given.
        payload = {"message": message, "tree": tree, "parents": parents}
        data = self._post_json(f"{self._repo}/git/commits", payload)
        verification = data.get("verification") or {}
        return CreatedCommit(
            sha=str(data["sha"]),
            verified=bool(verification.get("verified")),
            reason=str(verification.get("reason") or ""),
        )

    def _ref_call(self, method: str, path: str, payload: dict[str, Any]) -> bool:
        """True if GitHub took the ref change; False on its refusal (HTTP 422)."""
        args = ("-X", method, path, "--input", "-")
        proc = self._run(*args, stdin=json.dumps(payload))
        if proc.returncode == 0:
            return True
        if "HTTP 422" in proc.stderr:
            return False
        raise GitHubError(f"`gh api {' '.join(args)}` failed:\n{failure_detail(proc)}")

    def create_ref(self, branch: str, sha: str) -> bool:
        payload = {"ref": f"refs/heads/{branch}", "sha": sha}
        return self._ref_call("POST", f"{self._repo}/git/refs", payload)

    def update_ref(self, branch: str, sha: str) -> bool:
        path = f"{self._repo}/git/refs/heads/{quote(branch, safe='/')}"
        return self._ref_call("PATCH", path, {"sha": sha, "force": False})

    # --- RepoSetup ---

    @property
    def _full_name(self) -> str:
        return f"{self.owner}/{self.repo}"

    def labels(self) -> list[str]:
        return [label["name"] for label in self._paged(f"{self._repo}/labels")]

    def create_label(self, name: str, color: str, description: str) -> None:
        self._api(
            "-X",
            "POST",
            f"{self._repo}/labels",
            "-f",
            f"name={name}",
            "-f",
            f"color={color}",
            "-f",
            f"description={description}",
        )

    def variables(self) -> dict[str, str]:
        out = self._gh_ok("variable", "list", "--repo", self._full_name, "--json", "name,value")
        return {item["name"]: item["value"] for item in json.loads(out or "[]")}

    def set_variable(self, name: str, value: str) -> None:
        self._gh_ok("variable", "set", name, "--repo", self._full_name, "--body", value)

    def secret_names(self) -> list[str]:
        out = self._gh_ok("secret", "list", "--repo", self._full_name, "--json", "name")
        return [item["name"] for item in json.loads(out or "[]")]

    def rulesets(self) -> list[dict[str, Any]]:
        # The list leaves out rules and bypass actors, so each one is read again in full.
        listed = self._paged(f"{self._repo}/rulesets?includes_parents=false")
        return [self._api(f"{self._repo}/rulesets/{item['id']}") for item in listed]

    def _send(self, method: str, path: str, payload: dict[str, Any]) -> None:
        # The body goes on stdin as JSON, so booleans, numbers and lists keep their types.
        self._api("-X", method, path, "--input", "-", stdin=json.dumps(payload))

    def create_ruleset(self, payload: dict[str, Any]) -> None:
        self._send("POST", f"{self._repo}/rulesets", payload)

    def update_ruleset(self, ruleset_id: int, payload: dict[str, Any]) -> None:
        self._send("PUT", f"{self._repo}/rulesets/{ruleset_id}", payload)

    def delete_ruleset(self, ruleset_id: int) -> None:
        self._api("-X", "DELETE", f"{self._repo}/rulesets/{ruleset_id}")

    def repo_settings(self) -> dict[str, Any]:
        data = self._api(self._repo)
        settings = data if isinstance(data, dict) else {}
        # Immutable releases have their own endpoint, readable only by an admin: without it the
        # key is left out, and the diff shows it as not visible.
        try:
            immutable = self._api(f"{self._repo}/immutable-releases")
        except GitHubError:
            immutable = None
        if isinstance(immutable, dict) and "enabled" in immutable:
            settings = {**settings, IMMUTABLE_RELEASES: immutable["enabled"]}
        return settings

    def update_repo_settings(self, values: dict[str, Any]) -> None:
        rest = dict(values)
        if IMMUTABLE_RELEASES in rest:
            method = "PUT" if rest.pop(IMMUTABLE_RELEASES) else "DELETE"
            self._api("-X", method, f"{self._repo}/immutable-releases")
        if rest:
            self._send("PATCH", self._repo, rest)

    def set_secret(self, name: str, value: str) -> None:
        # Without --body, gh reads the value from stdin: it never appears in a process listing.
        self._gh_ok("secret", "set", name, "--repo", self._full_name, stdin=value)

    def delete_secret(self, name: str) -> None:
        self._gh_ok("secret", "delete", name, "--repo", self._full_name)

    def _environment(self, environment: str) -> str:
        return f"{self._repo}/environments/{quote(environment, safe='')}"

    def _branch_policies(self, environment: str) -> list[dict[str, Any]]:
        data = self._api(f"{self._environment(environment)}/deployment-branch-policies")
        return list((data or {}).get("branch_policies", []))

    def environment_branches(self, environment: str) -> list[str] | None:
        data = self._api(self._environment(environment), allow_404=True)
        if data is None:
            return None
        policy = data.get("deployment_branch_policy")
        if not policy:
            return [ANY_BRANCH]
        if policy.get("protected_branches"):
            return [PROTECTED_BRANCHES]
        return [
            p["name"] if p.get("type", "branch") == "branch" else f"tag:{p['name']}"
            for p in self._branch_policies(environment)
        ]

    def ensure_environment(self, environment: str, branch: str) -> None:
        policy = {"protected_branches": False, "custom_branch_policies": True}
        self._send("PUT", self._environment(environment), {"deployment_branch_policy": policy})
        path = f"{self._environment(environment)}/deployment-branch-policies"
        found = False
        for existing in self._branch_policies(environment):
            if existing["name"] == branch and existing.get("type", "branch") == "branch":
                found = True
            else:
                self._api("-X", "DELETE", f"{path}/{existing['id']}")
        if not found:
            self._send("POST", path, {"name": branch, "type": "branch"})

    def environment_secret_names(self, environment: str) -> list[str]:
        out = self._gh_ok(
            "secret", "list", "--env", environment, "--repo", self._full_name, "--json", "name"
        )
        return [item["name"] for item in json.loads(out or "[]")]

    def set_environment_secret(self, environment: str, name: str, value: str) -> None:
        # As set_secret: the value goes on stdin only.
        self._gh_ok(
            "secret", "set", name, "--env", environment, "--repo", self._full_name, stdin=value
        )


def latest_release() -> str:
    """The tag of repo-kit's newest published release (`vX.Y.Z`), by `gh api`. Public data, so
    any `gh` login will do."""
    return GhCliGitHub("GreenMachine582", "repo-kit").latest_release_tag()


class GhCliRepoCreator:
    """`RepoCreator` backed by the `gh` CLI."""

    def __init__(self) -> None:
        self._gh = GhCliGitHub("", "")

    def default_owner(self) -> str:
        data = self._gh._api("user")
        login = data.get("login") if isinstance(data, dict) else None
        if not login:
            raise GitHubError("GitHub didn't say who is signed in: run `gh auth login`")
        return str(login)

    def repo_exists(self, owner: str, name: str) -> bool:
        return self._gh._api(f"repos/{owner}/{name}", allow_404=True) is not None

    def clone_url(self, owner: str, name: str) -> str:
        return f"https://github.com/{owner}/{name}.git"

    def create_repo(self, owner: str, name: str, *, private: bool) -> str:
        visibility = "--private" if private else "--public"
        self._gh._gh_ok("repo", "create", f"{owner}/{name}", visibility)
        return self.clone_url(owner, name)
