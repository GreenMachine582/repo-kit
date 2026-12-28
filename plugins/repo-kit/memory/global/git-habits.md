- Update a PR by adding commits and a plain `git push`; when it needs its base, merge the base in. Never rebase
  or force-push, and never ask the owner to.
- Every commit, follow-ups included, is `type(scope): subject`, so history never needs rewriting.
- release-please owns versions and released CHANGELOG sections: never bump a version or edit them by hand,
  unless the owner asks for a fix on an open release PR.
