"""In-memory stand-ins for GitHub, behind the `repo_kit.github.GitHub` protocol."""

from __future__ import annotations

import copy
import dataclasses
import os
import subprocess
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

from repo_kit import git
from repo_kit.credentials import EMPTY_FILE, SopsError
from repo_kit.github import (
    BaseStatus,
    CreatedCommit,
    GitHubError,
    PullRequest,
    TreeEntry,
    UpdateResult,
    pick_pr,
)

# Who GitHub records as author and committer of a commit an App makes through the API.
APP_AUTHOR = {
    "GIT_AUTHOR_NAME": "gth-release-bot[bot]",
    "GIT_AUTHOR_EMAIL": "1+gth-release-bot[bot]@users.noreply.github.com",
    "GIT_COMMITTER_NAME": "GitHub",
    "GIT_COMMITTER_EMAIL": "noreply@github.com",
}

PEM = "-----BEGIN RSA PRIVATE KEY-----\nMAMCAQA=\n-----END RSA PRIVATE KEY-----\n"
RELEASE_PEM = "-----BEGIN RSA PRIVATE KEY-----\nMAMCAQE=\n-----END RSA PRIVATE KEY-----\n"
NEW_PEM = (
    "-----BEGIN RSA PRIVATE KEY-----\nMAMCAQI=\n-----END RSA PRIVATE KEY-----\n"  # a rotated key
)


class FakeSops:
    """Encrypted files as plain dicts in memory, behind `repo_kit.credentials.Sops`."""

    def __init__(self) -> None:
        self.files: dict[Path, dict[str, Any]] = {}
        self.recipients: dict[Path, list[str]] = {}
        self.readable = True  # False: this machine's age key isn't a recipient
        self.installed: tuple[int, int] | None = (3, 10)
        self.writes: list[str] = []

    def version(self) -> tuple[int, int] | None:
        return self.installed

    def decrypt(self, path: Path) -> dict[str, Any]:
        if not self.readable or path not in self.files:
            raise SopsError(f"`sops decrypt {path}` failed:\nno matching age key")
        return copy.deepcopy(self.files[path])

    def set_value(self, path: Path, keys: tuple[str, ...], value: str) -> None:
        self.writes.append(f"set {'.'.join(keys)}")
        node = self.files[path]
        for key in keys[:-1]:
            node = node.setdefault(key, {})
        node[keys[-1]] = value

    def create(self, path: Path, recipient: str) -> None:
        self.writes.append(f"create {path.name}")
        path.write_text("{}", encoding="utf-8")  # stands in for the ciphertext
        self.files[path] = copy.deepcopy(EMPTY_FILE)
        self.recipients[path] = [recipient]

    def add_recipient(self, path: Path, recipient: str) -> None:
        self.writes.append(f"add {recipient}")
        self.recipients.setdefault(path, []).append(recipient)

    def remove_recipient(self, path: Path, recipient: str) -> None:
        self.writes.append(f"remove {recipient}")
        self.recipients[path].remove(recipient)

    def unset_value(self, path: Path, keys: tuple[str, ...]) -> None:
        self.writes.append(f"unset {'.'.join(keys)}")
        node = self.files[path]
        for key in keys[:-1]:
            node = node[key]
        del node[keys[-1]]

    def list_recipients(self, path: Path) -> list[str]:
        return list(self.recipients.get(path, []))


def stored_credentials(
    tmp_path: Path, pr_client: str = "Iv23abc", release_client: str = "Iv23rel"
) -> tuple[Path, FakeSops]:
    """A credentials file holding both Apps, and the fake sops that reads it."""
    path = tmp_path / "secrets.sops.json"
    path.write_text("{}", encoding="utf-8")
    sops = FakeSops()
    sops.files[path] = {
        "pr_bot": {"client_id": pr_client, "private_key": PEM},
        "release_bot": {"client_id": release_client, "private_key": RELEASE_PEM},
    }
    return path, sops


