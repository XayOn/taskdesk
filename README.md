# taskdesk

A Claude Code plugin and a web desk for working on tasks with agents:

- **The desk** (`taskdesk desk`): one web page with your GitHub Project cards,
  the agent sessions, and for the open one its conversation on the left and
  its task's nvim, live, on the right (stacked as tabs in a narrow window).
  The conversation shows only text, Archify diagrams and images; reasoning
  and tool calls are folded (`H` unfolds them). Voice call with the master
  session or any agent (any OpenAI-compatible Whisper in, the browser's
  speech synthesis out), «siguiente» / «anterior» / «esto fuera», hand
  gestures, questions with buttons, keyboard shortcuts (`?`).
- **The runner**, inside the desk: every agent is a Claude Code session run
  with the [Claude Agent SDK](https://code.claude.com/docs/en/agent-sdk/python)
  with the `claude_code` system prompt and all settings sources, so it has
  your `~/.claude` (CLAUDE.md, plugins, MCP servers such as Serena) and uses
  your `claude` binary. At most 5 run at once. Sessions survive a desk
  restart and resume on the next message. State: `~/.local/state/taskdesk/runs/`.
- **Cards**: your assigned issues and PRs in the org's GitHub Project, and the
  PRs that request your review, read with your `gh` token. Clicking a card
  opens its session, or creates it: `/task N` for an issue (the agent makes a
  very short plan with an Archify diagram and sends it to the master, which
  tells you «el plan para #N es…»), `/pr-review <url>` for a PR. «Nueva sin
  tarjeta» starts a free session in the workspace root.
- **`/task <N>`** (skill): one git worktree per task, its own tmux session
  `<repo>-<N>` with nvim, subagent rounds (implement, simplify, review,
  checks), PR, cleanup. **`/pr-review <PR>`**: a review walked hunk by hunk in
  the live nvim, left as a *pending* GitHub review. **`review`**: coverage of
  each hunk, painted in nvim's gutter.
- **MCP tools**: `task_start`, `task_resume`, `task_plan`, `task_open`,
  `task_changes`, `task_push`, `task_done`, `repos`, `ask`, `card_open`, and `agent_list`,
  `agent_start`, `agent_say`, `agent_read`, `agent_show`, which talk to the desk.
  Inside desk sessions there are also `show` (an Archify HTML or an image in
  the conversation) and `report` (a short text to the master).
- **Hooks**: every edited file (Edit/Write, and Serena's editing tools) opens
  in the task's nvim with a nudge to write its change note; reading code
  through Bash (`cat`/`sed`/`grep` on sources) is denied in favour of the code
  tools.

## Install

```
/plugin marketplace add XayOn/taskdesk
/plugin install taskdesk@taskdesk
```

Needs `uv`, `git`, `tmux`, `nvim`, `ttyd`, `gh` (logged in), `claude`. Optional:
[Archify](https://github.com/tt-a1i/archify) (diagrams; its skill installed for
Claude Code and its `archify` CLI on `PATH`),
[codebase-memory-mcp](https://github.com/DeusData/codebase-memory-mcp) (the
agents' code index; its CBM Lens explorer shows in the IDE pane, `L`, if its
daemon runs: `codebase-memory-mcp daemon start --port=9749`),
[claudecode.nvim](https://github.com/coder/claudecode.nvim) in your nvim (the
agent's IDE becomes its task's nvim), [Serena](https://github.com/oraios/serena),
Claude Code's code-intelligence plugins (`pyright-lsp`, `typescript-lsp`…),
[context-mode](https://github.com/mksglu/context-mode).

Understand Anything, if installed, is a link per repo at the bottom of the
sidebar (repos under the root with `.ua/knowledge-graph.json`, from
`/understand`). Each opens in its own tab on the repo's main checkout, started
on first click; it doesn't follow sessions, reload on edits or open files in
nvim.

Code tools, each for one job (the desk prompt and `/task` tell agents the
order, the bash-guard hook blocks reading code from Bash, and each session's
header counts the tools it used so you can see whether the rule is followed):
codebase-memory to orient, LSP or Serena for exact references, Serena's
symbolic tools for whole-symbol edits (its basic tools are disabled in desk
agents, since Claude Code has its own), context-mode for long outputs.

## The desk

```
uvx --from git+https://github.com/XayOn/taskdesk taskdesk ttyd-index   # once: ~/.local/share/taskdesk/ttyd-index.html
ttyd -W -a -i 127.0.0.1 -p 7681 -t disableLeaveAlert=true -t disableReconnect=true -t fontSize=14 -t "fontFamily=monospace, Symbols Nerd Font Mono" -I ~/.local/share/taskdesk/ttyd-index.html tmux attach -t
uvx --from git+https://github.com/XayOn/taskdesk taskdesk desk
```

Open http://127.0.0.1:4830. The ttyd index passes Alt+keys from nvim up to
the desk (Alt+→, Alt+X, Alt+1…), so the shortcuts work with the focus in the
terminal; every other key stays nvim's.

| Variable | Default |
|---|---|
| `TASKDESK_ROOT` (where sessions start; `repos` lists its git repos) | `~/devel` |
| `TASKDESK_PROJECT_OWNER` (org whose Project holds the cards) | `insight-solutions-es` |
| `TASKDESK_PROJECT` (that Project's number; unset: any of the org's) | unset |
| `TASKDESK_MAX_AGENTS` | `5` |
| `TASKDESK_TTYD` | `http://127.0.0.1:7681` |
| `TASKDESK_LENS` (CBM Lens of codebase-memory-mcp) | `http://127.0.0.1:9749` |
| `TASKDESK_UA_VIEWER` (Understand Anything's `viewer.mjs`) | `~/devel/Understand-Anything/understand-anything-plugin/packages/viewer/bin/viewer.mjs` |
| `TASKDESK_UA_PUBLIC` (dashboards' public URL, `{port}` replaced; without `{port}`, the desk proxies them on that host) | unset: `http://127.0.0.1:<port>` |
| `TASKDESK_STT` (OpenAI-compatible Whisper) | `http://127.0.0.1:2022` |
| `TASKDESK_STT_LANGUAGE` | `es` |
| `TASKDESK_HOST` / `TASKDESK_PORT` | `127.0.0.1` / `4830` |
| `TASKDESK_URL` (where the MCP `agent_*` tools find the desk) | `http://127.0.0.1:$TASKDESK_PORT` |
| `TASKDESK_ISSUE_REPO` (owner/repo of the task issues, for the ↗ link) | each repo's `origin` |

Each session that starts or resumes a task writes
`~/.local/state/taskdesk/sessions/<session id>.json` (worktree, tmux session,
nvim socket); the desk shows that tmux beside the conversation.

The header shows Claude's 5 h and weekly usage if a status line saves what
Claude Code sends it, in `~/.claude/settings.json`:

```json
"statusLine": {"type": "command", "command": "tee ~/.local/state/taskdesk/usage.json >/dev/null"}
```
