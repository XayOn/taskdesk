# taskdesk

A Claude Code plugin for working on tasks with agents:

- **`/task <N>`**: the skill. One git worktree per task, its own tmux session
  `<repo>-<N>` with nvim, its own [Understand Anything](https://github.com/Lum1104/Understand-Anything)
  dashboard, subagent rounds (implement, ponytail review, checks), PR, cleanup.
- **MCP tools** the skill uses: `task_start`, `task_resume`, `task_push`,
  `task_done`, `task_highlight`, `task_open`.
- **Hooks**: every edited file opens in the task's nvim and in its dashboard,
  with a nudge to write its change note; reading code through Bash
  (`cat`/`sed`/`grep` on sources) is denied in favour of the code tools.
- **The desk**: a proxy in front of
  [Claude Code Agent Monitor](https://github.com/hoangsonww/Claude-Code-Agent-Monitor)
  that adds, for each agent, one page with its terminal (tmux through
  [ttyd](https://github.com/tsl0922/ttyd)), its chat and its graph, plus a
  hands-free voice call (any OpenAI-compatible Whisper in, the browser's own
  speech synthesis out).

## Install

```
/plugin marketplace add XayOn/taskdesk
/plugin install taskdesk@taskdesk
```

Needs `uv`, `git`, `tmux`, `nvim`, `node` (for the dashboard viewer).

## The desk

```
ttyd -p 7681 true & sleep 1; curl -s --compressed localhost:7681/ | sed 's#</head>#<style>.xterm .xterm-viewport{overflow-y:hidden!important}html,body{overflow:hidden!important}\#terminal-container{width:calc(100% + 15px)!important;margin:0!important}</style></head>#' > ~/.local/share/taskdesk/ttyd-index.html; kill %1
ttyd -W -a -i 127.0.0.1 -p 7681 -t disableLeaveAlert=true -t disableReconnect=true -t fontSize=14 -t "fontFamily=monospace, Symbols Nerd Font Mono" -I ~/.local/share/taskdesk/ttyd-index.html tmux attach -t
uvx --from git+https://github.com/XayOn/taskdesk taskdesk desk
```

Open http://127.0.0.1:4830: the monitor, with a "Espacio de trabajo" button.

| Variable | Default |
|---|---|
| `TASKDESK_MONITOR` | `http://127.0.0.1:4820` |
| `TASKDESK_TTYD` | `http://127.0.0.1:7681` |
| `TASKDESK_STT` (OpenAI-compatible Whisper) | `http://127.0.0.1:2022` |
| `TASKDESK_STT_LANGUAGE` | `es` |
| `TASKDESK_HOST` / `TASKDESK_PORT` | `127.0.0.1` / `4830` |
| `TASKDESK_ROOT` (where "Nueva" starts sessions; `repos` lists its git repos) | `~/devel` |
| `TASKDESK_UA_VIEWER` | `~/devel/Understand-Anything/understand-anything-plugin/packages/viewer/bin/viewer.mjs` |
| `TASKDESK_UA_PUBLIC` (the desk proxies every UA dashboard on this URL's host, for a remote browser) | unset: `http://127.0.0.1:<port>` |
| `TASKDESK_ISSUE_REPO` (owner/repo of the task issues, for the title's ↗ link) | each repo's `origin` |

Each session that starts or resumes a task writes
`~/.local/state/taskdesk/sessions/<session id>.json` (worktree, tmux session,
nvim socket, dashboard URL); the desk reads only that.

The header shows Claude's 5 h and weekly usage if a status line saves what
Claude Code sends it, in `~/.claude/settings.json`:

```json
"statusLine": {"type": "command", "command": "tee ~/.local/state/taskdesk/usage.json >/dev/null"}
```
