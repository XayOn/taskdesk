"""agent_* MCP tools: a thin client of the runner, which lives in the desk process (taskdesk desk)."""

from __future__ import annotations

import os

import httpx

from taskdesk.workspace import TaskError

DESK = os.environ.get("TASKDESK_URL", f"http://127.0.0.1:{os.environ.get('TASKDESK_PORT', '4830')}")


class Agents:
    def __init__(self) -> None:
        self.http = httpx.Client(base_url=DESK, timeout=30)

    def _call(self, method: str, path: str, **kwargs) -> dict | list:
        try:
            answer = self.http.request(method, path, **kwargs)
        except httpx.ConnectError as error:
            raise TaskError(f"el desk no responde en {DESK}: arráncalo con `taskdesk desk`") from error
        if answer.status_code >= 400:
            raise TaskError(answer.json().get("error", answer.text) if answer.headers.get("content-type", "").startswith(
                "application/json") else answer.text)
        return answer.json()

    def list(self) -> list[dict]:
        me = os.environ.get("CLAUDE_CODE_SESSION_ID")
        return [{"run": a["run"], "session": a["session"], "label": a["label"], "cwd": a["cwd"], "status": a["status"],
                 "card": a["card"], "task": f"{a['task']['repo']}#{a['task']['task']}" if a["task"] else None}
                for a in self._call("GET", "/api/agents") if not a["master"] and a["session"] != me]

    def start(self, prompt: str, repo: str, card: str | None = None) -> str:
        return self._call("POST", "/api/agents", json={"prompt": prompt, "repo": repo, "card": card})["run"]

    def card(self, card: str) -> dict:
        return self._call("POST", "/api/cards/open", params={"show": 1}, json={"id": card})

    def say(self, run: str, text: str) -> None:
        self._call("POST", f"/api/agents/{run}/say", json={"text": text})

    def show(self, run: str) -> None:
        self._call("POST", f"/api/agents/{run}/show")

    def read(self, run: str, last: int) -> list[str]:
        return self._call("GET", f"/api/agents/{run}/read", params={"last": last})
