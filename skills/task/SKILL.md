---
name: task
description: Start or resume work on a GitHub task (or a free-text one, creating its issue first) in its own worktree, with its own nvim and Understand Anything view. Use for "/task <number>" or when the user says "start task N" / "empieza la tarea N" / "sigue con la tarea N" / "continúa con N" / "retoma N".
argument-hint: "<issue-number> | \"<what to do>\""
---

# /task <number> | /task "<what to do>"

Three tools, no `gh`, no bare `git`, no shell scripts:

- **GitHub MCP** (`github`): issues, PRs.
- **git MCP** (`git`, every call with `repo_path=$WT`): `git_status`,
  `git_diff`, `git_add`, `git_commit`, `git_log`, `git_show`.
- **taskdesk MCP**: `task_start`, `task_resume`, `task_push`, `task_done`,
  `task_highlight`, `task_open`, `repos`. Load them once with ToolSearch
  `"+taskdesk task"`. An error means stop and read it. Session not inside a
  git repo (e.g. started in the workspace root)? Pick the repo from `repos`
  (ask with AskUserQuestion if the user didn't name it) and pass `repo=` to
  every task tool.

Checks are the one command: `uv run --quiet --project ${CLAUDE_SKILL_DIR}/../.. taskdesk check <N>`,
from the repo's main checkout, Bash with `run_in_background: true`. JSON out,
`ok` per check, `tail` of each failure; nonzero exit = something failed.

**No number (free text)?** Create the issue first, then continue with its
number. Draft a title (conventional, short) and a 2-4 line body from the text,
show both, and ask with AskUserQuestion ("Créala" / "Cambia el texto" / "Sin issue, para").
On "Créala" run the GitHub MCP `issue_write` (create) in the issue repo (below).
Their PR rule needs an issue link, so never skip this.

**Issue repo:** the one the user's CLAUDE.md names for this owner; else the code
repo itself.

Goal: the user understands the task and approves *where* the change goes before
any edit.

## 1. Set up (no questions)

1. GitHub MCP `issue_read` (with comments) on the issue repo. A 404 there is a
   real miss: stop and say so, don't guess another repo.
2. `task_resume(N, title)` (title = the issue's title, it names the session)
   answers with commits? Go to **Resume**. It fails (no worktree)?
   `task_start(N, "<feat|fix>/<N>-<slug>", title)`: `fix` if the issue is
   a bug, else `feat`; slug 2-4 kebab-case words from the title. It creates the
   worktree off `origin/staging` (or renames a fresh `claude -w` one), copies
   `.ua` with auto-update, opens nvim in tmux session `<repo>-<N>` and the
   dashboard, and registers both for this session in the desk. `WT` = its
   `worktree`. Give the user its `tmux` and `dashboard`.
3. Code index: codebase-memory `list_projects`; if no project's root is `$WT`,
   `index_repository(repo_path=$WT, persistence=true)`. Every code lookup uses
   that project (`search_graph`, `get_code_snippet`, `search_code`,
   `trace_path`) or Grep/Read, never grep or `sed -n` in Bash.

## Resume: the task is already started

`task_resume(N, title)` reopens nvim and the dashboard, highlights every changed file,
and returns commits, uncommitted files, changed files and `stale_notes`. Then:

1. Index (Set up step 3).
2. Write each stale note (`<git-dir>/ua-notes/<path>.md`, same template the
   edit hook gives).
3. `task_open(N, <first changed file>)`.
4. Reply **Task** (one line), **Hecho** (from the commits, plain words),
   **Falta**, and ask with AskUserQuestion "¿Sigo con <next item>?". Then 4. Work.

## 2. Read the task

Reply with:

- **🎯 Tarea:** one line.
- **✅ Hecho cuando:** 1-3 bullets, testable.
- **📍 Dónde:** the files/functions to change, found with codebase-memory
  (`search_graph`, `trace_path`), never guessed. One bullet each, `path` in
  backticks: ✨ new, ✏️ changes, 🗑️ goes.
- **❓ Dudas:** only if they block; otherwise omit.

## 3. Show where

`task_highlight(N, targets=[<file or file:function>...], related=[<direct callers>...], plan=true)`.
Targets = the places from **Where**, as paths (`plan=true` keeps them as the
plan the changes are later compared with). `missing` for new code: highlight
the file instead. Say how many were found.

The user must see the plan of step 2 with the question. With taskdesk's `ask`
(sessions without AskUserQuestion) pass the whole plan as `detail`; with
AskUserQuestion write it in your reply first. Ask "¿Empiezo con este plan?": "Sí, empieza"
(Recommended) / "Cambia el plan" / "Para". Only "Sí" goes on. From here the
flow runs by itself up to the next question: never ask the user to launch a
review.

## 4. Work: subagent rounds

You (the lead) don't edit code and never block. Each subagent (Agent tool) runs
in the background; start the next stage when the notifications of the one
before have all arrived, talking to the user meanwhile. Each brief is
self-contained: `$WT`, issue number + one-line task, the approved **Where**,
base = `base` from `task_resume`, the three-tools rule above, the
codebase-memory project name of `$WT` (code is read with it, Read or Grep; Bash
reads of code are blocked by a hook), and its stage below. Restate the round to
the user between stages ("Ronda 1: implementación hecha, ahora simplificación").

1. **Implement** (`general-purpose`). Make the change in `$WT` with
   Edit/Write, per the repo's CLAUDE.md and "MENOS ES MÁS". Write or update the
   tests it needs but **run no test, linter or type checker**. Before editing a
   different function call `task_highlight(N, [<file:function>])`. After each
   edit the hook asks for the file's change note: write it. Commit per isolated
   change with git MCP `git_add` + `git_commit`, `type(scope): description`, no
   Co-authored-by/Generated/Claude-Session lines. Round 2+: add what stage 4
   asked to fix and "fix exactly this". Return: commits, files, one line per
   change.
2. **Simplify** (`general-purpose`, fresh, sees only git MCP `git_diff` against
   the base, not the implementer's reasoning). Run `ponytail:ponytail-review`
   and **apply** its cuts: delete, inline, reuse, no new abstractions, keep
   behaviour. No tests. Update the notes of files it touches. Commit
   `refactor(scope): simplify`. Return what it cut (or "nada que recortar").
3. **Review, all at once** on the final diff; none of them edits code:
   - **Rules**: the repo's reviewer agent if it has one (`stt-reviewer` in
     stt), otherwise `general-purpose` with the repo's CLAUDE.md. It writes
     every broken rule to `<git-dir>/ua-rules/<path>.tsv`, one line
     `<line>\tissue\t<rule broken, in a few words>`, replacing the file whole,
     and an empty file for a changed file with none.
   - **Coverage**: `general-purpose` running the `taskdesk:review` skill.
   - **Checks**: the check command above, yourself, in the background.
   - **Plan**: `task_changes(N)` yourself; its `unplanned` and `untouched` are
     the deviation from the plan.
4. **Only if something is flagged** (a rule `issue`, a coverage `issue` or
   `unseen`, a failing check, or a deviation): nvim and the graph are already
   on the changes, and `Espacio r`, «siguiente» or a gesture now walk only the
   flagged hunks. Say in one line how many there are of each kind and ask with
   AskUserQuestion "¿Qué hago con lo marcado?": "Arregla lo rojo"
   (Recommended) / "Está bien así" / "Para". The user may also answer by voice
   with the cursor on a hunk ("esto fuera"). Fixes go to a new round at stage 1
   with the list. Nothing flagged: skip straight to the PR question.

Ask with AskUserQuestion "¿Subo la PR?": "Sí, draft" (Recommended) /
"Sí, lista para review" / "Aún no". On yes: `task_push(N)` (auth fails: tell
the user to run `gh auth setup-git` once, don't work around it), then GitHub
MCP `create_pull_request` (draft or not, base staging, conventional title,
body = only the issue link).

Max 3 rounds. Still flagged: show what is left and ask with AskUserQuestion
("Otra ronda" / "Lo miro yo" / "Para"). Done: one line of what now works + the
PR URL.

## 5. Clean up (after the PR is pushed)

`task_done(N)`. It fails, removing nothing, if anything is uncommitted or not
on `origin/<branch>`: tell the user and stop. Else it closes the dashboard and
nvim and removes the worktree; the branch stays.

Hooks fire for subagent edits too. Never open test files in nvim or highlight
them in UA (hooks skip them, no notes for tests).
