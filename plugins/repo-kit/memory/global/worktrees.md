Work in an rk worktree, never in the owner's clone: `rk wt start <type>/<desc>` from the main checkout, then
only in the printed path. When the PR merges, `rk wt done <branch>` from the main checkout; don't clean up with
raw git. When the owner must run something against an unmerged branch, give commands that `cd` into its
worktree and use that worktree's `.venv`, never `git switch` in the main checkout (rk holds the branch there).
