"""The desk: the web UI and the agent runner in one process.

The browser talks to /api/* (agents, cards, master) and /_taskdesk/* (voice, nvim, diagrams); the runner pushes every
agent event on the /api/stream websocket. The MCP agent_* tools of any Claude session call the same /api/*.
"""

import asyncio
import json
import os
import re
from collections import Counter
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlparse

import httpx
import uvicorn
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.background import BackgroundTask
from starlette.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response, StreamingResponse
from starlette.routing import Route, WebSocketRoute
from starlette.websockets import WebSocket, WebSocketDisconnect

from taskdesk import github, ua
from taskdesk.editor import Editor
from taskdesk.runner import AWAY, VOICE, Agent, Runner
from taskdesk.tasks import Tasks
from taskdesk.workspace import ASKS, FOCUS, REGISTRY, ROOT, TaskError, Workspace, git

USAGE = REGISTRY.parent / "usage.json"
TTYD = os.environ.get("TASKDESK_TTYD", "http://127.0.0.1:7681")
WHISPER = os.environ.get("TASKDESK_STT", "http://127.0.0.1:2022")
LANGUAGE = os.environ.get("TASKDESK_STT_LANGUAGE", "es")
# owner/repo where the task issues live; else each repo's own origin.
ISSUE_REPO = os.environ.get("TASKDESK_ISSUE_REPO")
STATIC = Path(__file__).parent / "static"
# CBM Lens, the browser UI of codebase-memory-mcp (`codebase-memory-mcp daemon start --port=9749`).
LENS = os.environ.get("TASKDESK_LENS", "http://127.0.0.1:9749").rstrip("/")
CARD_TASK = ("/task {number}\n\nTarjeta {url} («{title}»), abierta desde el desk. Haz solo el plan automático del skill: "
             "resumidísimo, con su diagrama, mándalo al master con `report` y espera mi OK.")
CARD_REVIEW = "/pr-review {url}"
# Clicking an Archify node posts its first source file to the desk, which opens it in the task's nvim.
BRIDGE = """<script>(() => {{ const sources = {sources};
document.addEventListener("click", (event) => {{
  const node = event.target.closest && event.target.closest("[data-node-id]");
  const found = node && sources[node.dataset.nodeId];
  if (found && found.length) parent.postMessage({{ taskdesk: "open", path: found[0].path, line: found[0].line || null }}, "*");
}}, true); }})();</script>"""

runner: Runner
client = httpx.AsyncClient(timeout=120)


