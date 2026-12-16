---
name: review
description: Review a task's diff hunk by hunk and record, for every hunk, whether it was verified (and how), not verified, or has a problem, so nvim colours each change in the gutter. Use for "/review", "revisa los cambios", "pinta la revisión", or as the review step of the task skill.
argument-hint: "[base ref]"
---

Review the changes of the current worktree against its base (the `base` that
`task_resume` returns; otherwise `git merge-base HEAD origin/<default branch>`),
read with git MCP `git_diff`. Code is read with codebase-memory, Read or Grep,
never through Bash.

What matters is coverage, not confidence. For each hunk decide one of:

- `ok`: you checked it and say how: a test that exercises it (name it), a
  trace of its callers with `trace_path` (or Serena's `find_referencing_symbols`),
  or the Archify before/after analysis of the task, if there is one under
  `<git-dir>/archify/review`. "Looks right" is not a check.
- `unseen`: you did not or could not verify it. No test covers it, its callers
  fan out too far to follow, or it strays from the task's plan. Say which.
- `issue`: there is a problem. Say what it is in one line.

Every hunk gets a line, so a hunk with nothing to report is never ambiguous.

Write one file per changed file at `<git-dir>/ua-review/<path>.tsv`
(`git rev-parse --git-dir`, `<path>` relative to the worktree root), replacing
it whole, one line per hunk:

```
<first line of the hunk in the new file>\t<ok|unseen|issue>\t<how it was checked, or why not, or the problem>
```

nvim paints each hunk green, amber or red in the gutter as soon as the file is
written. Walk the hunks in order while you write them: `task_open(N, <path>, <line>)`
on each, so the user follows the review live in the desk's nvim, and say one
line per hunk (its level and why) as you go. Then reply with the `issue` hunks first (file:line and the problem),
then how many are `unseen`, then how many `ok`. Nothing else.
