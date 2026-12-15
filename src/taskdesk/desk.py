import asyncio
import json
import os
import re
from urllib.parse import urlparse
from collections import Counter
from pathlib import Path

import httpx
import uvicorn
import websockets
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.background import BackgroundTask
from starlette.responses import FileResponse, JSONResponse, RedirectResponse, Response, StreamingResponse
from starlette.routing import Route, WebSocketRoute
from starlette.websockets import WebSocket, WebSocketDisconnect

from taskdesk.editor import Editor
from taskdesk.tasks import Tasks
from taskdesk.viewer import PUBLIC, Viewer
from taskdesk.workspace import ASKS, FOCUS, MONITOR, REGISTRY, ROOT, RUNTIME, TaskError, Workspace, git

MASTER = REGISTRY.parent / "master"
USAGE = REGISTRY.parent / "usage.json"
HIDDEN = REGISTRY.parent / "hidden"
MASTER_PROMPT = (
    "Eres la sesión maestra de taskdesk. No programas, coordinas las demás sesiones con agent_list, agent_start, "
    "agent_say, agent_read y agent_show (para llevarme a una sesión) del MCP taskdesk; para empezar una tarea usa agent_start con el repo y el prompt «/task N». "
    "Te llegarán mensajes «[aviso]» cuando otra sesión acabe un turno: cuéntamelo en una frase y dime si necesita algo "
    "de mí. Ahora espera mi primera instrucción sin hacer nada.")
TTYD = os.environ.get("TASKDESK_TTYD", "http://127.0.0.1:7681")
WHISPER = os.environ.get("TASKDESK_STT", "http://127.0.0.1:2022")
LANGUAGE = os.environ.get("TASKDESK_STT_LANGUAGE", "es")
# owner/repo where the task issues live; else each repo's own origin.
ISSUE_REPO = os.environ.get("TASKDESK_ISSUE_REPO")
STATIC = Path(__file__).parent / "static"
BAR = b'<script src="/_taskdesk/bar.js"></script></body>'
HOP = {"host", "content-length", "transfer-encoding", "connection", "accept-encoding", "content-encoding"}

client = httpx.AsyncClient(timeout=120)


async def sessions(_: Request) -> JSONResponse:
    entries = [json.loads(p.read_text()) for p in sorted(REGISTRY.glob("*.json"), key=lambda p: -p.stat().st_mtime)]
    entries = [e for e in entries if Path(e["worktree"]).is_dir()]
    for entry in entries:
        workspace = Workspace.of(Path(entry["worktree"]))
        entry["marks"] = Counter(line.split("\t")[1] for tsv in workspace.review.rglob("*.tsv")
                                 for line in tsv.read_text().splitlines() if "\t" in line)
        try:
            slug = ISSUE_REPO or re.sub(r"^.*github\.com[:/]|\.git$", "", git(workspace.main, "remote", "get-url", "origin"))
            entry["issue_url"] = f"https://github.com/{slug}/issues/{entry['task']}" if str(entry.get("task")).isdigit() else None
        except TaskError:
            entry["issue_url"] = None
        try:
            entry["ua_url"] = await asyncio.to_thread(Viewer(workspace).open)
        except TaskError as error:
            entry["ua_url"], entry["ua_error"] = None, str(error)
    return JSONResponse({"sessions": entries, "ttyd": TTYD, "root": str(ROOT),
                         "master": MASTER.read_text() if MASTER.exists() else None,
                         "asks": {p.stem: json.loads(p.read_text()) for p in ASKS.glob("*.json")},
                         "hidden": HIDDEN.read_text().split() if HIDDEN.exists() else []})


async def forget(request: Request) -> JSONResponse:
    """Drop a session from the desk; its worktree, branch and Agent Monitor history stay."""
    session = request.path_params["session"]
    (REGISTRY / f"{Path(session).name}.json").unlink(missing_ok=True)
    with HIDDEN.open("a") as hidden:
        hidden.write(session + "\n")
    return JSONResponse({"ok": True})


async def usage(_: Request) -> JSONResponse:
    return JSONResponse(json.loads(USAGE.read_text()).get("rate_limits", {}) if USAGE.exists() else {})


async def focus(_: Request) -> JSONResponse:
    return JSONResponse({"session": FOCUS.read_text(), "at": FOCUS.stat().st_mtime} if FOCUS.exists() else {})


async def changes(request: Request) -> JSONResponse:
    entry = json.loads((REGISTRY / f"{request.path_params['session']}.json").read_text())
    return JSONResponse(await asyncio.to_thread(Tasks(Path(entry["worktree"])).changes, entry["task"]))


async def step(request: Request) -> Response:
    entry = json.loads((REGISTRY / f"{request.path_params['session']}.json").read_text())
    Editor(Workspace.of(Path(entry["worktree"]))).step(int(request.path_params["direction"]), "buffer" in request.query_params)
    return Response(status_code=204)


async def pending(request: Request) -> Response:
    question = ASKS / f"{request.path_params['session']}.json"
    if request.method == "POST":
        question.with_suffix(".answer").write_text((await request.json())["answer"])
        return Response(status_code=204)
    return JSONResponse(json.loads(question.read_text()) if question.exists() else {})


def cursor(request: Request) -> JSONResponse:
    entry = json.loads((REGISTRY / f"{request.path_params['session']}.json").read_text())
    return JSONResponse(Editor(Workspace.of(Path(entry["worktree"]))).cursor())


