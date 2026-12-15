import json
import os
import re
import secrets
import shutil
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

from taskdesk.workspace import TaskError, Workspace

VIEWER = Path(os.environ.get(
    "TASKDESK_UA_VIEWER",
    Path.home() / "devel/Understand-Anything/understand-anything-plugin/packages/viewer/bin/viewer.mjs",
))
# The dashboard as the browser reaches it when the desk proxies it (desk.ua), else 127.0.0.1.
PUBLIC = os.environ.get("TASKDESK_UA_PUBLIC", "").rstrip("/")
LEVELS = ["issue", "unseen", "ok"]
NOTE = re.compile(r"- \*\*L(\d+)(?:-(\d+))?\*\*:?\s*(.*)")
SUB_NOTE = re.compile(r"\s+- (.*)")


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
            with socket.socket() as probe:
                probe.bind(("127.0.0.1", 0))
                port = probe.getsockname()[1]
            token = secrets.token_hex(16)
            self.workspace.viewer_info.write_text(json.dumps({"origin": f"http://127.0.0.1:{port}", "token": token}))
            opener = f"{Path(sys.executable).parent / 'taskdesk'} open \"$1\" \"$2\""
            log = (self.workspace.viewer_info.parent / f"ua-viewer-{self.workspace.path.name}.log").open("w")
            subprocess.Popen(["node", str(VIEWER), str(self.workspace.path), "--port", str(port), "--no-open"],
                             env={**os.environ, "UA_EDITOR_CMD": opener, "UNDERSTAND_ACCESS_TOKEN": token},
                             stdout=log, stderr=log, stdin=subprocess.DEVNULL, start_new_session=True)
            for _ in range(50):
                if info := self.info():
                    break
                time.sleep(0.2)
            else:
                raise TaskError("UA viewer did not start")
        return f"{PUBLIC or info['origin']}/?token={info['token']}"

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
        hunks = self.workspace.hunks()
        files = {h[0] for h in hunks} | {moved_to}
        nodes = json.loads(self.graph.read_text())["nodes"]
        ids = [n["id"] for n in nodes if n.get("filePath") in files and (
            n["type"] == "file" or any(p == n["filePath"] and s <= n.get("lineRange", [0, -1])[1] and e >= n.get("lineRange", [0, -1])[0]
                                       for p, s, e in hunks))]
        file_ids = {n["filePath"]: n["id"] for n in nodes if n["type"] == "file"}
        marks: dict[str, list[list[str]]] = {}
        notes: dict[str, list[list]] = {}
        changes: dict[str, list[dict]] = {}
        outside: dict[str, list[dict]] = {}
        for path, start, end in hunks:
            if path not in marks:
                tsv = self.workspace.review / f"{path}.tsv"
                marks[path] = [line.split("\t", 2) for line in tsv.read_text().splitlines() if "\t" in line] if tsv.exists() else []
                md = self.workspace.review.parent / "ua-notes" / f"{path}.md"
                notes[path], block = [], None
                for line in md.read_text().splitlines() if md.exists() else []:
                    if bullet := NOTE.match(line):
                        block = [int(bullet[1]), int(bullet[2] or bullet[1]), bullet[3]]
                        notes[path].append(block)
                    elif block and (sub := SUB_NOTE.match(line)):
                        block[2] += " · " + sub[1]
                    elif not line[:1].isspace():
                        block = None
            found = sorted((m for m in marks[path] if start <= int(m[0]) <= end), key=lambda m: LEVELS.index(m[1]))
            hunk = {"line": start, "count": end - start + 1, "level": found[0][1] if found else "none",
                    "why": "; ".join(m[2] for m in found if len(m) > 2),
                    "note": " · ".join(n[2] for n in notes[path] if n[0] <= max(start, end) and n[1] >= start)
                    .replace("**", "").replace("`", "")}
            (changes.setdefault(file_ids[path], []) if path in file_ids else outside.setdefault(path, [])).append(hunk)
        self.send(info, {"type": "highlight", "focus": True, "nodeIds": ids, "changes": changes, "outside": outside})
        if moved_to:
            self.send(info, {"type": "move_to", "nodeId": f"file:{moved_to}"})
        return len(ids)

