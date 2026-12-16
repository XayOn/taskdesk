"""One Understand Anything dashboard per repo, opened on its own from the desk.

It reads the repo's main checkout graph (`.ua/knowledge-graph.json`, made by /understand), never a task's
worktree, and gets no editor command: it doesn't follow tasks, reload on edits or open files in nvim.
"""

import json
import os
import secrets
import socket
import subprocess
import time
import urllib.request
from pathlib import Path

from taskdesk.workspace import ROOT, TaskError

VIEWER = Path(os.environ.get(
    "TASKDESK_UA_VIEWER",
    Path.home() / "devel/Understand-Anything/understand-anything-plugin/packages/viewer/bin/viewer.mjs",
))
STATE = Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local/state")) / "taskdesk/ua"
# How the browser reaches the dashboards when they are not on 127.0.0.1: «https://ua.example/{port}».
PUBLIC = os.environ.get("TASKDESK_UA_PUBLIC", "")


def repos() -> list[str]:
    """Repos under ROOT with a graph."""
    return sorted(p.parent.parent.name for p in ROOT.glob("*/.ua/knowledge-graph.json"))


def _alive(info: dict) -> bool:
    try:
        urllib.request.urlopen(f"{info['origin']}/config.json?token={info['token']}", timeout=2)
    except (OSError, KeyError):
        return False
    return True


def url(repo: str) -> str:
    """The repo's dashboard, started if it isn't running."""
    if repo not in repos():
        raise TaskError(f"no Understand Anything graph in {ROOT / repo}: run /understand there")
    STATE.mkdir(parents=True, exist_ok=True)
    state = STATE / f"{repo}.json"
    try:
        info = json.loads(state.read_text())
    except (OSError, ValueError):
        info = {}
    if not _alive(info):
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        info = {"origin": f"http://127.0.0.1:{port}", "port": port, "token": secrets.token_hex(16)}
        state.write_text(json.dumps(info))
        env = {k: v for k, v in os.environ.items() if k != "UA_EDITOR_CMD"}
        with (STATE / f"{repo}.log").open("w") as log:
            subprocess.Popen(["node", str(VIEWER), str(ROOT / repo), "--port", str(port), "--no-open"],
                             env={**env, "UNDERSTAND_ACCESS_TOKEN": info["token"]},
                             stdout=log, stderr=log, stdin=subprocess.DEVNULL, start_new_session=True)
        for _ in range(50):
            if _alive(info):
                break
            time.sleep(0.2)
        else:
            raise TaskError(f"Understand Anything did not start for {repo}: see {STATE / f'{repo}.log'}")
    origin = PUBLIC.format(port=info["port"]).rstrip("/") if PUBLIC else info["origin"]
    return f"{origin}/?token={info['token']}"
