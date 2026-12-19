## 🔀 Branches

```
feat/x ──commits──► draft PR to ${default_base} ──► ready ──► up to date, checks pass ──► merge commit ──► ${default_base} (live)
```

- **`${default_base}`** is what runs. It is the one long-lived branch: the default branch and the base for every PR.
  It is protected: no direct push, no force-push, no deletion, and every required check must pass.
- A PR must be **up to date with `${default_base}`** before it merges, so what goes live was tested against what is
  live. The PR bot keeps ready PRs current by merging `${default_base}` in when it moves; `rk wt sync` does the same
  by hand.
- Every change goes through a PR, merged with a **merge commit**.
- Branches are named `<type>/<short-description>` (`feat/backup-job`, `fix/dns-timeout`), using the commit types
  below. Each holds one topic and lives until its PR merges.
- One branch is one worktree: `rk wt start <branch>` creates both and sets the worktree up. When the PR has merged,
  `rk wt done <branch>` removes them.
