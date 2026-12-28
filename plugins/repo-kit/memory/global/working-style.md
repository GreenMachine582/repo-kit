- Plan agent work in batches to save credits. Give a subagent with a detailed brief a cheaper model (`sonnet`,
  or `haiku` for read-only lookups); keep the top model for open-ended design.
- After a review, register the findings as tasks and let the owner take one PR at a time.
- Reproduce a reported behaviour in the real app before planning a fix for it.
- When the owner states a clear preference, update the docs that conflict with it; don't just flag them.
- When the owner doubts a network or security design, make the change locally (no commit, no PR) and explain
  its security in detail first.
