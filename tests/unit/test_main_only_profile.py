"""The main-only profile's config, layers, variables, rulesets, settings and Apps, and the stale
ruleset state, as pure logic."""

from __future__ import annotations

from pathlib import Path

import pytest

from repo_kit import files, rulesets, settings
from repo_kit.config import ConfigError, parse_repo_config
from repo_kit.credentials import PR_BOT, RELEASE_BOT, apps_for, environment_branch
from repo_kit.rulesets import State

SRC = Path(".repo-kit.toml")
TEMPLATES = files.templates_root()


def config(**tables):
    return parse_repo_config({"version": "1.4.0", **tables}, SRC)


def main_only(releases: bool | None = None):
    data: dict = {"profile": "main-only"}
    if releases is not None:
        data["release"] = {"enabled": releases}
    return config(**data)


def test_main_only_is_one_trunk_with_releases_off():
    cfg = main_only()
    assert (cfg.default_base, cfg.release_branch, cfg.long_lived_branches) == (
        "main",
        "main",
        ("main",),
    )
    assert (cfg.releases, cfg.back_merges) == (False, False)
    assert main_only(True).releases
    assert not main_only(True).back_merges


def test_dev_main_is_unchanged():
    cfg = config()
    assert (cfg.profile, cfg.default_base, cfg.releases, cfg.back_merges) == (
        "dev-main",
        "dev",
        True,
        True,
    )
    assert not config(release={"back_merge": False}).back_merges


def test_dev_main_can_t_turn_releases_off():
    with pytest.raises(ConfigError, match=r"doesn't fit the dev-main profile.*main-only"):
        config(release={"enabled": False})


def test_main_only_has_no_back_merge():
    with pytest.raises(ConfigError, match="`release.back_merge` doesn't apply to the main-only"):
        config(profile="main-only", release={"enabled": True, "back_merge": True})
    # Off is what it is anyway, so saying so is fine.
    assert not config(profile="main-only", release={"back_merge": False}).back_merges


def test_release_enabled_must_be_a_bool():
    with pytest.raises(ConfigError, match="`release.enabled` must be"):
        config(profile="main-only", release={"enabled": "yes"})


@pytest.mark.parametrize(
    ("cfg", "layers"),
    [
        (config(), ["common", "profiles/dev-main"]),
        (main_only(), ["common", "profiles/main-only"]),
        (main_only(True), ["common", "profiles/main-only", "extras/release"]),
    ],
    ids=["dev-main", "main-only", "main-only-releases"],
)
def test_layers(cfg, layers):
    assert files.layers_for(cfg) == layers


def test_main_only_templates_and_variables():
    variables = files.template_variables(main_only(True), "o", "r")
    assert (variables["default_base"], variables["release_branch"]) == ("main", "main")
    assert variables["back_merge_into"] == ""

    plain = {t.path: t for t in files.collect_templates(TEMPLATES, main_only())}
    assert not set(plain) & {".github/workflows/release.yml", "release-please-config.json"}
    assert [b.name for b in plain["CONTRIBUTING.md"].blocks] == [
        "branches",
        "pull-requests",
        "chained-prs",
    ]
    released = {t.path: t for t in files.collect_templates(TEMPLATES, main_only(True))}
    assert released[".github/workflows/release.yml"].layer == "extras/release"
    assert released[".release-please-manifest.json"].mode == "seeded"
    assert [b.name for b in released["CONTRIBUTING.md"].blocks][-1] == "releasing"


@pytest.mark.parametrize(
    "copy",
    [
        "profiles/main-only/contributing/pull-requests.md",
        "profiles/main-only/contributing/chained-prs.md",
        "extras/release/.github/workflows/release.yml",
        "extras/release/release-please.json",
        "extras/release/release-please-manifest.json",
    ],
)
def test_the_shared_templates_match_dev_main(copy):
    """main-only reuses these word for word; a change to one must reach both."""
    original = f"profiles/dev-main/{copy.split('/', 2)[2]}"
    assert (TEMPLATES / copy).read_bytes() == (TEMPLATES / original).read_bytes()


def test_main_only_rulesets():
    names = [r["name"] for r in rulesets.build(main_only())]
    assert names == ["repo-kit: main"]
    built = rulesets.build(main_only(True))
    assert [r["name"] for r in built] == ["repo-kit: main", "repo-kit: tags"]
    # No back-merge, so the release App never bypasses main; it only creates tags.
    [main] = [r for r in built if r["name"] == "repo-kit: main"]
    assert [a["actor_type"] for a in main["bypass_actors"]] == ["RepositoryRole"]


def test_dev_main_rulesets_are_unchanged():
    names = [r["name"] for r in rulesets.build(config())]
    assert names == ["repo-kit: dev", "repo-kit: main", "repo-kit: tags"]


def test_main_only_settings_default_to_main():
    assert settings.build(main_only())["default_branch"] == "main"


def test_apps_follow_releases():
    assert apps_for(main_only()) == (PR_BOT,)
    assert apps_for(main_only(True)) == (PR_BOT, RELEASE_BOT)
    assert apps_for(config()) == (PR_BOT, RELEASE_BOT)
    assert apps_for(config(profile="main-only", update_prs={"enabled": False})) == ()
    assert {environment_branch(a, main_only(True)) for a in (PR_BOT, RELEASE_BOT)} == {"main"}


def _live(cfg, *extra):
    built = [{**r, "id": i} for i, r in enumerate(rulesets.build(cfg), 1)]
    return built + [{"id": 90 + i, "name": n, "target": "branch"} for i, n in enumerate(extra)]


def test_rk_s_own_unbuilt_rulesets_are_stale():
    live = _live(config(), "main: commit-style", "repo-kit dev", "repo-kit: ", "repo-kitx: dev")
    result = rulesets.diff(main_only(), live)

    states = {r.name: r.state for r in result.rulesets}
    assert states == {
        "repo-kit: main": State.MATCHES,
        "repo-kit: dev": State.STALE,
        "repo-kit: tags": State.STALE,
    }
    assert result.others == ("main: commit-style", "repo-kit dev", "repo-kit: ", "repo-kitx: dev")
    assert result.drift
    assert "repo-kit: dev: stale, no longer built (would be deleted)" in rulesets.render(result)


def test_nothing_is_stale_when_the_profile_builds_it_all():
    result = rulesets.diff(config(), _live(config(), "main: commit-style"))
    assert not result.drift
    assert result.others == ("main: commit-style",)
