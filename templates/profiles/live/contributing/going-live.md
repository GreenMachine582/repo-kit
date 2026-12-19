## 🟢 Going live

`${default_base}` is what runs, so merging a PR is the approval to deploy it. There are no managed versions, releases or
changelog: the history of `${default_base}` is the record of what went live and when.

- **Before merging:** the PR is up to date with `${default_base}` and every required check has passed on that
  head. Merge only what you're ready to have running.
- **After merging:** check that what runs is `${default_base}`'s head, whether a deploy workflow pushed it or the
  system pulls it.
- **Rolling back:** open a revert PR into `${default_base}` (`git revert -m 1 <merge commit>` on a new branch) and
  merge it like any other. Never force-push, reset or delete `${default_base}`: what runs must always be a commit on
  it.
- **Marking a known-good point** (optional, whenever you like): tag the commit by hand with an annotated tag, such as
  `git tag -a live-2026-12-19 -m "<what this point is>" <commit>`, then `git push origin live-2026-12-19`. A tag is a
  marker to compare against or revert to, never what runs. Don't move or reuse one. rk neither creates nor checks
  them.
- **Deploy secrets** live in a GitHub environment that only `${default_base}` may use, never at repo level, where a
  workflow on any pushed branch could read them.
