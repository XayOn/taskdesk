import json
import re
from pathlib import Path

from taskdesk.editor import Editor
from taskdesk.viewer import Viewer
from taskdesk.workspace import TEST_FILE, TaskError, Workspace, git

NOTE = """Change note: rewrite {note} (Write tool) for the file's whole diff vs the task base.
Write the bullets in the user's own voice: if ~/.claude/writing-style.md exists, read it once per session and follow it. No code blocks. Template:
# 📄 <file name>
> [!TIP] Resumen
> <one line, what this file does differently now>

## ✨ Nuevo | ## ✏️ Cambia | ## 🗑️ Quita   (only the sections that apply)
- **L<start>-<end>** <what changes, said plainly, may name the `symbol`>
  - <why, one short sentence>
Max 8 bullets total. Line numbers = current file."""

READER = re.compile(r"^(sed|cat|head|tail|less|grep|egrep|rg|find|awk|git grep)( |$)")
CODE = re.compile(r"""(^|[ /"'])(src|frontend|tests|scripts)(/|[ "']|$)|\.(py|vue|js|ts|toml|sql)([ :"']|$)""")
GUARD = """Blocked: reading or searching code through Bash ({segment}). Use the tools instead:
- symbols, callers, a function's source: codebase-memory search_graph / trace_path / get_code_snippet (load them with ToolSearch "select:mcp__codebase-memory__search_graph,mcp__codebase-memory__get_code_snippet,mcp__codebase-memory__search_code,mcp__codebase-memory__trace_path"; index the worktree first with index_repository if list_projects lacks it)
- text in code: codebase-memory search_code, or the Grep tool
- a file or a line range: Read with offset/limit
- file names: Glob
Piping a command's output into grep/head/tail stays allowed."""


def edited(event: dict) -> dict | None:
    file = Path(event.get("tool_input", {}).get("file_path") or "")
    if not file.is_file() or TEST_FILE.search(str(file)) or "/ua-notes/" in str(file):
        return None
    try:
        workspace = Workspace.of(file.parent)
    except TaskError:
        return None
    Editor(workspace).open(file)
    relative = str(file.relative_to(workspace.path))
    Viewer(workspace).show_changes(moved_to=relative)
    if not workspace.task:
        return None
    note = Path(git(workspace.path, "rev-parse", "--absolute-git-dir")) / "ua-notes" / f"{relative}.md"
    return {"hookSpecificOutput": {"hookEventName": "PostToolUse", "additionalContext": NOTE.format(note=note)}}


def bash_guard(event: dict) -> dict | None:
    for segment in re.split(r";|&&|\|\|", event.get("tool_input", {}).get("command", "")):
        segment = re.sub(r"^\s*(cd \S+\s*)?", "", segment)
        if READER.search(segment) and CODE.search(segment.split("<<")[0]):
            return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                           "permissionDecisionReason": GUARD.format(segment=segment[:80])}}
    return None


HOOKS = {"edited": edited, "bash-guard": bash_guard}


def run(name: str, stdin: str) -> str:
    answer = HOOKS[name](json.loads(stdin))
    return json.dumps(answer) if answer else ""
