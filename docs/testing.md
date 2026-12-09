[← Back to README](../README.md)

# 🧪 Testing

Tests only ever touch `tmp_path`: never a real repo, never GitHub.

The suite runs in parallel across every core (pytest-xdist, `-n auto` in `pyproject.toml`), because scenario tests
spend most of their time waiting on git, and starting git is slow on Windows. Each test process builds the bare
origin once and copies it per test. Pass `-n0` to run in one process when debugging.

## Unit (`tests/unit/`)

- Config parsing, including unknown keys
- Worktree slug and hash
- PR ordering and skip rules
- Commit and title rules: a table of valid and invalid examples, including GitHub's merge-commit formats
- Ruleset and settings builders: a snapshot per profile
- `string.Template` rendering
- Version pin parsing and rewrite
- The CLI command tree

## Git scenarios (`tests/scenarios/`)

pytest against a bare origin and clones, with a fake PR store behind the `github.py` interface.

| # | Scenario | Expected |
|---|---|---|
| 1 | Clean base merge | One merge commit pushed |
| 2 | Conflicting base merge | No update; label; one comment |
| 3 | Re-run on an updated PR | No-op |
| 4 | Two PRs sharing a base | Both updated |
| 5 | Chain of three | Parents before children; one run against the fake, which merges at once (on GitHub, up to one run per link) |
| 6 | Base retargeted after parent merges | Reconciled against the new base |
| 7 | Head moves between check and update | Refused, recorded, nothing lost |
| 8 | Bot-updated branch, local session diverged | `wt sync` merges both and pushes |
| 9 | Draft, fork, `wip`, release-please and `dev` → `main` PRs | Skipped with the right reason |
| 10 | A run that fails part-way | The other PRs still update; next run clean |
| 11 | `wt done` on each unsafe state | Refuses with the matching message |
| 12 | Colliding branch slugs | Distinct paths |

## File sync scenarios

| # | Scenario | Expected |
|---|---|---|
| 13 | Fresh `install`, including a repo with only `main` | Expected file set; lock written; `dev` created; PRs retargeted only after confirmation |
| 14 | `sync` twice | Second run changes nothing |
| 15 | Managed file edited by hand | `sync` refuses with diff; `--check` fails |
| 16 | Block edited outside the markers | Consumer's text kept |
| 17 | Seeded file changed | Never overwritten |
| 18 | `upgrade` across a release that adds a template | Added; lock updated. Renames and removals are a Future item |
| 19 | `sync` in a repo that already has a managed file | Taken over if it matches the render; otherwise refused with the diff. `--adopt` offers the diff and takes the file over after a yes |
| 20 | `doctor` after `bootstrap`, then after each kind of breakage | All OK (or SKIP for Phase 1D) after bootstrap; each break is one FAIL or WARN naming the fix; nothing written |

## 🔴 Live checks in the pilot

Once, against real GitHub, in Phase 2:

1. The `pr-checks` check names match the generated ruleset.
2. A bot merge commit passes `commits` and adds nothing to the changelog.
3. A merged chain gives no duplicate changelog lines.
4. `dev` → `main` produces the intended release and back-merge.
5. `github diff` is empty right after `github apply`.
6. A workflow pushed on a feature branch that names `gth-pr-bot` or `gth-release-bot` is refused by the environment,
   and one that reads either key without naming it gets an empty string.

All six hold. Checks 1 and 4–6 passed in photo-ledger on 2026-11-17 and 2026-11-18. Checks 2 and 3 were confirmed
at repo-kit's own v0.7.0 release (2026-12-05), which uses the same release-please setup and reusable workflows:
`gth-pr-bot` pushed nine `Merge branch 'dev' into …` commits into PR branches, all passing `pr-checks / commits`, and
the chains #100 → #103 and #101 → #105 merged. The 0.7.0 changelog has no merge lines and no duplicates.

## CI

ruff (lint and format), mypy (strict, on `src/`), `actionlint`, `zizmor` (a security audit of the workflows, run by `pr-checks / zizmor`) and
`claude plugin validate`. Worktree and sync scenarios run on Linux for every PR. Windows, the slow runner, runs them
on release PRs into `main` and after each merge to `dev`: on a PR into `dev` its job is skipped, which counts as
passing, and the full suite on a Windows machine before each commit stands in for it. Third-party actions are
pinned to a full commit SHA, and Dependabot moves the pins.
