---
name: pr-review
description: Review someone else's pull request on the desk, hunk by hunk in the live nvim, and leave the draft as a pending GitHub review that only the user sees. Use for "/pr-review <PR url or owner/repo#N>", "revisa el PR …", or when a review card is opened on the desk.
argument-hint: "<PR url | owner/repo#N>"
---

# /pr-review <PR>

Nothing leaves without the user's explicit OK: the review stays **pending**
(only the user sees it in GitHub) until they say «sí, envíala».

## 1. Set up (no questions)

1. GitHub MCP `pull_request_read`: the PR, its diff, its files and its
   comments. The linked issue too, if the body names one.
2. Code repo = the PR's repo under the workspace (`repos`). Worktree:
   `task_start(<PR number>, "review/<PR number>", <PR title>, repo=…)`, then in
   that worktree check out the PR head with git MCP (`git fetch origin
   pull/<N>/head` and a checkout of `FETCH_HEAD`; with no git MCP, the one
   Bash line `git -C <worktree> fetch -q origin pull/<N>/head && git -C <worktree> checkout -q FETCH_HEAD`).
   The desk shows that worktree's nvim beside this conversation.
3. Before/after: `archify code-analysis prepare <worktree> --base <merge-base, 40 chars> --head <head, 40 chars> --language <py|ts|…> --out <git-dir>/archify/review`
   in the background; when done, `show(<…>/analysis/repo.analysis.html, "Antes / después")`.

## 2. Plan of the review (automatic)

In at most 5 lines: what the PR does, its size, and where the risk is. Send it
with `report` (on the desk) so the master tells the user, and go on without
waiting.

## 3. Walk the hunks, live

In the order a reader needs (the entry point first, tests last), for each
hunk: `task_open(<N>, <path>, <line>)`, then one line on it. Write each hunk's
verdict to `<git-dir>/ua-review/<path>.tsv` exactly as the `review` skill says
(`ok` with how it was checked, `unseen`, or `issue`), so nvim paints the
gutter. «siguiente», «anterior», «esto fuera» and the hand gestures work while
you go.

## 4. The draft

Reply with:

- **Veredicto**, one line: aprobar / pedir cambios / comentar.
- **Problemas** by severity: `path:line` and the problem in one line each.
- **Menores**, short.
- **Comentarios propuestos**: each with `path:line` and its exact text, ready
  to paste.

Then ask "¿Lo dejo como review pendiente en GitHub?": "Sí, pendiente"
(Recommended) / "Cambia algo" / "No". On yes, GitHub MCP
`pull_request_review_write` (create, without `event`, so it stays pending) and
one `add_comment_to_pending_review` per proposed comment. There is one pending
review per person and PR: if one exists, add to it.

Submitting the review is a separate «sí» of the user's for that review, never
implied by the one above. Never approve, request changes, push or comment
outside the pending review.

`task_done(<N>)` when the user says the review is finished.
