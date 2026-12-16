---
name: task
description: Start or resume work on a GitHub task (or a free-text one, creating its issue first) in its own worktree, with its own live nvim and an Archify plan. Use for "/task <number>" or when the user says "start task N" / "empieza la tarea N" / "sigue con la tarea N" / "continúa con N" / "retoma N".
argument-hint: "<issue-number> | \"<what to do>\""
---

# /task <number> | /task "<what to do>"

Three tools, no `gh`, no bare `git`, no shell scripts:

- **GitHub MCP** (`github`): issues, PRs.
- **git MCP** (`git`, every call with `repo_path=$WT`): `git_status`,
  `git_diff`, `git_add`, `git_commit`, `git_log`, `git_show`.
- **taskdesk MCP**: `task_start`, `task_resume`, `task_push`, `task_done`,
  `task_plan`, `task_open`, `task_changes`, `repos`, `ask`. Load them once with
  ToolSearch `"+taskdesk task"`. An error means stop and read it. Session not
  inside a git repo (e.g. started in the workspace root, as cards are)? Pick
  the code repo from `repos` with what the issue says (labels, paths, the
  component it names; the issue may live in another repo than the code). Ask
  only if two repos fit equally. Pass `repo=` to every task tool.

On the desk (sessions run by taskdesk) there are also the `desk` tools:
`show` puts an Archify HTML diagram or an image in the conversation, and
`report` sends a short text (and its diagram) to the master session, which
tells the user. The desk only shows your text, diagrams and images; reasoning
and tool calls stay folded, so say what matters in text.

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
   worktree off `origin/staging` (or renames a fresh `claude -w` one), opens
   nvim in tmux session `<repo>-<N>` and registers it for this session in the
   desk (the desk shows that nvim live beside this conversation). `WT` = its
   `worktree`.
3. Code index: codebase-memory `list_projects`; if no project's root is `$WT`,
   `index_repository(repo_path=$WT, persistence=true)`. Code tools, in this
   order (never grep or `sed -n` in Bash):
   - **Orient** (where is it, who calls what, what a change touches):
     codebase-memory on that project (`search_graph`, `trace_path`,
     `get_code_snippet`, `search_code`, `detect_changes`).
   - **Exact references** of a symbol right before changing it: the `LSP`
     tool (Claude Code code-intelligence plugins) or Serena
     `find_referencing_symbols`.
   - **Edit** a whole function or class: Serena's symbolic tools
     (`replace_symbol_body`, `insert_after_symbol`, `rename_symbol`); small
     edits with Edit.
   - **Long output** (tests, logs, big JSON, web pages): context-mode
     (`ctx_execute`, `ctx_search`) so it doesn't fill the context.
   - After each edit, check the LSP diagnostics.

## Resume: the task is already started

`task_resume(N, title)` reopens nvim and returns commits, uncommitted files, changed files and `stale_notes`. Then:

1. Index (Set up step 3).
2. Write each stale note (`<git-dir>/ua-notes/<path>.md`, same template the
   edit hook gives).
3. `task_open(N, <first changed file>)`.
4. Reply **Task** (one line), **Hecho** (from the commits, plain words),
   **Falta**, and ask with AskUserQuestion "¿Sigo con <next item>?". Then 3. Work.

## 2. Plan (automatic, no questions until the OK)

Opening a card on the desk starts here without the user typing anything, so
the plan comes first and short. Find the places with codebase-memory, and
confirm the exact references with LSP or Serena, never guessed. Then reply with, at most 5 lines in all:

- **🎯** one line: what changes, said plainly.
- **📍** the places, one short bullet each, `path` in backticks: ✨ new,
  ✏️ changes, 🗑️ goes.
- **❓** only a blocking doubt; otherwise omit.

**Diagram.** With the Archify skill, draw the proposal as one architecture
diagram: the union of before and after. Components are the modules or files
the plan touches plus their direct neighbours; mark new ones as added, removed
ones as removed, changed ones as changed. Every component carries `sources`
(`path`, `line`) relative to `$WT`, so a click opens it in nvim. Write the
JSON and the HTML side by side in `<git-dir>/archify/plan.json` and
`plan.html` (same name), then `show(<the html>, "Plan")`. Archify missing or
failing: skip the diagram and say so in one line.

`task_plan(N, targets=[<file or file:function>...])` keeps the places as the
plan the changes are later compared with and opens them in nvim.

On the desk, `report(text=<the plan, 3-5 lines, starting «#N: …»>, diagram=<the html>)`
so the master tells the user. Then ask "¿Empiezo con este plan?": "Sí, empieza"
(Recommended) / "Cambia el plan" / "Para", with taskdesk's `ask` (pass the
plan as `detail`) where AskUserQuestion is not available. Only "Sí" goes on. From here the
flow runs by itself up to the next question: never ask the user to launch a
review.

## 3. Work: subagent rounds

You (the lead) don't edit code and never block. Each subagent (Agent tool) runs
in the background; start the next stage when the notifications of the one
before have all arrived, talking to the user meanwhile. Each brief is
self-contained: `$WT`, issue number + one-line task, the approved **Where**,
base = `base` from `task_resume`, the three-tools rule above, the
codebase-memory project name of `$WT` (code tools as in Set up step 3; Bash
reads of code are blocked by a hook), and its stage below. Restate the round to
the user between stages ("Ronda 1: implementación hecha, ahora simplificación").

1. **Implement** (`general-purpose`). Make the change in `$WT` with
   Edit/Write, per the repo's CLAUDE.md and "MENOS ES MÁS". Write or update the
   tests it needs but **run no test, linter or type checker**. Before editing a
   different file call `task_open(N, <file>)`. After each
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
   - **Before/after**: Archify Code Analysis on the task's commits,
     `archify code-analysis prepare $WT --base <base, 40 chars> --head <HEAD, 40 chars> --language <py|ts|…> --out <git-dir>/archify/review`
     (more than ~32 changed files: add `--scope <dir>`), yourself, in the
     background; then `show(<git-dir>/archify/review/analysis/repo.analysis.html, "Antes / después")`.
     It is a reading aid, not a verdict: flag only what it shows as a new
     cycle or a broken layer rule.
4. **Only if something is flagged** (a rule `issue`, a coverage `issue` or
   `unseen`, a failing check, or a deviation): nvim is already on the
   changes, and `Espacio r`, «siguiente» or a gesture now walk only the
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

## 4. Clean up (after the PR is pushed)

`task_done(N)`. It fails, removing nothing, if anything is uncommitted or not
on `origin/<branch>`: tell the user and stop. Else it closes nvim and removes
the worktree; the branch stays.

Hooks fire for subagent edits too (and for Serena's editing tools). Never open
test files in nvim (hooks skip them, no notes for tests).
