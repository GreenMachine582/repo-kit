## 📬 Pull requests

- A PR is one topic, made of related commits. Code and the docs that describe it go in the same PR.
- Open it as a **draft**, and mark it ready when it's done. Only ready PRs are kept current by the PR bot, which
  merges the base in when it moves. Add the `wip` label to a ready PR under rework.
- Update an open PR by adding commits, or by merging its base in with `rk wt sync`. Never rebase or force-push:
  others may have the branch, or have chained a PR on it.

### Commits

PRs are merged with a merge commit, so every commit lands on `${default_base}` as written, and its history is the
record of what went live. **Every commit** must be a [Conventional Commit](https://www.conventionalcommits.org), with
a first line of at most ${commit_header_max} characters and a body that explains why. Merge commits are skipped by
the `commits` check. `rk install --hooks` runs the same check on each commit, before it's made.

| Type | For |
|---|---|
| `feat` | New behaviour |
| `fix` | Something that was broken |
| `perf` | Faster or lighter, same behaviour |
| `build` | Tooling and dependencies |
| `docs` | Documentation only |
| `refactor` | Restructuring with the same behaviour |
| `test` | Tests only |
| `ci` | GitHub Actions workflows |
| `chore` | Housekeeping that changes no behaviour |
| `style` | Formatting only |
| `revert` | Undoing an earlier commit |

A breaking change is `feat!:` (or any type with `!`), plus a `BREAKING CHANGE:` footer in that commit's body
explaining what to change.

### PR titles

${pr_title_rule}
