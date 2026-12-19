"""The three profiles as pure logic: config and its errors, layers, variables, rulesets, settings,
Apps, the stale ruleset state, and live's deploy environment in `configure` and `doctor`."""

from __future__ import annotations

from pathlib import Path

import pytest
from fakes import PEM, FakeRepoSetup

from repo_kit import doctor, files, rulesets, settings
from repo_kit.bootstrap import configure
from repo_kit.config import ConfigError, parse_repo_config
from repo_kit.credentials import PR_BOT, RELEASE_BOT, AppCredentials, apps_for, environment_branch
from repo_kit.rulesets import State

SRC = Path(".repo-kit.toml")
TEMPLATES = files.templates_root()


def config(**tables):
    return parse_repo_config({"version": "1.4.0", **tables}, SRC)


def main_only(**tables):
    return config(profile="main-only", **tables)


def live(**tables):
    return config(profile="live", **tables)


# --- config ----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("cfg", "expected"),
    [
        (config(), ("dev", "main", ("dev", "main"), True, True, False)),
        (main_only(), ("main", "main", ("main",), True, False, False)),
        (live(), ("main", "main", ("main",), False, False, True)),
    ],
    ids=["dev-main", "main-only", "live"],
)
def test_what_each_profile_decides(cfg, expected):
    got = (
        cfg.default_base,
        cfg.release_branch,
        cfg.long_lived_branches,
        cfg.releases,
        cfg.back_merges,
        cfg.strict_checks,
    )
    assert got == expected


def test_dev_main_back_merge_can_be_turned_off():
    assert not config(release={"back_merge": False}).back_merges


def test_release_enabled_is_not_a_key():
    """The profile alone decides releases, so no key can contradict it."""
    with pytest.raises(ConfigError, match="unknown key `release.enabled`"):
        main_only(release={"enabled": False})


def test_main_only_has_no_back_merge():
    with pytest.raises(ConfigError, match="`release.back_merge` doesn't apply to the main-only"):
        main_only(release={"back_merge": True})
    # Off is what it is anyway, so saying so is fine.
    assert not main_only(release={"back_merge": False}).back_merges


def test_live_takes_no_release_keys():
    with pytest.raises(ConfigError, match=r"`\[release\]` doesn't apply to the live profile"):
        live(release={"app": "gth-release-bot"})
    with pytest.raises(ConfigError, match="`tasks.release_every` doesn't apply to the live"):
        live(tasks={"release_every": 5})
    assert live(tasks={"stale_days": 30}).tasks.stale_days == 30


def test_deploy_is_live_only_and_needs_an_environment_for_secrets():
    cfg = live(deploy={"environment": "production", "secrets": ["DEPLOY_SECRET"]})
    assert (cfg.deploy.environment, cfg.deploy.secrets) == ("production", ("DEPLOY_SECRET",))
    with pytest.raises(ConfigError, match=r"`\[deploy\]` only applies to the live profile"):
        main_only(deploy={"environment": "production"})
    with pytest.raises(ConfigError, match="`deploy.secrets` needs `deploy.environment`"):
        live(deploy={"secrets": ["DEPLOY_SECRET"]})
    with pytest.raises(ConfigError, match="isn't a secret name"):
        live(deploy={"environment": "production", "secrets": ["DEPLOY SECRET"]})
    with pytest.raises(ConfigError, match="unknown key `deploy.branch`"):
        live(deploy={"environment": "production", "branch": "main"})


# --- templates -------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("cfg", "layers"),
    [
        (config(), ["common", "profiles/dev-main"]),
        (main_only(), ["common", "profiles/main-only"]),
        (live(), ["common", "profiles/live"]),
    ],
    ids=["dev-main", "main-only", "live"],
)
def test_layers(cfg, layers):
    assert files.layers_for(cfg) == layers


RELEASE_FILES = {".github/workflows/release.yml", "release-please-config.json"}


def blocks(cfg):
    by_path = {t.path: t for t in files.collect_templates(TEMPLATES, cfg)}
    return by_path, [b.name for b in by_path["CONTRIBUTING.md"].blocks]


def test_main_only_releases_with_no_back_merge():
    variables = files.template_variables(main_only(), "o", "r")
    assert (variables["default_base"], variables["release_branch"]) == ("main", "main")
    assert variables["back_merge_into"] == ""
    by_path, names = blocks(main_only())
    assert set(by_path) >= RELEASE_FILES
    assert by_path[".release-please-manifest.json"].mode == "seeded"
    assert names == ["branches", "pull-requests", "chained-prs", "releasing"]


