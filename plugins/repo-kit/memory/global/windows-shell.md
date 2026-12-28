On the owner's Windows machine:
- Text with backslashes (`\n`, `\\`, escapes) goes through the Edit or Write tool. Inline `python - <<'EOF'`
  scripts in the Bash tool mangle them, even with a quoted heredoc. Check a file's line endings (CRLF) before
  matching text in it from a script.
- Commit messages and PR bodies go to a file in the session scratchpad, then `git commit -F` and
  `gh pr create/edit --body-file`. PowerShell 5.1 splits quoted multi-line arguments.
- Parallel sessions share `%TEMP%`: helper scripts go in the session scratchpad, never under a generic name.
- Commits are SSH-signed by Windows git. `%G?` shows `N` because no allowed-signers file is set; GitHub still
  verifies. WSL can't sign: commit and push from Windows.
