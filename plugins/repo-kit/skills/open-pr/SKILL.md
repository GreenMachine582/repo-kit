---
name: open-pr
description: >-
  Open or update a pull request for the current branch. Runs the checks, audits the diff against the rules in `[plugin].audit`, writes the title and body with `Task: <id>` (from the branch's rkTask) and `Closes #<issue>`, pushes and opens a draft PR, then marks it ready once CI is green. Use when asked to "open a PR", "raise a PR", "push this up" or "update the PR".
---

# Open or update a PR

You never merge the PR. The user does.

## 1. Preconditions

- You're on a feature branch in its own worktree, never a long-lived branch (`main`, and `dev` on dev-main).
- The work is committed, as Conventional Commits whose first line is at most 100 characters, with a body that says why.
  Check them with `rk check commits origin/<base>..HEAD`, where `<base>` is the PR's base (the profile's default base,
  `dev` or `main`, unless the branch was started with `--from`).
- End every commit message with the attribution line from the session's instructions.
- Commit with `rk commit`, never with a message on the command line. Write the message to a file in the scratchpad,
  named after the branch (`msg-feat-x.txt`), then run `rk commit --message-file <file> --path <p> ...`. It checks the
  message before staging anything, and stores it byte for byte, so `$(...)`, backticks, quotes and newlines survive
  the shell. If it refuses with `nothing_staged`, name the files with `--path`. If this rk has no `rk commit` (older
  than the release that added it), use `git commit -F <file>`.

## 2. Run the checks

Run the repo's check command (`[worktree].check` in `.repo-kit.toml`, or what CLAUDE.md lists). Don't continue until it
passes, and read its exit code directly: `cmd | tail && git commit` hides a failure behind the pipe.

## 3. Audit the diff

```bash
git diff origin/<base>...HEAD --stat
git diff origin/<base>...HEAD
```

Check the diff against each rule in `[plugin].audit` in `.repo-kit.toml` (if any) and against the hard rules in
CLAUDE.md. Fix anything that breaks one before going on. Docs change in the same PR as the behaviour they describe.
Don't touch `CHANGELOG.md` or the version: release-please owns them.

## 4. Find the task

```bash
git config --get branch.$(git branch --show-current).rkTask
```

That is the task id (empty if the branch wasn't started with `rk wt start --task`). If there is one, read it from the
task file (`rk tasks next --json` only shows the next task, so open the file named by `[tasks].file`, default
`tasks.toml`) and note its `issue`, if any.

## 5. Title and body

- Check the repo's `[checks].pr_title` rule. The default is a plain sentence, **not** a Conventional Commit, such as
  `Map sources and run resumable scans`. A repo set to `conventional` wants a Conventional Commit title.
- Follow `.github/pull_request_template.md` if the repo has one, else a Summary and a How it was verified section.
- If there is a task id, put `Task: <id>` on a line of its own in the body. If the task has an `issue`, add
  `Closes #<issue>` on its own line too.
- End the body with the PR attribution line from the session's instructions.

Write the body to a file in the scratchpad, named after the branch, and pass it with `--body-file`. Don't inline it.

## 6. Push and create or update

```bash
git push -u origin HEAD
gh pr view --json url,state            # is there a PR already?
gh pr create --draft --base <base> --title "<title>" --body-file <body.md>   # if none
gh pr edit --title "<title>" --body-file <body.md>                           # if one exists
```

To update an open PR, add commits, or run `rk wt sync` to merge in the remote branch and the PR's base. Never rebase,
amend pushed commits or force-push.

## 7. Ready and report

Wait for `gh pr checks` and read the results. Once every check is green, mark it ready with `gh pr ready`: the bot only
updates ready PRs. Give the user the PR URL, and report any failing check with its log (`gh run view <id> --log-failed`).

## Unattended

With `RK_UNATTENDED` set, nobody is there to answer. Still open the PR as a draft, and mark it ready only when every
check is green. If a check fails and the fix isn't clear, or the audit finds a break you can't fix, leave the PR as a
draft and report what failed. Never merge, force-push, or use a `wt` override.