def test_live_has_no_release_files_and_says_how_to_go_live():
    by_path, names = blocks(live())
    assert not (RELEASE_FILES | {".release-please-manifest.json"}) & set(by_path)
    assert names == ["branches", "pull-requests", "chained-prs", "going-live"]
    text = (TEMPLATES / "profiles/live/contributing/going-live.md").read_text(encoding="utf-8")
    assert "revert PR" in text
    assert "git tag -a" in text
    prs = (TEMPLATES / "profiles/live/contributing/pull-requests.md").read_text(encoding="utf-8")
    assert "changelog" not in prs.lower()
    assert "release-please" not in prs


@pytest.mark.parametrize(
    "copy",
    [
        "profiles/main-only/contributing/pull-requests.md",
        "profiles/main-only/contributing/chained-prs.md",
        "profiles/main-only/.github/workflows/release.yml",
        "profiles/main-only/release-please.json",
        "profiles/main-only/release-please-manifest.json",
        "profiles/live/contributing/chained-prs.md",
    ],
)
def test_the_shared_templates_match_dev_main(copy):
    """The trunk profiles reuse these word for word; a change to one must reach every copy."""
    original = f"profiles/dev-main/{copy.split('/', 2)[2]}"
    assert (TEMPLATES / copy).read_bytes() == (TEMPLATES / original).read_bytes()


# --- rulesets, settings, Apps ----------------------------------------------------------------


def checks_rule(ruleset):
    [rule] = [r for r in ruleset["rules"] if r["type"] == "required_status_checks"]
    return rule["parameters"]


def test_main_only_rulesets():
    built = rulesets.build(main_only())
    assert [r["name"] for r in built] == ["repo-kit: main", "repo-kit: tags"]
    # No back-merge, so the release App never bypasses main; it only creates tags.
    [main] = [r for r in built if r["name"] == "repo-kit: main"]
    assert [a["actor_type"] for a in main["bypass_actors"]] == ["RepositoryRole"]
    assert not checks_rule(main)["strict_required_status_checks_policy"]


def test_live_has_one_strict_main_and_no_tags():
    [main] = rulesets.build(live())
    assert main["name"] == "repo-kit: main"
    assert checks_rule(main)["strict_required_status_checks_policy"] is True
    assert [a["actor_type"] for a in main["bypass_actors"]] == ["RepositoryRole"]


def test_dev_main_rulesets_are_unchanged():
    built = rulesets.build(config())
    assert [r["name"] for r in built] == ["repo-kit: dev", "repo-kit: main", "repo-kit: tags"]
    assert not any(checks_rule(r)["strict_required_status_checks_policy"] for r in built[:2])


@pytest.mark.parametrize("cfg", [main_only(), live()], ids=["main-only", "live"])
def test_trunk_settings_default_to_main(cfg):
    assert settings.build(cfg)["default_branch"] == "main"


def test_apps_follow_releases():
    assert apps_for(config()) == (PR_BOT, RELEASE_BOT)
    assert apps_for(main_only()) == (PR_BOT, RELEASE_BOT)
    assert apps_for(live()) == (PR_BOT,)
    assert apps_for(live(update_prs={"enabled": False})) == ()
    assert {environment_branch(a, main_only()) for a in (PR_BOT, RELEASE_BOT)} == {"main"}
    assert environment_branch(PR_BOT, live()) == "main"


def with_ids(cfg, *extra):
    built = [{**r, "id": i} for i, r in enumerate(rulesets.build(cfg), 1)]
    return built + [{"id": 90 + i, "name": n, "target": "branch"} for i, n in enumerate(extra)]


def test_rk_s_own_unbuilt_rulesets_are_stale():
    current = with_ids(
        config(), "main: commit-style", "repo-kit dev", "repo-kit: ", "repo-kitx: dev"
    )
    result = rulesets.diff(live(), current)

    states = {r.name: r.state for r in result.rulesets}
    # live's main is strict, so dev-main's main differs from it as well.
    assert states == {
        "repo-kit: main": State.DRIFTED,
        "repo-kit: dev": State.STALE,
        "repo-kit: tags": State.STALE,
    }
    assert result.others == ("main: commit-style", "repo-kit dev", "repo-kit: ", "repo-kitx: dev")
    assert result.drift
    assert "repo-kit: dev: stale, no longer built (would be deleted)" in rulesets.render(result)


