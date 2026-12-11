import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

from taskdesk.workspace import TEST_FILE, TaskError, Workspace, git

VIEWER = Path(os.environ.get(
    "TASKDESK_UA_VIEWER",
    Path.home() / "devel/Understand-Anything/understand-anything-plugin/packages/viewer/bin/viewer.mjs",
))
HUNK = re.compile(r"^@@ -\S+ \+(\d+)(?:,(\d+))? @@")


class Viewer:
    def __init__(self, workspace: Workspace) -> None:
        self.workspace = workspace
        self.graph = workspace.path / ".ua/knowledge-graph.json"

    def info(self) -> dict | None:
        try:
            info = json.loads(self.workspace.viewer_info.read_text())
            urllib.request.urlopen(f"{info['origin']}/config.json?token={info['token']}", timeout=2)
        except (OSError, ValueError, KeyError):
            return None
        return info

    def open(self) -> str:
        main_ua = self.workspace.main / ".ua"
        if not self.graph.exists() and (main_ua / "knowledge-graph.json").exists():
            shutil.copytree(main_ua, self.graph.parent, ignore=shutil.ignore_patterns("intermediate", ".trash*"), dirs_exist_ok=True)
            config = self.graph.parent / "config.json"
            config.write_text(json.dumps({**json.loads(config.read_text()), "autoUpdate": True}))
        if not self.graph.exists():
            raise TaskError(f"no graph in {self.graph.parent}: run /understand")
        info = self.info()
        if not info:
            self.workspace.viewer_info.unlink(missing_ok=True)
            opener = f"{Path(sys.executable).parent / 'taskdesk'} open \"$1\" \"$2\""
            log = (self.workspace.viewer_info.parent / f"ua-viewer-{self.workspace.path.name}.log").open("w")
            subprocess.Popen(["node", str(VIEWER), str(self.workspace.path), "--port", "0", "--no-open", *owner()],
                             env={**os.environ, "UA_EDITOR_CMD": opener}, stdout=log, stderr=log,
                             stdin=subprocess.DEVNULL, start_new_session=True)
            for _ in range(50):
                if info := self.info():
                    break
                time.sleep(0.2)
            else:
                raise TaskError("UA viewer did not start")
        return f"{info['origin']}/?token={info['token']}"

    def close(self) -> None:
        subprocess.run(["pkill", "-f", f"[v]iewer\\.mjs {self.workspace.path}( |$)"], check=False)

    def send(self, info: dict, message: dict) -> None:
        request = urllib.request.Request(f"{info['origin']}/control?token={info['token']}", data=json.dumps(message).encode(),
                                         headers={"Content-Type": "application/json"})
        urllib.request.urlopen(request, timeout=2)

    def highlight(self, targets: list[str], related: list[str]) -> dict:
        info = self.info()
        if not info:
            raise TaskError("no dashboard for this worktree: start or resume the task first")
        nodes = json.loads(self.graph.read_text())["nodes"]
        found: dict[str, list[str]] = {"targets": [], "related": [], "missing": []}
        for kind, names in (("targets", targets), ("related", related)):
            for name in names:
                path, _, function = name.rpartition(":") if ":" in name else (name, "", "")
                node = next((n["id"] for n in nodes if n["id"] == name or (
                    n.get("filePath") == path and (n.get("name") == function if function else n["type"] == "file"))), None)
                found[kind if node else "missing"].append(node or name)
        self.send(info, {"type": "highlight", "focus": True, "nodeIds": found["targets"], "related": found["related"]})
        if found["targets"]:
            self.send(info, {"type": "move_to", "nodeId": found["targets"][0]})
        return found

    def show_changes(self, moved_to: str | None = None) -> int:
        info = self.info()
        if not info or not self.graph.exists():
            return 0
        hunks: list[tuple[str, int, int]] = []
        current = ""
        for line in git(self.workspace.path, "diff", "-U0", self.workspace.base).splitlines():
            if line.startswith("+++ b/"):
                current = line[6:]
            elif (hunk := HUNK.match(line)) and not TEST_FILE.search(current):
                start, count = int(hunk[1]), int(hunk[2] or 1)
                hunks.append((current, start, start + max(count - 1, 0)))
        files = {h[0] for h in hunks}
        ids = [n["id"] for n in json.loads(self.graph.read_text())["nodes"] if n.get("filePath") in files and (
            n["type"] == "file" or any(p == n["filePath"] and s <= n.get("lineRange", [0, -1])[1] and e >= n.get("lineRange", [0, -1])[0]
                                       for p, s, e in hunks))]
        self.send(info, {"type": "highlight", "focus": True, "nodeIds": ids})
        if moved_to:
            self.send(info, {"type": "move_to", "nodeId": f"file:{moved_to}"})
        return len(ids)


def owner() -> list[str]:
    pid = os.getppid()
    while pid > 1:
        stat = Path(f"/proc/{pid}/stat").read_text()
        if stat[stat.index("(") + 1:stat.rindex(")")] == "claude":
            return ["--owner-pid", str(pid)]
        pid = int(stat[stat.rindex(")") + 2:].split()[1])
    return []
