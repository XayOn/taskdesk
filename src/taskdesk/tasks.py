import os
import re
import subprocess
from pathlib import Path

from taskdesk.editor import Editor
from taskdesk.viewer import Viewer
from taskdesk.workspace import RUNTIME, TaskError, Workspace, base_ref, git

NOTE = re.compile(r"^- \*\*L(\d+)[\d-]*\*\*:?\s*(.*)")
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
        notes = Path(git(workspace.path, "rev-parse", "--absolute-git-dir")) / "ua-notes"
        entries = []
        for path, start, end in workspace.hunks():
            note = notes / f"{path}.md"
            said = [(int(m[1]), m[2]) for m in (NOTE.match(line) for line in (note.read_text().splitlines() if note.exists() else []))
                    if m and start <= int(m[1]) <= end]
            entries += [f"{path}:{line}: {text}" for line, text in said] or [f"{path}:{start}: (sin nota) L{start}-{end}"]
        listing = RUNTIME / f"changes-{workspace.repo}-{workspace.task}.txt"
        listing.write_text("\n".join(entries))
        if entries:
            Editor(workspace).review(listing)
        changed = workspace.changed()
        return {"changed": changed, "entries": len(entries),
                "highlighted": Viewer(workspace).show_changes(changed[0] if changed else None)}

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
