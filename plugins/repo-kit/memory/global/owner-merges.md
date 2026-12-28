The owner merges every PR and cuts every release. Never merge, approve, or open a release PR. Stop at "PR open,
checks green": open it as a draft while working, then `gh pr ready <n>` once local checks pass and CI is green,
and hand over. A background agent ("bot") gets its own rk worktree and one PR, and never merges either.
