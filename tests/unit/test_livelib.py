"""The pure helpers behind tests/live: claims, redaction, the scenario builder, the results file."""

import subprocess
from datetime import UTC, datetime

import pytest
from fakes import PEM, RELEASE_PEM, stored_credentials
from livelib import (
    DELETED_PATH,
    EXEC_PATH,
    LINK_PATH,
    SKIP_REASON,
    LiveError,
    Results,
    Secret,
    app_jwt_claims,
    build_publish_scenario,
    configure_clone,
    find_rk,
    live_app,
    live_enabled,
    load_app_key,
    rk_env,
    ruleset_body,
)


def test_jwt_claims_are_backdated_and_capped():
    claims = app_jwt_claims("Iv1.abc", now=1_000_000)
    assert claims == {"iat": 999_940, "exp": 1_000_540, "iss": "Iv1.abc"}
    assert claims["exp"] - claims["iat"] <= 10 * 60


def test_jwt_is_rs256_with_those_claims():
    jwt = pytest.importorskip("jwt")
    rsa = pytest.importorskip("cryptography.hazmat.primitives.asymmetric.rsa")
    from cryptography.hazmat.primitives import serialization
    from livelib import make_app_jwt

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode()
    token = make_app_jwt("Iv1.abc", pem, now=1_000_000)
    public = key.public_key()
    decoded = jwt.decode(
        token.reveal(),
        public,
        algorithms=["RS256"],
        options={"verify_exp": False, "verify_iat": False},
    )
    assert decoded["iss"] == "Iv1.abc"
    assert jwt.get_unverified_header(token.reveal())["alg"] == "RS256"


def test_a_secret_never_prints():
    secret = Secret("ghs_supersecret")
    assert "supersecret" not in repr(secret) and "supersecret" not in f"{secret} {[secret]}"
    assert secret.reveal() == "ghs_supersecret"


def test_the_results_file_redacts_and_lists_each_test():
    results = Results("o/r", "rk 0.7.0", {"test_a": "PASSED"}, {"note": "token ghs_x leaked"})
    when = datetime(2026, 12, 13, tzinfo=UTC)
    text = results.render([Secret("ghs_x")], when)
    assert "ghs_x" not in text and "<redacted>" in text
    assert "| `test_a` | PASSED |" in text and "rk 0.7.0" in text
    assert results.filename(when) == "2026-12-13-o-r.md"


def test_rk_env_carries_the_token_only_when_given(monkeypatch, tmp_path):
    monkeypatch.setenv("GH_TOKEN", "inherited")
    monkeypatch.setenv("GITHUB_TOKEN", "inherited")
    bare = rk_env(None, tmp_path / "c.toml")
    assert "GH_TOKEN" not in bare and "GITHUB_TOKEN" not in bare
    assert rk_env(Secret("t"), tmp_path / "c.toml")["GH_TOKEN"] == "t"  # noqa: S105


def test_the_ruleset_requires_signatures_everywhere():
    body = ruleset_body()
    assert body["rules"] == [{"type": "required_signatures"}]
    assert body["conditions"]["ref_name"]["include"] == ["~ALL"]
    assert body["conditions"]["ref_name"]["exclude"] == ["refs/heads/test/livecheck-user-*"]


def test_a_stale_ruleset_is_seen_as_different():
    from livelib import ruleset_differs

    wanted = ruleset_body()
    assert not ruleset_differs(wanted, wanted)
    old = ruleset_body()
    old["conditions"]["ref_name"]["exclude"] = []
    assert ruleset_differs(old, wanted)


