## 🚢 Releasing

Release whenever `${release_branch}` is worth shipping. There's no fixed cadence, and no release branch.

1. release-please keeps **`chore(${release_branch}): release X.Y.Z`** open on `${release_branch}`, with the version
   bump and the new `CHANGELOG.md` section worked out from the commits merged since the last tag. It's opened by the
   `gth-release-bot` GitHub App, so the checks run on it.
2. Review the notes and merge it. That merge is the release approval: it tags `vX.Y.Z` and publishes the GitHub
   Release with the same notes. Merging a feature PR never releases anything by itself.

Never bump a version or edit a released `CHANGELOG.md` section by hand, and never move a `v*` tag: consumers pin
exact tags.