class FakeRepoSetup:
    """Repo labels, variables and secrets in memory, behind `repo_kit.github.RepoSetup`."""

    def __init__(self) -> None:
        self.label_set: dict[str, tuple[str, str]] = {}
        self.vars: dict[str, str] = {}
        self.secrets: dict[str, str] = {}  # repo-level: readable from any pushed branch
        self.environments: dict[str, list[str]] = {}  # name -> the branches allowed to use it
        self.env_secrets: dict[str, dict[str, str]] = {}
        self.ruleset_list: list[dict[str, Any]] = []
        self.settings: dict[str, Any] = {}
        self.writes: list[str] = []

    def labels(self) -> list[str]:
        return list(self.label_set)

    def create_label(self, name: str, color: str, description: str) -> None:
        self.writes.append(f"label {name}")
        self.label_set[name] = (color, description)

    def variables(self) -> dict[str, str]:
        return dict(self.vars)

    def set_variable(self, name: str, value: str) -> None:
        self.writes.append(f"variable {name}")
        self.vars[name] = value

    def secret_names(self) -> list[str]:
        return list(self.secrets)

    def set_secret(self, name: str, value: str) -> None:
        self.writes.append(f"secret {name}")
        self.secrets[name] = value

    def delete_secret(self, name: str) -> None:
        self.writes.append(f"delete secret {name}")
        del self.secrets[name]

    def environment_branches(self, environment: str) -> list[str] | None:
        allowed = self.environments.get(environment)
        return None if allowed is None else list(allowed)

    def ensure_environment(self, environment: str, branch: str) -> None:
        self.writes.append(f"environment {environment}")
        self.environments[environment] = [branch]
        self.env_secrets.setdefault(environment, {})

    def environment_secret_names(self, environment: str) -> list[str]:
        assert environment in self.environments, "gh fails on a missing environment"
        return list(self.env_secrets.get(environment, {}))

    def set_environment_secret(self, environment: str, name: str, value: str) -> None:
        assert environment in self.environments, "gh fails on a missing environment"
        self.writes.append(f"secret {name} in {environment}")
        self.env_secrets.setdefault(environment, {})[name] = value

    def key(self, app: Any) -> str | None:
        """The private key stored for an App in its environment, if any."""
        return self.env_secrets.get(app.environment, {}).get(app.private_key_secret)

    def rulesets(self) -> list[dict[str, Any]]:
        return copy.deepcopy(self.ruleset_list)

    def create_ruleset(self, payload: dict[str, Any]) -> None:
        self.writes.append(f"ruleset create {payload['name']}")
        new_id = max((r.get("id", 0) for r in self.ruleset_list), default=0) + 1
        self.ruleset_list.append({**copy.deepcopy(payload), "id": new_id})

    def update_ruleset(self, ruleset_id: int, payload: dict[str, Any]) -> None:
        self.writes.append(f"ruleset update {payload['name']}")
        [index] = [i for i, r in enumerate(self.ruleset_list) if r.get("id") == ruleset_id]
        self.ruleset_list[index] = {**copy.deepcopy(payload), "id": ruleset_id}

    def delete_ruleset(self, ruleset_id: int) -> None:
        [ruleset] = [r for r in self.ruleset_list if r.get("id") == ruleset_id]
        self.writes.append(f"ruleset delete {ruleset['name']}")
        self.ruleset_list.remove(ruleset)

    def repo_settings(self) -> dict[str, Any]:
        return dict(self.settings)

    def update_repo_settings(self, values: dict[str, Any]) -> None:
        self.writes.append(f"settings {','.join(values)}")
        self.settings.update(values)