class Problem(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status


def agent_of(request: Request) -> Agent:
    try:
        return runner.get(request.path_params["run"])
    except TaskError as error:
        raise Problem(404, str(error)) from error


def workspace_of(agent: Agent) -> Workspace:
    if not (task := agent.task):
        raise Problem(409, "esta sesión no tiene tarea (worktree) todavía")
    return Workspace.of(Path(task["worktree"]))


def issue_url(task: dict) -> str | None:
    try:
        slug = ISSUE_REPO or re.sub(r"^.*github\.com[:/]|\.git$", "", git(Path(task["worktree"]), "remote", "get-url", "origin"))
    except TaskError:
        return None
    return f"https://github.com/{slug}/issues/{task['task']}" if str(task.get("task")).isdigit() else None


# --- agents ---

async def agents(request: Request) -> JSONResponse:
    if request.method == "POST":
        body = await request.json()
        cwd = Path(body["cwd"]) if body.get("cwd") else ROOT / body.get("repo", ".")
        if not cwd.is_dir():
            raise Problem(400, f"no existe {cwd}")
        agent = runner.start(body["prompt"], cwd.resolve(), card=body.get("card"), title=body.get("title", ""))
        return JSONResponse({"run": agent.id})
    listed = runner.list(everything="all" in request.query_params)
    for entry in listed:
        ask = ASKS / f"{entry['session']}.json"
        entry["ask"] = json.loads(ask.read_text()) if entry["session"] and ask.exists() else None
        if task := entry["task"]:
            review = Workspace.of(Path(task["worktree"])).review if Path(task["worktree"]).is_dir() else None
            entry["marks"] = Counter(line.split("\t")[1] for tsv in review.rglob("*.tsv") for line in tsv.read_text().splitlines()
                                     if "\t" in line) if review else {}
            entry["issue_url"] = issue_url(task)
            entry["tmux"] = task["tmux"]
    return JSONResponse(listed)


async def say(request: Request) -> JSONResponse:
    runner.say(agent_of(request).id, (await request.json())["text"])
    return JSONResponse({"ok": True})


async def events(request: Request) -> JSONResponse:
    return JSONResponse(agent_of(request).events)


async def read(request: Request) -> JSONResponse:
    return JSONResponse(runner.read(agent_of(request).id, int(request.query_params.get("last", 3))))


async def stop(request: Request) -> JSONResponse:
    await runner.stop(agent_of(request).id, forget=request.url.path.endswith("/forget"))
    return JSONResponse({"ok": True})


async def interrupt(request: Request) -> JSONResponse:
    await runner.interrupt(agent_of(request).id)
    return JSONResponse({"ok": True})


async def show(request: Request) -> JSONResponse:
    FOCUS.write_text(agent_of(request).id)
    return JSONResponse({"ok": True})


async def master(_: Request) -> JSONResponse:
    return JSONResponse({"run": runner.ensure_master().id})


async def prefs(request: Request) -> JSONResponse:
    body = await request.json()
    runner.prefixes = {"away": AWAY if body.get("away") else "", "voice": VOICE if body.get("voice") else ""}
    return JSONResponse({"ok": True})


async def stream(socket: WebSocket) -> None:
    await socket.accept()
    queue = runner.subscribe()
    try:
        while True:
            await socket.send_json(await queue.get())
    except (WebSocketDisconnect, RuntimeError):
        pass
    finally:
        runner.unsubscribe(queue)


# --- cards ---

async def cards(request: Request) -> JSONResponse:
    try:
        found = await github.cards(fresh="fresh" in request.query_params)
    except TaskError as error:
        return JSONResponse({"cards": [], "error": str(error)})
    return JSONResponse({"cards": [{**c, "run": (a := runner.by_card(c["id"])) and a.id} for c in found],
                         "owner": github.OWNER})


async def open_card(request: Request) -> JSONResponse:
    wanted = str((await request.json())["id"]).lstrip("#")
    found = await github.cards()
    matches = [c for c in found if wanted in (c["id"], c["ref"], str(c["number"]))]
    if len(matches) > 1:
        raise Problem(409, f"varias tarjetas son {wanted}: {', '.join(c['id'] for c in matches)}; di cuál")
    if not matches:
        raise Problem(404, f"no encuentro la tarjeta {wanted} entre las tuyas")
    card = matches[0]
    if agent := runner.by_card(card["id"]):
        if request.query_params.get("show"):
            FOCUS.write_text(agent.id)
        return JSONResponse({"run": agent.id, "created": False})
    if card["kind"] == "issue":
        prompt, cwd = CARD_TASK.format(**card), ROOT
    else:
        prompt, cwd = CARD_REVIEW.format(**card), ROOT / card["repo"] if (ROOT / card["repo"] / ".git").exists() else ROOT
    try:
        agent = runner.start(prompt, cwd, card=card["id"], title=f"{card['ref']} {card['title']}")
    except TaskError as error:
        raise Problem(429, str(error)) from error
    if request.query_params.get("show"):
        FOCUS.write_text(agent.id)
    return JSONResponse({"run": agent.id, "created": True})


# --- nvim, review, voice ---

async def changes(request: Request) -> JSONResponse:
    task = agent_of(request).task or {}
    workspace = workspace_of(agent_of(request))
    return JSONResponse(await asyncio.to_thread(Tasks(workspace.path).changes, task["task"]))


async def step(request: Request) -> Response:
    Editor(workspace_of(agent_of(request))).step(int(request.path_params["direction"]), "buffer" in request.query_params)
    return Response(status_code=204)


def cursor(request: Request) -> JSONResponse:
    return JSONResponse(Editor(workspace_of(agent_of(request))).cursor())


async def open_file(request: Request) -> JSONResponse:
    workspace = workspace_of(agent_of(request))
    body = await request.json()
    file = (workspace.path / body["path"]).resolve()
    if not file.is_relative_to(workspace.path) or not file.is_file():
        raise Problem(404, f"no está en el worktree: {body['path']}")
    await asyncio.to_thread(Editor(workspace).open, file, body.get("line"))
    return JSONResponse({"opened": body["path"]})


def shown(request: Request, kind: str) -> dict:
    agent, n = agent_of(request), int(request.path_params["n"])
    event = agent.events[n] if n < len(agent.events) else {}
    if event.get("kind") != kind:
        raise Problem(404, "no hay nada que enseñar aquí")
    return event


async def diagram(request: Request) -> Response:
    event = shown(request, "diagram")
    html = Path(event["path"]).read_text(errors="replace")
    bridge = BRIDGE.format(sources=json.dumps(event.get("sources", {})))
    html = html.replace("</body>", bridge + "</body>", 1) if "</body>" in html else html + bridge
    return HTMLResponse(html, headers={"Content-Security-Policy": "sandbox allow-scripts allow-downloads"})


async def image(request: Request) -> Response:
    return FileResponse(shown(request, "image")["path"], headers={"Content-Security-Policy": "sandbox"})


def _projects(found: object) -> list[dict]:
    if isinstance(found, dict):
        found = found.get("projects") or found.get("items") or []
    return [p for p in found if isinstance(p, dict)] if isinstance(found, list) else []


async def lens(request: Request) -> JSONResponse:
    """The task's worktree in CBM Lens: its codebase-memory project, found by its root, on the architecture view."""
    worktree = str(workspace_of(agent_of(request)).path)
    try:
        process = await asyncio.create_subprocess_exec("codebase-memory-mcp", "cli", "list_projects",
                                                       stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
        out, _ = await asyncio.wait_for(process.communicate(), 15)
        projects = _projects(json.loads(out))
    except (TimeoutError, OSError, ValueError):
        projects = []
    name = next((p.get("name") or p.get("project") for p in projects
                 if worktree in (p.get("root"), p.get("root_path"), p.get("repo_path"), p.get("path"))), None)
    return JSONResponse({"url": f"{LENS}/?project={name}&workspace=architecture" if name else f"{LENS}/", "project": name})


async def understand(request: Request) -> Response:
    """Understand Anything: the repos with a graph, or one repo's dashboard (started on demand)."""
    if "repo" not in request.path_params:
        return JSONResponse(ua.repos())
    try:
        target = await asyncio.to_thread(ua.url, Path(request.path_params["repo"]).name)
    except TaskError as error:
        return Response(str(error), status_code=404)
    return RedirectResponse(target)


async def pending(request: Request) -> Response:
    question = ASKS / f"{Path(request.path_params['session']).name}.json"
    if request.method == "POST":
        question.with_suffix(".answer").write_text((await request.json())["answer"])
        return Response(status_code=204)
    return JSONResponse(json.loads(question.read_text()) if question.exists() else {})


async def usage(_: Request) -> JSONResponse:
    return JSONResponse(json.loads(USAGE.read_text()).get("rate_limits", {}) if USAGE.exists() else {})


async def focus(_: Request) -> JSONResponse:
    return JSONResponse({"run": FOCUS.read_text(), "at": FOCUS.stat().st_mtime} if FOCUS.exists() else {})


async def config(_: Request) -> JSONResponse:
    return JSONResponse({"ttyd": TTYD, "root": str(ROOT), "owner": github.OWNER})


async def transcribe(request: Request) -> JSONResponse:
    form = await request.form()
    audio = form["audio"]
    answer = await client.post(f"{WHISPER}/v1/audio/transcriptions", data={"model": "whisper-1", "language": LANGUAGE},
                               files={"file": ("speech.webm", await audio.read(), audio.content_type)})
    answer.raise_for_status()
    return JSONResponse({"text": answer.json()["text"].strip()})


async def problem(_: Request, error: Problem) -> JSONResponse:
    return JSONResponse({"error": str(error)}, error.status)


async def task_error(_: Request, error: TaskError) -> JSONResponse:
    return JSONResponse({"error": str(error)}, 400)


@asynccontextmanager
async def lifespan(_: Starlette):
    global runner
    runner = Runner()
    yield
    for agent in list(runner.agents.values()):
        if agent.loop:
            agent.loop.cancel()


app = Starlette(lifespan=lifespan, exception_handlers={Problem: problem, TaskError: task_error}, routes=[
    Route("/", lambda _: RedirectResponse("/_taskdesk/desk.html")),
    Route("/api/agents", agents, methods=["GET", "POST"]),
    Route("/api/agents/{run}/say", say, methods=["POST"]),
    Route("/api/agents/{run}/events", events),
    Route("/api/agents/{run}/read", read),
    Route("/api/agents/{run}/stop", stop, methods=["POST"]),
    Route("/api/agents/{run}/forget", stop, methods=["POST"]),
    Route("/api/agents/{run}/interrupt", interrupt, methods=["POST"]),
    Route("/api/agents/{run}/show", show, methods=["POST"]),
    Route("/api/master", master, methods=["POST"]),
    Route("/api/prefs", prefs, methods=["POST"]),
    Route("/api/cards", cards),
    Route("/api/cards/open", open_card, methods=["POST"]),
    WebSocketRoute("/api/stream", stream),
    Route("/_taskdesk/config", config),
    Route("/_taskdesk/stt", transcribe, methods=["POST"]),
    Route("/_taskdesk/focus", focus),
    Route("/_taskdesk/usage", usage),
    Route("/_taskdesk/ask/{session}", pending, methods=["GET", "POST"]),
    Route("/_taskdesk/cursor/{run}", cursor),
    Route("/_taskdesk/changes/{run}", changes, methods=["POST"]),
    Route("/_taskdesk/step/{run}/{direction}", step, methods=["POST"]),
    Route("/_taskdesk/open/{run}", open_file, methods=["POST"]),
    Route("/_taskdesk/lens/{run}", lens),
    Route("/_taskdesk/ua", understand),
    Route("/_taskdesk/ua/{repo}", understand),
    Route("/_taskdesk/diagram/{run}/{n:int}", diagram),
    Route("/_taskdesk/image/{run}/{n:int}", image),
    Route("/_taskdesk/{name:path}", lambda r: FileResponse(STATIC / Path(r.path_params["name"]).name,
                                                           headers={"Cache-Control": "no-cache"})),
])

# With TASKDESK_UA_PUBLIC a single host (no {port}), the desk proxies the dashboards on it, picking the viewer by its
# token: ?token= on the page, then a cookie for its assets (the dashboard uses absolute paths, so no path prefix).
UA_HOST = urlparse(ua.PUBLIC).hostname if ua.PUBLIC and "{port}" not in ua.PUBLIC else None
HOP = {"host", "connection", "keep-alive", "transfer-encoding", "upgrade", "content-length", "content-encoding"}


async def ua_proxy(request: Request) -> Response:
    token = request.query_params.get("token") or request.cookies.get("ua")
    infos = []
    for state in ua.STATE.glob("*.json"):
        try:
            infos.append(json.loads(state.read_text()))
        except (OSError, ValueError):
            pass
    info = next((i for i in infos if token and i.get("token") == token), None)
    if not info:
        return Response("no dashboard for this token", 404)
    upstream = await client.send(client.build_request(
        request.method, f"{info['origin']}{request.url.path}", params=request.query_params, content=await request.body(),
        headers={k: v for k, v in request.headers.items() if k.lower() not in HOP}, timeout=httpx.Timeout(None),
    ), stream=True)
    response = StreamingResponse(upstream.aiter_raw(), upstream.status_code,
                                 {k: v for k, v in upstream.headers.items() if k.lower() not in HOP},
                                 background=BackgroundTask(upstream.aclose))
    response.set_cookie("ua", token, httponly=True, secure=True, samesite="lax")
    return response


ua_app = Starlette(routes=[Route("/{path:path}", ua_proxy, methods=["GET", "POST", "HEAD"])])


async def by_host(scope, receive, send):
    host = dict(scope.get("headers") or []).get(b"host", b"").decode().split(":")[0]
    await (ua_app if UA_HOST and host == UA_HOST else app)(scope, receive, send)


def serve() -> None:
    uvicorn.run(by_host, host=os.environ.get("TASKDESK_HOST", "127.0.0.1"), port=int(os.environ.get("TASKDESK_PORT", "4830")),
                timeout_graceful_shutdown=2)
