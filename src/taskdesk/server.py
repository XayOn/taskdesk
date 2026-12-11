from pathlib import Path

from mcp.server.fastmcp import FastMCP

from taskdesk.editor import Editor
from taskdesk.tasks import Tasks
from taskdesk.viewer import Viewer

mcp = FastMCP("taskdesk", instructions=(
    "Task workspaces: one git worktree per task number, with its own tmux session (nvim) and Understand Anything "
    "dashboard. Use these tools instead of git worktree, tmux or shell scripts. An error means stop and read it."))


@mcp.tool(description="Create (or reuse) the worktree of task `number` on `branch` (feat/<N>-slug or fix/<N>-slug) "
                      "off origin/staging, open its nvim and dashboard. Returns worktree, branch, tmux, dashboard URL.")
def task_start(number: str, branch: str) -> dict:
    return Tasks(Path.cwd()).start(number, branch)


@mcp.tool(description="Reopen nvim and the dashboard of a started task and report base, commits, uncommitted files, "
                      "changed files (no tests), files whose change note is missing or stale, nodes highlighted.")
def task_resume(number: str) -> dict:
    return Tasks(Path.cwd()).resume(number)


@mcp.tool(description="Push the task branch to origin; fails if anything is left uncommitted or unpushed.")
def task_push(number: str) -> dict:
    return Tasks(Path.cwd()).push(number)


@mcp.tool(description="Remove the task worktree, its nvim session and dashboard; the branch stays. Fails, removing "
                      "nothing, if anything is uncommitted or not on origin/<branch>.")
def task_done(number: str) -> dict:
    return Tasks(Path.cwd()).done(number)


@mcp.tool(description="Highlight places in the task dashboard and move to the first. Each item: path, path:function "
                      "or node id. `related`: their direct callers. Returns found and missing items.")
def task_highlight(number: str, targets: list[str], related: list[str] | None = None) -> dict:
    return Viewer(Tasks(Path.cwd()).find(number)).highlight(targets, related or [])


@mcp.tool(description="Open a file (relative to the task worktree) in the task's nvim, at `line` if given.")
def task_open(number: str, path: str, line: int | None = None) -> str:
    workspace = Tasks(Path.cwd()).find(number)
    Editor(workspace).open(workspace.path / path, line)
    return f"opened {path}"


def main() -> None:
    mcp.run()