class FakeGitHub:
    """A PR store: tests add PRs, and rk reads, labels, comments on and updates them.

    With a bare `origin`, heads are read live and updates are real merges there. An update finishes
    at once, where GitHub answers 202 and does the work asynchronously.
    """

    def __init__(self, origin: Path | None = None) -> None:
        self.origin = origin
        self.prs: list[PullRequest] = []
        self.removed_labels: list[tuple[int, str]] = []
        self.added_labels: list[tuple[int, str]] = []
        self.comments: dict[int, list[str]] = {}
        self.files: dict[str, str] = {}
        self.created: list[tuple[int, str, str]] = []
        # The Git Data API, written into the bare origin.
        self.signs = True  # False: the token isn't an App's, so commits come back unverified
        self.blobs: list[str] = []
        self.commit_messages: list[str] = []
        self.ref_updates: list[tuple[str, str]] = []
        self.before_ref_update: Callable[[str], None] | None = None  # e.g. move the branch first

    def add_pr(
        self,
        head: str,
        base: str = "dev",
        state: str = "open",
        merged: bool = False,
        draft: bool = False,
        labels: tuple[str, ...] = (),
        from_fork: bool = False,
        head_sha: str = "",
    ) -> PullRequest:
        pr = PullRequest(
            number=len(self.prs) + 1,
            state="closed" if merged else state,
            merged=merged,
            draft=draft,
            base_ref=base,
            head_ref=head,
            labels=tuple(labels),
            from_fork=from_fork,
            head_sha=head_sha,
        )
        self.prs.append(pr)
        return pr

    def get(self, number: int) -> PullRequest:
        return next(pr for pr in self.prs if pr.number == number)

    def retarget(self, number: int, base: str) -> None:
        self.prs = [
            dataclasses.replace(pr, base_ref=base) if pr.number == number else pr for pr in self.prs
        ]

    def _bare(self) -> Path:
        assert self.origin is not None, "this call needs FakeGitHub(origin)"
        return self.origin

    def _sha(self, branch: str) -> str:
        return git.out(["rev-parse", f"refs/heads/{branch}"], self._bare())

    def _merge_tree(self, head: str, base: str) -> str | None:
        """The tree of merging `base` into `head`, or None on a conflict."""
        proc = git.run(["merge-tree", "--write-tree", head, base], self._bare(), check=False)
        return proc.stdout.splitlines()[0] if proc.returncode == 0 else None

    def _set_labels(self, number: int, labels: tuple[str, ...]) -> None:
        self.prs = [
            dataclasses.replace(pr, labels=labels) if pr.number == number else pr for pr in self.prs
        ]

    # --- the GitHub protocol ---

    def pr_for_branch(self, branch: str) -> PullRequest | None:
        return pick_pr([pr for pr in self.prs if pr.head_ref == branch])

    def prs_for_branch(self, branch: str) -> list[PullRequest]:
        return [pr for pr in self.prs if pr.head_ref == branch]

    def pr(self, number: int) -> PullRequest | None:
        return next((pr for pr in self.prs if pr.number == number), None)

    def remove_label(self, number: int, label: str) -> None:
        self.removed_labels.append((number, label))
        self._set_labels(number, tuple(lb for lb in self.get(number).labels if lb != label))

    def list_open_prs(self) -> list[PullRequest]:
        return [
            dataclasses.replace(pr, head_sha=self._sha(pr.head_ref))
            for pr in self.prs
            if pr.state == "open"
        ]

    def base_status(self, pr: PullRequest) -> BaseStatus:
        head, base = self._sha(pr.head_ref), self._sha(pr.base_ref)
        ancestor = git.run(["merge-base", "--is-ancestor", base, head], self._bare(), check=False)
        if ancestor.returncode == 0:
            return BaseStatus.CURRENT
        return BaseStatus.BEHIND if self._merge_tree(head, base) else BaseStatus.CONFLICTING

    def update_branch(self, number: int, expected_head_sha: str) -> UpdateResult:
        pr = self.get(number)
        head, base = self._sha(pr.head_ref), self._sha(pr.base_ref)
        if head != expected_head_sha:
            return UpdateResult(ok=False, detail="the head moved (HTTP 422)")
        tree = self._merge_tree(head, base)
        if tree is None:
            return UpdateResult(ok=False, detail="merge conflict (HTTP 422)")
        message = f"Merge branch '{pr.base_ref}' into {pr.head_ref}"
        merge = git.out(["commit-tree", tree, "-p", head, "-p", base, "-m", message], self._bare())
        git.run(["update-ref", f"refs/heads/{pr.head_ref}", merge, head], self._bare())
        return UpdateResult(ok=True)

    def add_label(self, number: int, label: str) -> None:
        self.added_labels.append((number, label))
        labels = self.get(number).labels
        if label not in labels:
            self._set_labels(number, (*labels, label))

    def upsert_comment(self, number: int, marker: str, body: str) -> bool:
        text = f"{marker}\n{body}"
        comments = self.comments.setdefault(number, [])
        for index, existing in enumerate(comments):
            if marker in existing:
                comments[index] = text
                return existing != text
        comments.append(text)
        return True

    def read_file(self, path: str) -> str | None:
        return self.files.get(path)

    def create_pr(
        self, head: str, base: str, title: str, body: str, *, draft: bool = False
    ) -> PullRequest:
        pr = self.add_pr(head, base, draft=draft)
        self.created.append((pr.number, title, body))
        return pr

    # --- the Git Data API ---

    def _git_bytes(self, args: list[str], data: bytes, env: dict[str, str] | None = None) -> str:
        proc = subprocess.run(
            ["git", *args],
            cwd=self._bare(),
            input=data,
            capture_output=True,
            env={**os.environ, **(env or {})},
            check=True,
        )
        return proc.stdout.decode().strip()

    def create_blob(self, data: bytes) -> str:
        sha = self._git_bytes(["hash-object", "-w", "--stdin"], data)
        self.blobs.append(sha)
        return sha

    # What GitHub accepts in a tree entry, and the type each mode goes with.
    TREE_TYPES = {
        "100644": "blob",
        "100755": "blob",
        "120000": "blob",
        "160000": "commit",
        "040000": "tree",
    }

    def create_tree(self, base_tree: str | None, entries: list[TreeEntry]) -> str:
        for e in entries:  # GitHub checks this even for a deletion (`sha` None)
            if e.mode not in self.TREE_TYPES:
                raise GitHubError(
                    f"POST git/trees failed: Must supply a valid tree.mode ({e.path})"
                )
            if e.type != self.TREE_TYPES[e.mode]:
                raise GitHubError(
                    f"POST git/trees failed: tree.type must be {self.TREE_TYPES[e.mode]}"
                )
        with tempfile.TemporaryDirectory() as tmp:
            env = {"GIT_INDEX_FILE": str(Path(tmp) / "index")}
            if base_tree:
                self._git_bytes(["read-tree", base_tree], b"", env)
            # --index-info works in a bare repo; mode 0 removes the path.
            lines = [
                f"0 {'0' * 40}\t{e.path}" if e.sha is None else f"{e.mode} {e.sha}\t{e.path}"
                for e in entries
            ]
            self._git_bytes(
                ["update-index", "--index-info"], "\n".join(lines).encode() + b"\n", env
            )
            return self._git_bytes(["write-tree"], b"", env)

    def create_commit(self, message: str, tree: str, parents: list[str]) -> CreatedCommit:
        args = ["commit-tree", tree]
        for parent in parents:
            args += ["-p", parent]
        sha = self._git_bytes(args, message.encode(), APP_AUTHOR)
        self.commit_messages.append(message)
        return CreatedCommit(sha, self.signs, "valid" if self.signs else "unsigned")

    def create_ref(self, branch: str, sha: str) -> bool:
        if self.before_ref_update:
            self.before_ref_update(branch)
        if git.ref_exists(self._bare(), f"refs/heads/{branch}"):
            return False
        git.run(["update-ref", f"refs/heads/{branch}", sha, ""], self._bare())
        self.ref_updates.append((branch, sha))
        return True

    def update_ref(self, branch: str, sha: str) -> bool:
        if self.before_ref_update:
            self.before_ref_update(branch)
        current = self._sha(branch)
        if not git.is_ancestor(self._bare(), current, sha):
            return False  # GitHub: "Update is not a fast forward" (HTTP 422)
        git.run(["update-ref", f"refs/heads/{branch}", sha, current], self._bare())
        self.ref_updates.append((branch, sha))
        return True


class FakeRepoCreator:
    """`RepoCreator` that makes bare repos under `root`, so a "GitHub repo" is a real remote."""

    def __init__(self, root: Path, login: str = "me") -> None:
        self.root = root
        self.login = login
        self.repos: dict[tuple[str, str], bool] = {}  # (owner, name) -> private
        self.created: list[str] = []

    def _bare(self, owner: str, name: str) -> Path:
        return self.root / f"{owner}-{name}.git"

    def default_owner(self) -> str:
        return self.login

    def repo_exists(self, owner: str, name: str) -> bool:
        return (owner, name) in self.repos

    def clone_url(self, owner: str, name: str) -> str:
        return str(self._bare(owner, name))

    def create_repo(self, owner: str, name: str, *, private: bool) -> str:
        self.root.mkdir(parents=True, exist_ok=True)
        git.run(["init", "-q", "--bare", "-b", "main", str(self._bare(owner, name))], self.root)
        self.repos[(owner, name)] = private
        self.created.append(f"{owner}/{name}")
        return self.clone_url(owner, name)
