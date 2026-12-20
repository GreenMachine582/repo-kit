[← Back to README](README.md)

# ✅ TODO

Open work only: a task leaves this list when it ships. Shipped work is in `CHANGELOG.md`. The sections below are
generated from [tasks.toml](tasks.toml) (`rk tasks render`, see [docs/tasks.md](docs/tasks.md)): edit that file, not
the block. Items are tagged **(you)** when only the repo owner can do them (admin rights, App installs, approvals) and
**(lead)** when a Claude session can. Future items start only when pulled forward.

<!-- >>> repo-kit: tasks -->
## 1.0: rk as the agent API, 0.6

rk becomes the machine-driven git/GitHub layer that Mission Control (MC) runs agents on. Each release has a "done when"
line; the `rk/1` envelope, error codes, exit codes and `--json` on `wt *` and `fleet list` have shipped, and 0.5
(`wt start --if-missing`, and a warning when setup leaves a dirty tree) is done: MC Phase 1 can drive
`wt start/sync/done` with no text parsing.

Done when `rk fleet doctor` is all OK from the MC container.

- [ ] **(you)** Run rk fleet doctor from the MC container: 0.6's exit test (blocked: the MC container doesn't exist yet)

## Trunk-only repos: the main-only and live profiles

For repos with one long-lived branch. `live` is for repos whose `main` is what runs, HomeLab (whose `dev` is already
gone) and homelab-cluster; `main-only` is for repos that release from it, repo-kit itself. Both are opt-in, and
dev-main stays the default. Both ship in 0.9.0, and each repo switches after that.

Done when HomeLab and homelab-cluster are on live, repo-kit is on main-only, and `rk github diff` matches on each.

- [ ] **(you)** Switch HomeLab to live (its dev is already gone)
- [ ] **(you)** Adopt homelab-cluster on live
- [ ] **(you)** Apply repo-kit's switch to main-only and delete dev

## 0.10: small fixes and pip-audit

The first release from main: small fixes found while switching to trunk-only, and pip-audit in the starters.

Done when every task below is merged and 0.10.0 is released from main with no back-merge.

- [ ] **(lead)** rk output survives a Windows console that can't encode it
- [ ] **(lead)** Prune warnings wait for every task that depends on the one they name
- [ ] **(lead)** rk wt done finishes a branch whose head is in its base, even with a PR
- [ ] **(lead)** Keep dev from being deleted by delete-on-merge via the admin bypass
- [ ] **(lead)** pip-audit in the Python starters' CI

## 🔭 Future

Registered, not planned. Each is picked up on its own, when pulled forward.

- **(lead)** use-local-gth extra: a managed scripts/use-local-gth.sh
- **(lead)** More repo starters: web app, CLI, infra
- **(lead)** Issue → task import (one-way)
- **(lead)** Key validation in rk configure
- **(lead)** Daily safety-net run of update-prs
- **(lead)** Upgrade fan-out: gth-pr-bot opens rk upgrade PRs on a release
- **(lead)** Private-branch rebase in wt sync
- **(lead)** Deterministic conflict handling
- **(lead)** AI-assisted conflict resolution
- **(lead)** zizmor also scans .github/actions
- **(lead)** More managed files as patterns repeat
- **(lead)** Opt-in code-owner review in the rulesets, with a managed CODEOWNERS
- **(lead)** Plugin PreToolUse hook backed by `rk hook pretool`: allow, ask or block
<!-- <<< repo-kit: tasks -->

## Decided (2026-11-30)

- Workers never get push credentials; MC calls `wt sync` only on the Commander's approval (goes in
  `docs/containers.md`, 0.5/0.6).
- Commit signing for agent commits: workers hold no signing key. `rk wt publish` publishes their commits through the
  GitHub API as an App, which GitHub signs, so they show Verified and pass the signed-commits rule. MC mints the App
  token. Plain unsigned commits would be blocked from merging, since a merge commit doesn't sign the PR's own commits.
- Letting MC approve PRs later is an MC policy item, outside rk (rk's bot still never merges).
