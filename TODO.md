[← Back to README](README.md)

# ✅ TODO

Open work only: remove an item when it ships. Shipped work is in `CHANGELOG.md`. Items are tagged **(you)** when
only the repo owner can do them (admin rights, App installs, approvals) and **(lead)** when a Claude session can.
The 1.0 track (below) runs alongside Phases 2-4. Future items start only after Phase 4, unless pulled forward.

## Next: Phase 2, pilot on photo-ledger (`main` only → `dev-main`, pinned to 0.4.0)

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
([docs/adoption.md](docs/adoption.md#a-release-pr-merged-but-never-published)). Done when every check below holds:

- **Changelog** ([docs/testing.md](docs/testing.md#-live-checks-in-the-pilot))
  - [ ] **(lead)** Live checks 2 and 3, at the next photo-ledger release, from real PRs: a merged PR that update-prs
    updated adds no changelog line for the bot's merge, and a merged chain gives no duplicates
- **Worktrees**
  - [ ] **(you)** Claude starts directly in one

## Phase 3: GTH repos (`dev-main`, migrating)

Done when `doctor` is all-OK in each, one release is cut per repo through the new `release.yml`, and a FastAPI
worktree links a Core worktree.

The steps are in [docs/adoption.md](docs/adoption.md#gth-repos). By 2026-11-19 all three were adopted, with
`configure` and `github apply` run and the old files deleted: core (core#98, #99), fastapi (#114, #115) and ui
(#153, #154).

- [ ] **(lead)** One release of each through the new `release.yml`, after checking for an unpublished release PR
- [ ] **(lead)** Add each to `[fleet.repos]`; `rk fleet doctor` is all-OK
- [ ] **(lead)** A FastAPI worktree links a Core worktree (`GTH_CORE_PATH`)

## Phase 4: remaining repos

Done when each has had one `bootstrap`.

- [ ] **(you + lead)** PyFinBot, with `[project].extra_files` for `src/pyfinbot/version.py`
- [ ] **(you + lead)** Any other repo still carrying its own copies

## 1.0: rk as the agent API

rk becomes the machine-driven git/GitHub layer that Mission Control (MC) runs agents on. Each release has a "done when"
line; the `rk/1` envelope, error codes, exit codes and `--json` on `wt *` and `fleet list` have shipped.

### 0.5
Done when MC Phase 1 can drive `wt start/sync/done` with no text parsing.
- [ ] **(lead)** Per-repo write lock in `<git-common-dir>/rk.lock`
- [ ] **(lead)** `RK_UNATTENDED` / `--unattended`: rejects the three `wt done` overrides (hard rule 7, in code)
- [ ] **(lead)** `wt start --if-missing`
- [ ] **(lead)** Setup leaves a clean tree (warn otherwise)

### 0.6
Done when `rk fleet doctor` is all OK from the MC container.
- [ ] **(lead)** Linux CI on every PR (both OSes required before 1.0)
- [ ] **(lead)** Container paths for `worktree_root` and the synced-folder refusal
- [ ] **(lead)** `REPO_KIT_CONFIG` and `docs/containers.md`
- [ ] **(lead)** Phases 2 and 3 finished

### 0.7
Done when every command MC calls has `--json` on the envelope.
- [ ] **(lead)** Plugin `next-task` and `open-pr`, with a `[plugin]` table; each skill states its unattended behaviour
  (moved from Future)
- [ ] **(lead)** `next-task` reads a structured TOML task file validated by rk (stdlib `tomllib`, unknown keys are
  errors), not `TODO.md` prose: define the format and the `rk` validation
- [ ] **(lead)** `--json` on `sync --check`, `github diff`, `branches prune`, `check *` and `fleet doctor|sync|upgrade`;
  move `doctor` and `status` onto the envelope

### 1.0
Done when the API is frozen and MC's own repos are managed by rk.
- [ ] **(lead)** Deprecation policy, and `docs/api.md` frozen
- [ ] **(lead)** `architecture.md` section "Consumers: Mission Control"
- [ ] **(lead)** Coverage floor, and a no-shell-string test
- [ ] **(lead)** zizmor in consumers (moved from Future)
- [ ] **(lead)** Phase 4 finished
- [ ] **(you + lead)** mission-control and claude-handoff bootstrapped and in `[fleet.repos]`

### Decided (2026-11-30)
- Workers never get push credentials; MC calls `wt sync` only on the Commander's approval (goes in
  `docs/containers.md`, 0.5/0.6).
- **(you) Still open: commit signing for agent commits.** Recommendation: workers hold no signing key; commits are
  published through a GitHub App via the API, which GitHub signs, so they show Verified and pass the signed-commits
  rule. Plain unsigned commits would be blocked from merging, since a merge commit doesn't sign the PR's own commits.
  Letting MC approve PRs later is an MC policy item, outside rk (rk's bot still never merges).

## 🔭 Future

Registered, not planned. Each is picked up on its own, after Phase 4.

- **`use-local-gth` extra:** a managed `scripts/use-local-gth.sh` for GTH consumers, enabled by
  `[extras].use_local_gth`. Until then each GTH repo keeps its own copy.
- **Key validation in `rk configure`:** confirm the key and installation before storing, if a stdlib-only way to sign
  the App's JWT turns up.
- **`main-only` profile**, if a repo ever needs a trunk-only flow: ruleset builder and templates without `dev` or
  back-merge.
- **Daily safety-net run** of `update-prs`, if missed events ever show up in practice.
- **Upgrade fan-out:** on a repo-kit release, `gth-pr-bot` opens an `rk upgrade` PR in every adopting repo. Until
  then, `rk fleet upgrade --apply` does it by hand.
- **Private-branch rebase** in `wt sync`: rebase only branches nothing depends on.
- **Deterministic conflict handling:** `rerere`, lockfile regeneration, per-path rules.
- **AI-assisted conflict resolution:** a local Haiku-class agent first; in CI only as resolve (no GitHub credentials)
  → verify (no secrets) → publish (App token), in `suggest` mode.
- **More managed files** as patterns repeat: `ruff`/pytest config blocks, PR template, issue templates, `CODEOWNERS`,
  `SECURITY.md`.
