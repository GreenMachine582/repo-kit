"""`rk wt publish` against real GitHub: App-signed commits, the user-token and no-token cases.

Covers wt-publish-live-check. Run by the owner only (docs/testing.md#live-suite).
"""

from __future__ import annotations

import subprocess

from livelib import (
    DELETED_PATH,
    EXEC_PATH,
    LINK_PATH,
    api,
    build_publish_scenario,
    git,
    user_token,
)


def _tree_modes(live, tree_sha: str) -> dict[str, str]:
    _, doc = api("GET", f"/repos/{live.repo}/git/trees/{tree_sha}?recursive=1", live.token)
    return {entry["path"]: entry["mode"] for entry in doc["tree"]}


def _prepare(live, label: str):
    branch, wt = live.start_branch(label)
    live.move_dev_on()
    build_publish_scenario(wt)
    git(wt, "fetch", "-q", "origin")
    git(wt, "-c", "commit.gpgsign=false", "merge", "origin/dev", "--no-ff", "-q", "-m", "Merge dev")
    return branch, wt


def test_control_unsigned_push_is_rejected(live):
    branch, wt = live.start_branch("control")
    (wt / "plain.txt").write_text("plain\n", encoding="utf-8")
    git(wt, "add", "plain.txt")
    git(wt, "-c", "commit.gpgsign=false", "commit", "-q", "-m", "test: unsigned")
    out = git(wt, "push", "origin", f"HEAD:refs/heads/{branch}", check=False)
    remote = subprocess.run(
        ["git", "ls-remote", "--heads", "origin", branch], cwd=wt, capture_output=True, text=True
    ).stdout
    assert branch not in remote, "the unsigned push landed: is the rk-live-signed ruleset active?"
    assert "rejected" in out.lower() or "declined" in out.lower() or "violation" in out.lower()


def test_app_token_publishes_verified_commits(live):
    branch, wt = _prepare(live, "app")
    before = git(wt, "rev-parse", "HEAD")
    run = live.run(["wt", "publish", "--json"], wt, live.token)
    assert run.code == 0 and run.doc and run.doc["ok"], run.stderr[-600:]
    commits = run.doc["result"]["commits"]
    assert commits and all(c["verified"] for c in commits)
    live.results.notes["app token"] = f"{len(commits)} commit(s), all verified"

    head = git(wt, "rev-parse", "HEAD")
    assert head != before  # the local branch moved onto the published commits
    for c in commits:
        _, doc = api("GET", f"/repos/{live.repo}/git/commits/{c['published']}", live.token)
        assert doc["verification"]["verified"] is True, c["published"]
        assert "co-authored-by:" in doc["message"].lower()
    _, tip = api("GET", f"/repos/{live.repo}/git/commits/{head}", live.token)
    assert len(tip["parents"]) == 2, "the merge commit lost a parent"
    assert tip["tree"]["sha"] == git(wt, "rev-parse", "HEAD^{tree}")
    modes = _tree_modes(live, tip["tree"]["sha"])
    assert modes[EXEC_PATH] == "100755"
    assert modes[LINK_PATH] == "120000"
    assert DELETED_PATH not in modes


def test_user_token_publishes_unverified_with_a_warning(live):
    # `test/livecheck-user-*` is excluded from the ruleset, so this publish lands (unsigned).
    branch, wt = _prepare(live, "user")
    run = live.run(["wt", "publish", "--json"], wt, user_token())
    live.results.notes["user token exit code"] = str(run.code)
    assert run.code == 0, run.stderr[-600:]
    assert run.doc and run.doc["ok"]
    commits = run.doc["result"]["commits"]
    assert commits and all(c["verified"] is False for c in commits)
    # Under --json the warning is progress text on stderr, not a field of the envelope.
    assert "warning: GitHub didn't sign" in run.stderr
    for c in commits:
        _, doc = api("GET", f"/repos/{live.repo}/git/commits/{c['published']}", live.token)
        assert doc["verification"]["verified"] is False, c["published"]
    live.results.notes["user token"] = f"{len(commits)} commit(s) published, unverified, warned"


def test_no_token_stops_before_changing_anything(live):
    branch, wt = live.start_branch("notoken")
    (wt / "n.txt").write_text("n\n", encoding="utf-8")
    git(wt, "add", "n.txt")
    git(wt, "-c", "commit.gpgsign=false", "commit", "-q", "-m", "test: local only")
    live.move_dev_on()
    before = git(wt, "rev-parse", "HEAD")
    run = live.run(["wt", "publish", "--json"], wt, None)
    live.results.notes["no token exit code"] = str(run.code)
    assert run.code == 3, run.stderr[-400:]
    assert run.error_codes[0] == "no_token"
    assert git(wt, "rev-parse", "HEAD") == before