def test_a_switch_to_main_only_keeps_tags():
    states = {r.name: r.state for r in rulesets.diff(main_only(), with_ids(config())).rulesets}
    assert states == {
        "repo-kit: main": State.MATCHES,
        "repo-kit: dev": State.STALE,
        "repo-kit: tags": State.MATCHES,
    }


def test_nothing_is_stale_when_the_profile_builds_it_all():
    result = rulesets.diff(config(), with_ids(config(), "main: commit-style"))
    assert not result.drift
    assert result.others == ("main: commit-style",)


# --- live's deploy environment -----------------------------------------------------------------

DEPLOY = {"environment": "production", "secrets": ["DEPLOY_ENDPOINT_URL", "DEPLOY_SECRET"]}


def enrol(setup, cfg, dry_run=False):
    changed: list[str] = []
    said: list[str] = []
    credentials = {PR_BOT.key: AppCredentials("Iv23abc", PEM)}
    configure(setup, cfg, credentials, changed=changed, dry_run=dry_run, say=said.append)
    return changed, said


def test_configure_creates_the_deploy_environment_and_names_secrets_to_move():
    setup = FakeRepoSetup()
    setup.secrets = {"DEPLOY_SECRET": "s", "OTHER": "o"}

    changed, said = enrol(setup, live(deploy=DEPLOY), dry_run=True)
    assert "would create environment production, usable only from branch main" in said
    assert "environment production" not in setup.writes

    changed, said = enrol(setup, live(deploy=DEPLOY))

    assert setup.environments["production"] == ["main"]
    assert "created environment production, usable only from branch main" in changed
    notes = [line for line in said if line.startswith("deploy: ")]
    assert notes == [
        "deploy: DEPLOY_ENDPOINT_URL isn't in environment production: "
        "`gh secret set DEPLOY_ENDPOINT_URL --env production`",
        "deploy: DEPLOY_SECRET is a repo-level secret, which any pushed branch can read: "
        "`gh secret set DEPLOY_SECRET --env production`, then `gh secret delete DEPLOY_SECRET`",
    ]
    # rk never moves or deletes a deploy secret: it can't read the value.
    assert setup.secrets == {"DEPLOY_SECRET": "s", "OTHER": "o"}
    assert not any("gth-release-bot" in line for line in [*changed, *said])


def test_configure_restricts_an_environment_any_branch_could_use():
    setup = FakeRepoSetup()
    setup.environments["production"] = []
    changed, _ = enrol(setup, live(deploy={"environment": "production"}))
    assert "restricted environment production, usable only from branch main" in changed
    assert setup.environments["production"] == ["main"]


def test_configure_without_deploy_touches_no_other_environment():
    setup = FakeRepoSetup()
    enrol(setup, live())
    assert set(setup.environments) == {PR_BOT.environment}


def deploy_check(setup, cfg):
    return doctor.check_deploy_environment(setup, cfg)


def test_doctor_deploy_check():
    cfg = live(deploy=DEPLOY)
    assert deploy_check(FakeRepoSetup(), live()) is None

    setup = FakeRepoSetup()
    missing = deploy_check(setup, cfg)
    assert (missing.status, missing.label) == (
        doctor.Status.FAIL,
        "deploy: environment production is missing",
    )

    setup.environments["production"] = ["main", "feat/x"]
    open_to_all = deploy_check(setup, cfg)
    assert open_to_all.status is doctor.Status.FAIL
    assert "allows main, feat/x, not only branch main" in open_to_all.label

    setup.environments["production"] = ["main"]
    setup.secrets = {"DEPLOY_SECRET": "s"}
    setup.env_secrets["production"] = {"DEPLOY_ENDPOINT_URL": "u"}
    to_move = deploy_check(setup, cfg)
    assert to_move.status is doctor.Status.WARN
    assert "DEPLOY_SECRET is a repo-level secret" in to_move.detail

    setup.secrets = {}
    setup.env_secrets["production"] = {"DEPLOY_ENDPOINT_URL": "u", "DEPLOY_SECRET": "s"}
    ok = deploy_check(setup, cfg)
    assert ok.status is doctor.Status.OK
    assert ok.label.endswith("holding DEPLOY_ENDPOINT_URL, DEPLOY_SECRET")


def test_doctor_skips_the_release_bot_on_live():
    checks = doctor.check_enrolment(FakeRepoSetup(), live(), None)
    by_id = {c.id: c for c in checks}
    release = by_id[f"app-{RELEASE_BOT.name}"]
    assert release.status is doctor.Status.SKIP
    assert "the live profile cuts no releases" in release.label
