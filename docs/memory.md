# Memory

The same notes in every Claude session, in every repo, clone and worktree. Claude Code's own auto memory is kept
per folder (`~/.claude/projects/<folder>/memory/`), so a lesson learned in one repo, or in one clone of it, never
reaches the others, and moving a clone leaves its memory behind. repo-kit's plugin loads layered memory at the start
of each session instead, and finds the repo from `origin`, never from the path.

## Layers and roots

| Layer | Folder in a root | Loaded |
|---|---|---|
| Global | `global/*.md` | In every session |
| Repo | `repos/<owner>-<name>/*.md`, such as `repos/GreenMachine582-HomeLab/` | When the session's `origin` is that GitHub repo |

Two roots are read, both optional:

| Root | Where | Holds |
|---|---|---|
| `plugin` | `plugins/repo-kit/memory/` in this repo, shipped with the plugin | Working rules safe to publish: this repo is public |
| `local` | `~/.claude/memory/`, or `$RK_MEMORY_DIR` | Everything private: preferences, a repo's plans and decisions. It never leaves the machine |

The layout is the same as mission-control's memory layers, so one set of files can feed both.

## Order and overrides

Text is appended global first, then repo; within a layer, `plugin` before `local` and files in name order. Claude
Code then adds the repo's own `CLAUDE.md` and the clone's `CLAUDE.local.md`. Where two notes disagree, the later one
wins, and the injected rules say so.

To replace a note rather than contradict it:

- **A local file with the same name as a plugin file** replaces it, in that layer.
- **A repo-layer file can drop global notes for its repo** with `overrides` in its frontmatter:

  ```markdown
  ---
  overrides: [pr-titles]
  ---
  This repo squash-merges, so PR titles are Conventional Commits.
  ```

- **A global note can be limited to a family of repos** with `repos` in its frontmatter: patterns on the
  `owner-name` slug, case-insensitive, such as `repos: [GreenMachine582-greentechhub-*, GreenMachine582-PyFinBot]`.
  It loads only in those repos, so notes shared by several repos live in one file.

Frontmatter is read for `overrides`, `repos` and `description` (the index line) only, and isn't sent. A skill override works the same way as Claude Code's own:
plugin skills are namespaced (`repo-kit:open-pr`), and a repo can turn the plugin off in its `.claude/settings.json`.

## Budgets

SessionStart hook output is capped at 10,000 characters. The global layer may use 5,000 and the repo layer 3,600 in
full, across both roots, with the tags counted. Files are taken in name order, so name the ones that matter most to
sort first. A file that would go over, and every file after it in that layer, is **indexed** instead: one line with
its name, its frontmatter `description` and its path, so Claude can read it when it bears on the work. The index
uses what is left under the cap, then ends with "... and N more, in <folder>/".

`rk memory check` lists each layer's size and what is indexed. It fails only when the plugin's own notes go over,
since the public layer is the same for everyone; a unit test runs it over the plugin's layer. A local layer over
budget is fine.

## Commands

| Command | Does |
|---|---|
| `rk memory show [--repo owner/name] [--plugin-root DIR] [--json]` | Prints what a session here gets. The repo comes from `origin` unless `--repo` is given |
| `rk memory show --hook --plugin-root DIR` | The SessionStart hook: reads `cwd` from the hook JSON on stdin and prints plain text. It never fails a session: a problem goes to stderr and the exit code stays 0 |
| `rk memory check [--plugin-root DIR] [--no-local] [--json]` | Every layer each root has against its budget. `--no-local` checks only the plugin's |

`--plugin-root` defaults to `$CLAUDE_PLUGIN_ROOT`. Both commands only read.

## Setup on a machine

The hook comes with the plugin (`plugins/repo-kit/hooks/hooks.json`), and calls the `rk` on `PATH`, like the skills.
`plugin.json` sets no `version`, so every commit to `main` counts as an update. Turn on auto-update for the
`repo-kit` marketplace in `/plugin` → Marketplaces, or update by hand:

```bash
claude plugin marketplace update repo-kit
claude plugin update repo-kit@repo-kit
```

Then create `~/.claude/memory/global/` and `~/.claude/memory/repos/` for private notes. Leave Claude Code's auto
memory on: the two stores do different jobs (below). When a note moves into a layer, delete its copy from the
folder's auto memory, or the session loads it twice.

## Saving a lesson

There are two stores, and the injected rules end every session's memory by saying which is which:

| Store | Holds |
|---|---|
| The layers, `~/.claude/memory/` | A lesson that should reach other repos, clones or machines: `global/` for every repo, `repos/<owner>-<name>/` for this one |
| Claude Code's auto memory, `~/.claude/projects/<folder>/memory/` | Only what belongs to this one folder, such as in-flight state or local paths |

One fact per file. Claude checks the injected notes and the files that already exist, and updates the one that
covers it, so the same rule isn't saved twice under two names or in both stores. A general rule safe to publish is
proposed for `plugins/repo-kit/memory/global/` in a PR.
