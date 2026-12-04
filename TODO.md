[← Back to README](README.md)

# ✅ TODO

Open work only: a task leaves this list when it ships. Shipped work is in `CHANGELOG.md`. The sections below are
generated from [tasks.toml](tasks.toml) (`rk tasks render`, see [docs/tasks.md](docs/tasks.md)): edit that file, not
the block. Items are tagged **(you)** when only the repo owner can do them (admin rights, App installs, approvals) and
**(lead)** when a Claude session can. The 1.0 track runs alongside Phases 2-4. Future items start only after Phase 4,
unless pulled forward.

<!-- >>> repo-kit: tasks -->
## Next: upkeep

Small fixes that unblock day-to-day work, then a release. The release task is yours and depends on the tasks it ships,
so `rk tasks next` reaches it exactly when they're done (docs/tasks.md#lifecycle).

Done when Dependabot PRs pass on their own, the task file can't be committed out of sync, and a release has shipped.

- [ ] **(lead)** Dependabot PRs pass pr-title and skip CI they don't need #91
- [ ] **(lead)** A local hook refuses committing tasks.toml with TODO.md out of sync
- [ ] **(you)** Release: repo starters, task staleness, Dependabot and render hook
- [ ] **(lead)** release_due: warn when enough has merged since the last tag

## Phase 2, pilot on photo-ledger (`main` only → `dev-main`, pinned to 0.4.0)

Steps are in [docs/adoption.md](docs/adoption.md#photo-ledger). On 2026-11-17 and 2026-11-18 these passed:
- adoption, the branch model and worktrees;
- PR updates and `wt done`;
- the managed-files and title checks (pilot PRs photo-ledger#38–#46);
- the first release, v0.9.1 (photo-ledger#47, #48): `pr-title` passed on the release PR, it was tagged by
  gth-release-bot, and the back-merge reached `dev`, verified;
- live checks 1, 4, 5 and 6;
- the upgrade to 0.4.0: `rk upgrade` gave one clean PR (photo-ledger#49) that pinned the callers by commit, and
  `rk github apply` brought back signed commits on `dev` and `main`.

v0.9.0 had to be published by hand first
([docs/adoption.md](docs/adoption.md#a-release-pr-merged-but-never-published)). The live checks are in
[docs/testing.md](docs/testing.md#-live-checks-in-the-pilot).

Done when every check below holds.

- [ ] **(lead)** Live checks 2 and 3 at the next photo-ledger release

## Phase 4: remaining repos

Done when each has had one `bootstrap`.

- [ ] **(you)** Bootstrap PyFinBot, with extra_files for src/pyfinbot/version.py
- [ ] **(you)** Bootstrap any other repo still carrying its own copies

## 1.0: rk as the agent API, 0.6

rk becomes the machine-driven git/GitHub layer that Mission Control (MC) runs agents on. Each release has a "done when"
line; the `rk/1` envelope, error codes, exit codes and `--json` on `wt *` and `fleet list` have shipped, and 0.5
(`wt start --if-missing`, and a warning when setup leaves a dirty tree) is done: MC Phase 1 can drive
`wt start/sync/done` with no text parsing. The 1.0 track runs alongside Phases 2-4.

Done when `rk fleet doctor` is all OK from the MC container.

- [ ] **(lead)** Phase 2 finished
- [ ] **(you)** Run rk fleet doctor from the MC container: 0.6's exit test (blocked: the MC container doesn't exist yet)
- [ ] **(lead)** docs/containers.md: the MC image must install the repo-kit plugin

## 1.0: rk as the agent API, 0.7

Done when every command MC calls has `--json` on the envelope.

- [ ] **(lead)** Plugin next-task and open-pr skills, with a [plugin] table
- [ ] **(lead)** doctor warns when the repo-kit plugin is enabled but not installed
- [ ] **(lead)** A wt publish spike through the Git Data API
- [ ] **(lead)** rk wt publish: re-create local commits through the Git Data API
- [ ] **(lead)** --json on the remaining commands; doctor and status on the envelope

## Repo creation: `rk new` and adopt

Moved from Mission Control (mission-control#18): creating and adopting repos belongs here, next to `rk bootstrap`, so
MC's factory works through repos that come ready. The starters and their renderer are already here
([docs/starters.md](docs/starters.md)).

Done when `rk new` makes a bootstrapped repo from a starter, with a first `tasks.toml`.

- [ ] **(lead)** rk install seeds a first tasks.toml and the TODO.md block
- [ ] **(lead)** rk new: a new GitHub repo from a starter, bootstrapped
- [ ] **(lead)** CI runs each starter's own checks on release PRs

## 1.0: rk as the agent API, 1.0

Done when the API is frozen and MC's own repos are managed by rk.

- [ ] **(lead)** Deprecation policy, and docs/api.md frozen
- [ ] **(lead)** architecture.md section: Consumers: Mission Control
- [ ] **(lead)** Coverage floor, and a no-shell-string test
- [ ] **(lead)** zizmor in consumers (moved from Future)
- [ ] **(lead)** Phase 4 finished
- [ ] **(you)** Bootstrap mission-control and claude-handoff, in [fleet.repos]

## 🔭 Future

Registered, not planned. Each is picked up on its own, after Phase 4, unless pulled forward.

- **(lead)** use-local-gth extra: a managed scripts/use-local-gth.sh
- **(lead)** More repo starters: web app, CLI, infra
- **(lead)** Issue → task import (one-way)
- **(lead)** Key validation in rk configure
- **(lead)** main-only profile, for a trunk-only flow
- **(lead)** Daily safety-net run of update-prs
- **(lead)** Upgrade fan-out: gth-pr-bot opens rk upgrade PRs on a release
- **(lead)** Private-branch rebase in wt sync
- **(lead)** Deterministic conflict handling
- **(lead)** AI-assisted conflict resolution
- **(lead)** More managed files as patterns repeat
<!-- <<< repo-kit: tasks -->

## Decided (2026-11-30)

- Workers never get push credentials; MC calls `wt sync` only on the Commander's approval (goes in
  `docs/containers.md`, 0.5/0.6).
- Commit signing for agent commits: workers hold no signing key. `rk wt publish` publishes their commits through the
  GitHub API as an App, which GitHub signs, so they show Verified and pass the signed-commits rule. MC mints the App
  token. Plain unsigned commits would be blocked from merging, since a merge commit doesn't sign the PR's own commits.
- Letting MC approve PRs later is an MC policy item, outside rk (rk's bot still never merges).