def test_the_scenario_commits_modes_nesting_and_a_deletion(tmp_path, git_env):
    repo = tmp_path / "repo"
    repo.mkdir()
    for args in (["init", "-q", "-b", "dev"],):
        subprocess.run(["git", *args], cwd=repo, check=True)
    configure_clone(repo)
    (repo / DELETED_PATH).write_text("x\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "base"], cwd=repo, check=True)

    messages = build_publish_scenario(repo)

    listing = subprocess.run(
        ["git", "ls-tree", "-r", "HEAD"], cwd=repo, capture_output=True, text=True, check=True
    ).stdout
    modes = {line.split("\t")[1]: line.split()[0] for line in listing.splitlines()}
    assert modes[EXEC_PATH] == "100755" and modes[LINK_PATH] == "120000"
    assert modes["deep/er/nested.txt"] == "100644" and DELETED_PATH not in modes
    assert len(messages) == 2
    status = subprocess.run(
        ["git", "status", "--porcelain"], cwd=repo, capture_output=True, text=True, check=True
    ).stdout
    assert status == ""


def test_the_suite_runs_only_with_an_explicit_opt_in():
    assert not live_enabled({})
    assert not live_enabled({"RK_LIVE": "0"}) and not live_enabled({"RK_LIVE": "true"})
    assert live_enabled({"RK_LIVE": "1"})
    assert SKIP_REASON == "live suite: set RK_LIVE=1"


def test_the_app_is_the_release_bot_unless_chosen():
    from repo_kit.credentials import PR_BOT, RELEASE_BOT

    assert live_app({}) is RELEASE_BOT
    assert live_app({"RK_LIVE_APP": "pr-bot"}) is PR_BOT
    with pytest.raises(LiveError, match="unknown App"):
        live_app({"RK_LIVE_APP": "nope"})


def test_the_app_loads_through_a_fake_sops_and_the_key_never_shows(tmp_path):
    from repo_kit.config import UserConfig
    from repo_kit.credentials import PR_BOT, RELEASE_BOT

    path, sops = stored_credentials(tmp_path)
    config = UserConfig(secrets_file=str(path))
    src = tmp_path / "config.toml"

    release = load_app_key(RELEASE_BOT, sops, src, config)
    assert release.client_id == "Iv23rel" and release.key.reveal() == RELEASE_PEM
    assert load_app_key(PR_BOT, sops, src, config).key.reveal() == PEM

    results = Results("o/r", "rk 0.7.0 (x)", {"t": "PASSED"}, {"app": repr(release)})
    for text in (repr(release), str(release), results.render(), SKIP_REASON):
        assert "BEGIN" not in text and "MAMCAQI" not in text and RELEASE_PEM not in text


def test_a_store_that_cant_be_read_fails_with_rks_own_message(tmp_path):
    from repo_kit.config import UserConfig
    from repo_kit.credentials import RELEASE_BOT

    path, sops = stored_credentials(tmp_path)
    sops.readable = False
    with pytest.raises(LiveError, match="no matching age key"):
        load_app_key(RELEASE_BOT, sops, tmp_path / "c.toml", UserConfig(secrets_file=str(path)))
    with pytest.raises(LiveError, match="rk secrets init"):
        load_app_key(RELEASE_BOT, sops, tmp_path / "c.toml", UserConfig())


def test_the_rk_beside_python_is_preferred(tmp_path, monkeypatch):
    import sys

    name = "rk.exe" if sys.platform == "win32" else "rk"
    fake = tmp_path / "python"
    fake.write_text("", encoding="utf-8")
    (tmp_path / name).write_text("", encoding="utf-8")
    monkeypatch.setattr(sys, "executable", str(fake))
    assert find_rk() == str(tmp_path / name)


class _Proc:
    def __init__(self, code=0, out="", err=""):
        self.returncode, self.stdout, self.stderr = code, out, err


def _fake_github(monkeypatch, *, empty):
    """ensure_repo with gh and the REST API faked: returns the calls made."""
    import livelib

    calls: list[tuple[str, str]] = []

    def gh_user(args, body=None):
        if args[:2] == ["api", "-X"] and "/commits" in args[3]:
            if empty:
                return _Proc(1, "", "gh: Git Repository is empty. (HTTP 409)")
            return _Proc(0, "[]")
        return _Proc(0)

    def gh_user_api(method, path, body=None, *, missing_ok=False):
        calls.append((method, path))
        if path.endswith("/git/ref/heads/dev"):
            return None
        if "/git/ref/heads/" in path:
            return {"object": {"sha": "abc"}}
        if path.endswith("/rulesets"):
            return [] if method == "GET" else None
        if path.endswith("/repos/o/r"):
            return {"default_branch": "main"}
        return None

    def api(method, path, token, body=None, **kw):
        calls.append((method, path))
        return 201, {}

    monkeypatch.setattr(livelib, "gh_user", gh_user)
    monkeypatch.setattr(livelib, "gh_user_api", gh_user_api)
    monkeypatch.setattr(livelib, "api", api)
    return livelib.ensure_repo("o/r", Secret("tok")), calls


def test_an_empty_scratch_repo_is_seeded_before_dev_is_made(monkeypatch):
    made, calls = _fake_github(monkeypatch, empty=True)
    assert made[0] == "seeded the empty repo with a README"
    assert calls.index(("PUT", "/repos/o/r/contents/README.md")) < calls.index(
        ("POST", "/repos/o/r/git/refs")
    )
    assert "created dev" in made


def test_a_repo_with_commits_is_not_seeded(monkeypatch):
    made, calls = _fake_github(monkeypatch, empty=False)
    assert not any(method == "PUT" for method, _ in calls)
    assert "seeded the empty repo with a README" not in made


def _labels_used():
    import re
    from pathlib import Path

    text = (Path(__file__).parents[1] / "live" / "test_live_wt_publish.py").read_text("utf-8")
    return set(re.findall(r'(?:start_branch|_prepare)\((?:live, )?"(\w+)"', text))


def test_every_branch_the_suite_makes_passes_rks_own_branch_rule():
    import fnmatch

    from livelib import LABELS, live_branch, ruleset_body

    from repo_kit.worktree import validate_branch

    assert _labels_used() == set(LABELS)
    exclude = ruleset_body()["conditions"]["ref_name"]["exclude"]
    excluded = []
    for label in LABELS:
        branch = live_branch(label, 1797578993)
        validate_branch(branch)
        if any(fnmatch.fnmatchcase(f"refs/heads/{branch}", pattern) for pattern in exclude):
            excluded.append(label)
    assert excluded == ["user"]


def test_the_user_config_the_suite_writes_is_one_rk_reads(tmp_path):
    from livelib import user_config_text

    from repo_kit.config import load_user_config

    path = tmp_path / "user-config.toml"
    path.write_text(user_config_text(tmp_path / "wt"), encoding="utf-8")
    assert load_user_config(path).worktree_root == tmp_path / "wt"


def test_leftover_branches_covers_both_prefixes(monkeypatch):
    import livelib

    seen = []

    def api(method, path, token, body=None, **kw):
        seen.append(path)
        name = "test/livecheck-app-1" if "test/livecheck-" in path else "livecheck/app-1"
        return 200, [{"ref": f"refs/heads/{name}"}]

    monkeypatch.setattr(livelib, "api", api)
    assert livelib.leftover_branches("o/r", Secret("t")) == [
        "test/livecheck-app-1",
        "livecheck/app-1",
    ]
