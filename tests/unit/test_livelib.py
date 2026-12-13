"""The pure helpers behind tests/live: claims, redaction, the scenario builder, the results file."""

import subprocess
from datetime import UTC, datetime

import pytest
from livelib import (
    DELETED_PATH,
    EXEC_PATH,
    LINK_PATH,
    Results,
    Secret,
    app_jwt_claims,
    build_publish_scenario,
    configure_clone,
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
    assert body["conditions"]["ref_name"]["exclude"] == ["refs/heads/livecheck/user-*"]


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
