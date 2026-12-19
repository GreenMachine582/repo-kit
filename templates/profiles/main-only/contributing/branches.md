## 🔀 Branches

```
feat/x ──commits──► draft PR to ${default_base} ──► ready ──► checks pass ──► merge commit ──► ${default_base}
```

- **`${default_base}`** is the one long-lived branch: the default branch and the base for every PR. It is protected:
  no direct push, no force-push, no deletion, and every required check must pass.
- Every change goes through a PR, merged with a **merge commit**.
- Branches are named `<type>/<short-description>` (`feat/folder-picker`, `docs/adoption`), using the commit types
  below. Each holds one topic and lives until its PR merges.
- One branch is one worktree: `rk wt start <branch>` creates both and sets the worktree up. When the PR has merged,
  `rk wt done <branch>` removes them.
