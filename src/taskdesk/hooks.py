import json
import re
from pathlib import Path

from taskdesk import workspace as registry
from taskdesk.editor import Editor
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
- exact references of a symbol before changing it: the LSP tool, or serena find_referencing_symbols
- big outputs (logs, test runs, JSON): context-mode ctx_execute
- symbols, callers, a function's source: codebase-memory search_graph / trace_path / get_code_snippet (load them with ToolSearch "select:mcp__codebase-memory__search_graph,mcp__codebase-memory__get_code_snippet,mcp__codebase-memory__search_code,mcp__codebase-memory__trace_path"; index the worktree first with index_repository if list_projects lacks it)
- text in code: codebase-memory search_code, or the Grep tool
- a file or a line range: Read with offset/limit
- file names: Glob
Piping a command's output into grep/head/tail stays allowed."""


def edited_files(event: dict) -> list[Path]:
    """The files an edit tool touched: Edit/Write give `file_path`; Serena gives `relative_path` (to its project, the
    task worktree), and a rename may touch many files, found as the worktree's uncommitted changes."""
    tool_input = event.get("tool_input", {})
    if tool_input.get("file_path"):
        return [Path(tool_input["file_path"])]
    relative = tool_input.get("relative_path")
    if not relative:
        return []
    entry = registry.REGISTRY / f"{event.get('session_id')}.json"
    roots = [Path(json.loads(entry.read_text())["worktree"])] if entry.exists() else []
    roots.append(Path(event.get("cwd") or "."))
    file = next((root / relative for root in roots if (root / relative).exists()), None)
    if not file:
        return []
    if not event.get("tool_name", "").endswith("rename_symbol"):
        return [file]
    try:
        workspace = Workspace.of(file if file.is_dir() else file.parent)
        return [workspace.path / f for f in git(workspace.path, "diff", "--name-only", "HEAD").splitlines()]
    except TaskError:
        return [file]


def edited(event: dict) -> dict | None:
    notes = []
    for file in edited_files(event):
        if not file.is_file() or TEST_FILE.search(str(file)) or "/ua-notes/" in str(file):
            continue
        try:
            workspace = Workspace.of(file.parent)
        except TaskError:
            continue
        Editor(workspace).open(file)
        if workspace.task:
            relative = str(file.relative_to(workspace.path))
            notes.append(Path(git(workspace.path, "rev-parse", "--absolute-git-dir")) / "ua-notes" / f"{relative}.md")
    if not notes:
        return None
    context = "\n\n".join(NOTE.format(note=note) for note in dict.fromkeys(notes))
    return {"hookSpecificOutput": {"hookEventName": "PostToolUse", "additionalContext": context}}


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
