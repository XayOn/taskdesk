import os
import re
import subprocess
from pathlib import Path

from taskdesk.editor import Editor
from taskdesk.viewer import Viewer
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

    def open_views(self, workspace: Workspace) -> dict:
        if (workspace.path / "uv.lock").exists() and not (workspace.path / ".venv").exists():
            log = (RUNTIME / f"uv-sync-{workspace.repo}-{workspace.task}.log").open("w")
            subprocess.Popen(["uv", "sync", "--all-packages", "--all-extras"], cwd=workspace.path, stdout=log, stderr=log,
                             stdin=subprocess.DEVNULL, start_new_session=True)
        Editor(workspace).ensure()
        try:
            ua_url, ua_error = Viewer(workspace).open(), None
        except TaskError as error:
            ua_url, ua_error = None, str(error)
        if session := os.environ.get("CLAUDE_CODE_SESSION_ID"):
            workspace.register(session, ua_url)
        return {"worktree": str(workspace.path), "branch": git(workspace.path, "branch", "--show-current"),
                "tmux": f"tmux attach -t {workspace.tmux}", "dashboard": ua_url or ua_error}

    def start(self, number: str, branch: str) -> dict:
        git(self.main, "fetch", "-q", "origin")
        try:
            workspace = self.find(number)
            if git(workspace.path, "branch", "--show-current").startswith("worktree-"):
                git(workspace.path, "reset", "-q", "--hard", workspace.base)
                git(workspace.path, "branch", "-m", branch)
        except TaskError:
            workspace = Workspace(self.main, self.main / ".claude/worktrees" / number)
            git(self.main, "worktree", "add", "-q", "--no-track", str(workspace.path), "-b", branch, base_ref(self.main))
        return self.open_views(workspace)

    def resume(self, number: str) -> dict:
        workspace = self.find(number)
        views = self.open_views(workspace)
        base = workspace.base
        notes = Path(git(workspace.path, "rev-parse", "--absolute-git-dir")) / "ua-notes"
        changed = workspace.changed()
        return {**views, "base": base[:8],
                "commits": git(workspace.path, "log", "--oneline", f"{base}..HEAD").splitlines(),
                "uncommitted": [s for s in git(workspace.path, "status", "--short").splitlines() if not s.endswith(".ua/")],
                "changed": changed,
                "stale_notes": [f for f in changed if (workspace.path / f).exists() and not (
                    (notes / f"{f}.md").exists() and (notes / f"{f}.md").stat().st_mtime > (workspace.path / f).stat().st_mtime)],
                "highlighted": Viewer(workspace).show_changes()}

    def changes(self, number: str) -> dict:
        workspace = self.find(number)
        changed = workspace.changed()
        if changed:
            Editor(workspace).review([workspace.path / f for f in changed])
        planned = workspace.planned
        return {"changed": changed, "highlighted": Viewer(workspace).show_changes(changed[0] if changed else None),
                **({"unplanned": [f for f in changed if f not in planned],
                    "untouched": sorted(planned - set(changed))} if planned else {})}

    def review(self, number: str) -> dict:
        workspace = self.find(number)
        files: dict[str, dict] = {}
        for path, start, end in workspace.hunks():
            files.setdefault(path, {"file": path, "hunks": [], "marks": []})["hunks"].append([start, end])
        for path, entry in files.items():
            tsv = workspace.review / f"{path}.tsv"
            entry["marks"] = [line.split("\t", 2) for line in tsv.read_text().splitlines() if "\t" in line] if tsv.exists() else []
        planned = workspace.planned
        return {"files": list(files.values()), "unplanned": [f for f in files if planned and f not in planned]}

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
        Viewer(workspace).close()
        Editor(workspace).close()
        workspace.unregister()
        git(self.main, "worktree", "remove", "--force", str(workspace.path))
        git(self.main, "worktree", "prune")
        return {"removed": str(workspace.path), "branch_kept": True}
