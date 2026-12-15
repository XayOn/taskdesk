import asyncio
import json
import os
from pathlib import Path

from mcp.server.fastmcp import FastMCP

from taskdesk.agents import Agents
from taskdesk.editor import Editor
from taskdesk.tasks import Tasks
from taskdesk.viewer import Viewer
from taskdesk.workspace import ASKS, ROOT

mcp = FastMCP("taskdesk", instructions=(
    "Task workspaces: one git worktree per task number, with its own tmux session (nvim) and Understand Anything "
    "dashboard. Use these tools instead of git worktree, tmux or shell scripts. An error means stop and read it. "
    f"If this session's folder is not a git repo, call `repos` and pass `repo` (a folder name under {ROOT})."))

REPO = "Folder name under the workspace root (see `repos`); omit to use this session's own repo."


def tasks(repo: str | None) -> Tasks:
    return Tasks(ROOT / repo if repo else Path.cwd())


@mcp.tool(description=f"Git repos under {ROOT} that tasks can be started in.")
def repos() -> list[str]:
    return sorted(str(p.parent.relative_to(ROOT)) for pattern in ("*/.git", "*/*/.git") for p in ROOT.glob(pattern))


@mcp.tool(description="Create (or reuse) the worktree of task `number` on `branch` (feat/<N>-slug or fix/<N>-slug) "
                      f"off origin/staging, open its nvim and dashboard, and name this session «#N <title>» with the "
                      f"issue's title. Returns worktree, branch, tmux, dashboard URL. {REPO}")
def task_start(number: str, branch: str, title: str, repo: str | None = None) -> dict:
    return tasks(repo).start(number, branch, title)


@mcp.tool(description="Reopen nvim and the dashboard of a started task, name this session «#N <title>» with the issue's "
                      "title, and report base, commits, uncommitted files, changed files (no tests), files whose change "
                      f"note is missing or stale, nodes highlighted. {REPO}")
def task_resume(number: str, title: str, repo: str | None = None) -> dict:
    return tasks(repo).resume(number, title)


@mcp.tool(description=f"Push the task branch to origin; fails if anything is left uncommitted or unpushed. {REPO}")
def task_push(number: str, repo: str | None = None) -> dict:
    return tasks(repo).push(number)


@mcp.tool(description="Remove the task worktree, its nvim session and dashboard; the branch stays. Fails, removing "
                      f"nothing, if anything is uncommitted or not on origin/<branch>. {REPO}")
def task_done(number: str, repo: str | None = None) -> dict:
    return tasks(repo).done(number)


@mcp.tool(description="Show the task's changes: highlight every changed node in its dashboard and open the first changed "
                      "file in its nvim with the diff folded. Use when the user asks to see the diff or the changes. "
                      "`unplanned`: changed files outside the approved plan; `untouched`: planned files not changed. "
                      f"{REPO}")
def task_changes(number: str, repo: str | None = None) -> dict:
    return tasks(repo).changes(number)


@mcp.tool(description="Highlight places in the task dashboard and move to the first. Each item: path, path:function "
                      "or node id. `related`: their direct callers. `plan`: these targets are the proposed plan: their "
                      "files open in the task's nvim, and they are kept to compare with what gets changed. Returns "
                      f"found and missing items. {REPO}")
def task_highlight(number: str, targets: list[str], related: list[str] | None = None, plan: bool = False,
                   repo: str | None = None) -> dict:
    workspace = tasks(repo).find(number)
    found = Viewer(workspace).highlight(targets, related or [])
    if plan:
        workspace.plan.write_text(json.dumps(targets))
        files = [workspace.path / t.split(":")[0] for t in targets]
        for file in [f for f in files if f.is_file()][::-1]:
            Editor(workspace).open(file)
    return found


@mcp.tool(description=f"Open a file (relative to the task worktree) in the task's nvim, at `line` if given. {REPO}")
def task_open(number: str, path: str, line: int | None = None, repo: str | None = None) -> str:
    workspace = tasks(repo).find(number)
    Editor(workspace).open(workspace.path / path, line)
    return f"opened {path}"


@mcp.tool(description="Agent sessions the monitor's Run is driving now: run id, session id, cwd, status, task (repo#N).")
def agent_list() -> list[dict]:
    return Agents().list()


@mcp.tool(description="Start a new agent session in `repo` (folder under the workspace root, see `repos`) with "
                      "`prompt`, e.g. \"/task 5730\". Returns its run id.")
def agent_start(prompt: str, repo: str) -> str:
    return Agents().start(prompt, repo)


@mcp.tool(description="Send `text` to the agent session with run id `run`, as if the user typed it.")
def agent_say(run: str, text: str) -> str:
    Agents().say(run, text)
    return "sent"


@mcp.tool(description="Bring the session `session` (session id from agent_list) up on the user's desk; the call "
                      "with the master stays on.")
def agent_show(session: str) -> str:
    Agents().show(session)
    return "shown"


@mcp.tool(description="Ask the user a closed question on their desk, as buttons and by voice («la primera»), and wait "
                      "for the answer. Use it wherever AskUserQuestion is not available. Put what the question is about "
                      "(the plan, the findings) in `detail`, as markdown: the card shows it above the options. 2-4 options of 3-5 words each, read "
                      "aloud on a call, so no detail in them. Recommended option first. "
                      "Returns the chosen option, or the user's own words.")
async def ask(question: str, options: list[str], detail: str = "") -> str:
    pending = ASKS / f"{os.environ['CLAUDE_CODE_SESSION_ID']}.json"
    answer = pending.with_suffix(".answer")
    ASKS.mkdir(parents=True, exist_ok=True)
    answer.unlink(missing_ok=True)
    pending.write_text(json.dumps({"question": question, "options": options, "detail": detail}))
    while not answer.exists():
        await asyncio.sleep(0.5)
    pending.unlink(missing_ok=True)
    chosen = answer.read_text()
    answer.unlink()
    return chosen


@mcp.tool(description="The last `last` things the agent session with run id `run` said, oldest first.")
def agent_read(run: str, last: int = 3) -> list[str]:
    return Agents().read(run, last)


def main() -> None:
    if port := os.environ.get("TASKDESK_MCP_PORT"):
        mcp.settings.host, mcp.settings.port, mcp.settings.transport_security = "0.0.0.0", int(port), None
        mcp.run("streamable-http")
    else:
        mcp.run()