def follow(request: Request) -> Response:
    file = Path(request.query_params["file"])
    workspace = Workspace.of(file.parent)
    Viewer(workspace).show_changes(moved_to=str(file.relative_to(workspace.path)))
    return Response(status_code=204)


async def transcribe(request: Request) -> JSONResponse:
    form = await request.form()
    audio = form["audio"]
    answer = await client.post(f"{WHISPER}/v1/audio/transcriptions", data={"model": "whisper-1", "language": LANGUAGE},
                               files={"file": ("speech.webm", await audio.read(), audio.content_type)})
    answer.raise_for_status()
    return JSONResponse({"text": answer.json()["text"].strip()})


async def master(request: Request) -> RedirectResponse:
    known = MASTER.read_text() if MASTER.exists() else None
    runs = (await client.get(f"{MONITOR}/api/run")).raise_for_status().json()["items"]
    if not any(r.get("sessionId") == known and r["status"] in ("spawning", "running") for r in runs):
        body = {"cwd": str(ROOT), "mode": "conversation", "permissionMode": "bypassPermissions"}
        body |= {"resumeSessionId": known} if known else {"prompt": MASTER_PROMPT}
        run = (await client.post(f"{MONITOR}/api/run", json=body)).raise_for_status().json()["id"]
        while not known:
            await asyncio.sleep(1)
            known = (await client.get(f"{MONITOR}/api/run/{run}")).json().get("sessionId")
        MASTER.write_text(known)
    call = "&call=1" if "call" in request.query_params else ""
    return RedirectResponse(f"/_taskdesk/desk.html?session={known}&master=1{call}")


async def monitor(request: Request) -> Response:
    answer = await client.request(
        request.method, f"{MONITOR}{request.url.path}", params=request.query_params, content=await request.body(),
        headers={k: v for k, v in request.headers.items() if k not in HOP})
    body = answer.content
    if answer.headers.get("content-type", "").startswith("text/html"):
        body = body.replace(b"</body>", BAR, 1)
    return Response(body, answer.status_code, {k: v for k, v in answer.headers.items() if k not in HOP})


async def monitor_socket(socket: WebSocket) -> None:
    await socket.accept()
    async with websockets.connect(f"{MONITOR.replace('http', 'ws', 1)}/ws",
                                  additional_headers={"Origin": MONITOR}) as upstream:
        async def down() -> None:
            async for message in upstream:
                await socket.send_text(message if isinstance(message, str) else message.decode())

        async def up() -> None:
            while True:
                await upstream.send(await socket.receive_text())

        tasks = [asyncio.create_task(down()), asyncio.create_task(up())]
        try:
            await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        except WebSocketDisconnect:
            pass
        for task in tasks:
            task.cancel()


async def ua(request: Request) -> Response:
    """A UA viewer, chosen by its token: from ?token= on the page, then from the cookie for its assets."""
    token = request.query_params.get("token") or request.cookies.get("ua")
    infos = (json.loads(p.read_text()) for p in RUNTIME.glob("ua-viewer-*.json"))
    info = next((i for i in infos if token and i.get("token") == token), None)
    if not info:
        return Response("no dashboard for this token", 404)
    upstream = await client.send(client.build_request(
        request.method, f"{info['origin']}{request.url.path}", params=request.query_params, content=await request.body(),
        headers={k: v for k, v in request.headers.items() if k not in HOP}, timeout=httpx.Timeout(None)), stream=True)
    response = StreamingResponse(upstream.aiter_raw(), upstream.status_code,
                                 {k: v for k, v in upstream.headers.items() if k not in HOP},
                                 background=BackgroundTask(upstream.aclose))
    response.set_cookie("ua", token, httponly=True, secure=True, samesite="lax")
    return response


ua_app = Starlette(routes=[Route("/{path:path}", ua, methods=["GET", "POST"])])
UA_HOST = urlparse(PUBLIC).hostname


async def by_host(scope, receive, send) -> None:
    host = dict(scope.get("headers", [])).get(b"host", b"").decode().split(":")[0]
    await (ua_app if UA_HOST and host == UA_HOST else app)(scope, receive, send)


app = Starlette(routes=[
    Route("/_taskdesk/sessions", sessions),
    Route("/_taskdesk/stt", transcribe, methods=["POST"]),
    Route("/_taskdesk/master", master),
    Route("/_taskdesk/focus", focus),
    Route("/_taskdesk/usage", usage),
    Route("/_taskdesk/follow", follow),
    Route("/_taskdesk/cursor/{session}", cursor),
    Route("/_taskdesk/ask/{session}", pending, methods=["GET", "POST"]),
    Route("/_taskdesk/changes/{session}", changes, methods=["POST"]),
    Route("/_taskdesk/step/{session}/{direction}", step, methods=["POST"]),
    Route("/_taskdesk/forget/{session}", forget, methods=["POST"]),
    Route("/_taskdesk/{name:path}", lambda r: FileResponse(STATIC / Path(r.path_params["name"]).name,
                                                           headers={"Cache-Control": "no-cache"})),
    WebSocketRoute("/ws", monitor_socket),
    Route("/{path:path}", monitor, methods=["GET", "POST", "PUT", "PATCH", "DELETE"]),
])


def serve() -> None:
    uvicorn.run(by_host, host=os.environ.get("TASKDESK_HOST", "127.0.0.1"), port=int(os.environ.get("TASKDESK_PORT", "4830")),
                timeout_graceful_shutdown=2)
