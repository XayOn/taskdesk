import json
import os

import httpx

from taskdesk.workspace import FOCUS, MONITOR, REGISTRY, ROOT

LIVE = {"spawning", "running"}


class Agents:
    def __init__(self) -> None:
        self.http = httpx.Client(base_url=MONITOR, timeout=30)

    def list(self) -> list[dict]:
        tasks = {entry["session_id"]: entry for entry in (json.loads(p.read_text()) for p in REGISTRY.glob("*.json"))}
        runs = self.http.get("/api/run").raise_for_status().json()["items"]
        names = {s["id"]: s.get("name") for s in self.http.get("/api/sessions", params={"limit": 100}).json()["sessions"]}
        return [{"run": run["id"], "session": run.get("sessionId"), "name": names.get(run.get("sessionId")),
                 "cwd": run.get("cwd"), "status": run["status"],
                 "task": f"{tasks[run['sessionId']]['repo']}#{tasks[run['sessionId']]['task']}"
                 if run.get("sessionId") in tasks else None}
                for run in runs if run["status"] in LIVE and run.get("sessionId") != os.environ.get("CLAUDE_CODE_SESSION_ID")]

    def start(self, prompt: str, repo: str) -> str:
        body = {"prompt": prompt, "cwd": str(ROOT / repo), "mode": "conversation", "permissionMode": "bypassPermissions"}
        return self.http.post("/api/run", json=body).raise_for_status().json()["id"]

    def say(self, run: str, text: str) -> None:
        self.http.post(f"/api/run/{run}/message", json={"text": text}).raise_for_status()

    def show(self, session: str) -> None:
        FOCUS.write_text(session)

    def read(self, run: str, last: int) -> list[str]:
        envelopes = self.http.get(f"/api/run/{run}", params={"envelopes": 1}).raise_for_status().json()["envelopes"]
        said = [block["text"] for envelope in envelopes if envelope.get("type") == "assistant"
                for block in envelope["message"]["content"] if block.get("type") == "text"]
        return said[-last:]
