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

## 🔴 Live suite

`tests/live/` re-runs the checks a release touches against real GitHub. Only the repo owner runs it. **Agents never run
it, and CI never collects it**: `testpaths` in `pyproject.toml` is `tests/unit` and `tests/scenarios`, and the suite
skips itself unless `RK_LIVE=1`, so a bare `pytest tests/live` decrypts nothing.

It reads one App (gth-release-bot) from the `rk secrets` store. sops decrypts it in memory with this machine's age
key, through rk's own loader, and nothing is written to disk. The key is never printed. The App token goes only in the
`Authorization` header and in the `GH_TOKEN` of the `rk` subprocess, never in a command line.

### What keeps secrets out

- **Opt-in, and never for agents.** It runs only with `RK_LIVE=1`. If `CLAUDECODE` (set in Claude Code's shells) or
  `RK_UNATTENDED` is set too, it skips before anything is decrypted. This is a guard rail, not a lock. The real
  boundary is the age key: whoever can run code as you on this machine can already decrypt the store, so the suite
  adds no access. It only makes running it by accident hard.
- **Nothing prints.** Keys and tokens live in `Secret` objects whose `repr` and `str` say nothing. Every secret value
  is registered, so each test report and its captured output are scrubbed of it. Tracebacks are short: pytest's long
  form prints each frame's arguments, and a library frame (pyjwt, `subprocess`, `http.client`) can hold the plain key
  or `GH_TOKEN`. A bad key, a network error or an `rk` that won't start becomes a `LiveError` with a redacted message
  and no chained traceback.
- **A narrow token.** The installation token covers the scratch repo only, with `contents: write` and
  `pull_requests: read`. It can't reach the other repos the App is installed on, and it expires within the hour.
- **Scratch repos only.** `RK_LIVE_REPO` must be `owner/<name>-scratch`. The suite adds a ruleset that requires
  signatures on every branch, and deletes its branches, so it refuses any other repo.
- **Nothing on disk.** The temp user config holds only `worktree_root`. The results file holds fixed text and counts.

### Setup (once)

1. `rk secrets show` lists gth-release-bot with its key present. If not, store it with `rk secrets set-app release-bot`
   ([github-app.md](github-app.md)).
2. `sops` is on `PATH`.
3. `gh auth login`, then `gh auth setup-git` (git needs it to push over https).
4. Install gth-release-bot on `GreenMachine582/rk-scratch`. The suite creates that private repo if it is missing, with
   your own `gh` login, seeds it with a signed README if it has no commits, then adds a `dev` branch and the `rk-live-signed` ruleset. If the App isn't installed, the run
   fails with "install gth-release-bot on <repo>". Setup is idempotent, and it updates a ruleset an older run made.

The ruleset requires signatures on every branch except `test/livecheck-user-*`. That one branch shows that publishing with
a plain user token works and warns. Every other branch proves signing is enforced.

### Run

From the repo root, in PowerShell:

```powershell
uv pip install --python .venv\Scripts\python.exe -e ".[dev,live]"
$env:RK_LIVE = "1"
.venv\Scripts\python.exe -m pytest tests\live -n0
Remove-Item Env:RK_LIVE
```

On Linux or macOS:

```bash
uv pip install --python .venv/bin/python -e ".[dev,live]"
RK_LIVE=1 .venv/bin/python -m pytest tests/live -n0
```

- `-n0` is required: one process writes the results file.
- The `rk` under test is the one next to that Python (`.venv\Scripts\rk.exe`), else the first on `PATH`. The results
  record its path and version.
- Each run writes `.live-results\<date>-<repo>.md` (git-ignored): each test's result, the rk version, the repo and
  the user-token exit code. It holds no secrets.
- Each run deletes its `test/livecheck-*` branches and worktrees.
- Run it in your own terminal, not in a shell Claude Code started: there `CLAUDECODE` is set and it skips.
- Optional: `RK_LIVE_REPO=owner/<name>-scratch` (default `GreenMachine582/rk-scratch`), and `RK_LIVE_APP=pr-bot` to use
  gth-pr-bot instead of gth-release-bot.

### Which change calls for which run

| Check | Run it when a change touches |
|---|---|
| `test_live_wt_publish.py`: an unsigned push is rejected; an App token publishes Verified commits (executable, nested file, symlink, deletion, a two-parent merge, the same tree, `Co-authored-by`); a user token publishes unverified with a warning; no token exits 3 with `no_token` and moves nothing | `publish.py`, `rk wt publish`, the `GitHub` tree or commit calls, or the signed-commit rulesets |

### Last run

2026-12-18, on `GreenMachine582/rk-scratch`, with rk 0.7.0 from the live-suite hardening branch (after #124's
deletion-mode fix). All four tests in `test_live_wt_publish.py` passed:

- An unsigned push was rejected.
- An App token scoped to the repo (`contents: write`, `pull_requests: read`) published 3 commits, all Verified.
- A user token published 3 commits, unverified, with the warning and exit 0.
- With no token, publish exited 3.

This closes the live check of `rk wt publish` for 0.8.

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
on release-please's release PRs and after each merge to `main`: on a feature PR its job is skipped, which counts as
passing, and the full suite on a Windows machine before each commit stands in for it. Third-party actions are
pinned to a full commit SHA, and Dependabot moves the pins.
