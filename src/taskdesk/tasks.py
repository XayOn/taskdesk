import json
import os
import re
import subprocess
from pathlib import Path

from taskdesk.editor import Editor
from taskdesk.workspace import RUNTIME, TaskError, Workspace, base_ref, git

CHECKS =(["uv", "run", "ruff", "check", "."], ["uv", "run", "mypy"], ["uv", "run", "pytest", "-q"])


class Tasks:
    def __init__(self, main: Path) -> None:
        self.main = Workspace.of(main).main

    def find(self, number: str) -> Workspace:
        path = branch = ""
        for line in [*git(self.main, "worktree", "list", "--porcelain").splitlines(), ""]:
            if line.startswith("worktree "):
                path = line[9:]
            elif line.startswith("branch "):
                branch = line.removeprefix("branch refs/heads/")
            elif not line and path:
                if re.search(rf"[-/]{number}$", path) or re.match(rf"(feat|fix)/{number}-|worktree-{number}$", branch):
                    return Workspace(self.main, Path(path).resolve())
                path = branch = ""
        raise TaskError(f"no worktree for task {number}")

    def open_views(self, workspace: Workspace, title: str) -> dict:
        if (workspace.path / "uv.lock").exists() and not (workspace.path / ".venv").exists():
            log = (RUNTIME / f"uv-sync-{workspace.repo}-{workspace.task}.log").open("w")
            subprocess.Popen(["uv", "sync", "--all-packages", "--all-extras"], cwd=workspace.path, stdout=log, stderr=log,
                             stdin=subprocess.DEVNULL, start_new_session=True)
        Editor(workspace).ensure()
        if session := os.environ.get("CLAUDE_CODE_SESSION_ID"):
            workspace.register(session)
            entry = json.dumps({"type": "custom-title", "customTitle": f"#{workspace.task} {title}", "sessionId": session})
            for transcript in Path.home().glob(f".claude/projects/*/{session}.jsonl"):
                with transcript.open("a") as handle:
                    handle.write(entry + "\n")
        return {"worktree": str(workspace.path), "branch": git(workspace.path, "branch", "--show-current"),
                "tmux": f"tmux attach -t {workspace.tmux}"}

    def start(self, number: str, branch: str, title: str) -> dict:
        git(self.main, "fetch", "-q", "origin")
        try:
            workspace = self.find(number)
            if git(workspace.path, "branch", "--show-current").startswith("worktree-"):
                git(workspace.path, "reset", "-q", "--hard", workspace.base)
                git(workspace.path, "branch", "-m", branch)
        except TaskError:
            workspace = Workspace(self.main, self.main / ".claude/worktrees" / number)
            git(self.main, "worktree", "add", "-q", "--no-track", str(workspace.path), "-b", branch, base_ref(self.main))
        return self.open_views(workspace, title)

    def resume(self, number: str, title: str) -> dict:
        workspace = self.find(number)
        views = self.open_views(workspace, title)
        base = workspace.base
        notes = Path(git(workspace.path, "rev-parse", "--absolute-git-dir")) / "ua-notes"
        changed = workspace.changed()
        return {**views, "base": base[:8],
                "commits": git(workspace.path, "log", "--oneline", f"{base}..HEAD").splitlines(),
                "uncommitted": [s for s in git(workspace.path, "status", "--short").splitlines() if not s.endswith(".ua/")],
                "changed": changed,
                "stale_notes": [f for f in changed if (workspace.path / f).exists() and not (
                    (notes / f"{f}.md").exists() and (notes / f"{f}.md").stat().st_mtime > (workspace.path / f).stat().st_mtime)]}

    def changes(self, number: str) -> dict:
        workspace = self.find(number)
        changed = workspace.changed()
        if changed:
            Editor(workspace).review([workspace.path / f for f in changed])
        planned = workspace.planned
        return {"changed": changed, **({"unplanned": [f for f in changed if f not in planned],
                    "untouched": sorted(planned - set(changed))} if planned else {})}

    def plan(self, number: str, targets: list[str]) -> dict:
        """Keep `targets` (path or path:function) as the approved plan and open their files in the task's nvim."""
        workspace = self.find(number)
        workspace.plan.write_text(json.dumps(targets))
        files = list(dict.fromkeys(workspace.path / t.split(":")[0] for t in targets))
        found = [f for f in files if f.is_file()]
        for file in found[::-1]:
            Editor(workspace).open(file)
        return {"opened": [str(f.relative_to(workspace.path)) for f in found],
                "new": [str(f.relative_to(workspace.path)) for f in files if not f.is_file()]}

    def check(self, number: str) -> list[dict]:
        workspace = self.find(number)
        scripts = [["uv", "run", "python", str(s)] for s in sorted((workspace.path / "scripts").glob("check_*.py"))]
        results = []
        for command in [*CHECKS, *scripts]:
            done = subprocess.run(command, cwd=workspace.path, capture_output=True, text=True, check=False)
            output = (done.stdout + done.stderr).splitlines()
            results.append({"command": " ".join(command), "ok": done.returncode == 0,
                            **({} if done.returncode == 0 else {"tail": output[-40:]})})
        return results

    def unfinished(self, workspace: Workspace) -> dict:
        remote = f"origin/{git(workspace.path, 'branch', '--show-current')}"
        dirty = [s for s in git(workspace.path, "status", "--porcelain").splitlines() if not s.endswith(".ua/")]
        try:
            ahead = git(workspace.path, "log", "--oneline", f"{remote}..").splitlines()
        except TaskError:
            ahead = [f"no {remote}"]
        return {k: v for k, v in (("uncommitted", dirty), ("unpushed", ahead)) if v}

    def push(self, number: str) -> dict:
        workspace = self.find(number)
        git(workspace.path, "push", "-q", "-u", "origin", "HEAD")
        if left := self.unfinished(workspace):
            raise TaskError(f"not everything is pushed: {left}")
        return {"pushed": f"origin/{git(workspace.path, 'branch', '--show-current')}",
                "head": git(workspace.path, "rev-parse", "--short", "HEAD")}

    def done(self, number: str) -> dict:
        workspace = self.find(number)
        if workspace.path == self.main:
            raise TaskError(f"task {number} resolves to the main checkout")
        if left := self.unfinished(workspace):
            raise TaskError(f"worktree kept, {left}")
        Editor(workspace).close()
        workspace.unregister()
        git(self.main, "worktree", "remove", "--force", str(workspace.path))
        git(self.main, "worktree", "prune")
        return {"removed": str(workspace.path), "branch_kept": True}
