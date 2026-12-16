"""The agent runner: Claude Code sessions driven with the Claude Agent SDK, inside the desk process.

Each agent is one ClaudeSDKClient with the `claude_code` system prompt and every settings source (the user's
~/.claude: CLAUDE.md, plugins, MCP servers), plus the in-process `desk` tools `report` and `show`. Agents survive a
desk restart: their session id is kept and the next message resumes it.
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from claude_agent_sdk import (
    AssistantMessage,
    ClaudeAgentOptions,
    ClaudeSDKClient,
    ResultMessage,
    SystemMessage,
    TextBlock,
    ThinkingBlock,
    ToolResultBlock,
    ToolUseBlock,
    UserMessage,
    create_sdk_mcp_server,
    tool,
)

from taskdesk.editor import Editor
from taskdesk.workspace import REGISTRY, ROOT, TaskError, Workspace

RUNS = REGISTRY.parent / "runs"
LIMIT = int(os.environ.get("TASKDESK_MAX_AGENTS", "5"))
LIVE = {"starting", "working", "idle"}
DESK_PROMPT = (
    "Tu conversación se ve en el desk de taskdesk, una web que solo enseña tu texto (markdown), diagramas e imágenes; "
    "el razonamiento y las herramientas quedan plegados. Para enseñar un diagrama de Archify (HTML) o una imagen, "
    "llama a la herramienta `show` del servidor `desk` con su ruta. Para mandar el plan de una tarjeta al master, "
    "usa `report`.\n\n"
    "Herramientas para el código, en este orden: para orientarte (dónde está algo, quién llama a qué, el impacto de un "
    "cambio) codebase-memory (search_graph, trace_path, get_code_snippet, detect_changes); para las referencias exactas "
    "de un símbolo justo antes de cambiarlo, la herramienta LSP o Serena (find_referencing_symbols); para editar una "
    "función o clase entera, las herramientas simbólicas de Serena (replace_symbol_body, insert_after_symbol, "
    "rename_symbol) y Edit para cambios de unas líneas; Grep solo para texto exacto; para salidas grandes (logs, tests, "
    "JSON, páginas web) context-mode (ctx_execute, ctx_search). Tras cada edición mira los diagnósticos del LSP.")
# Serena's basic tools duplicate Claude Code's own (its docs say to turn them off in a harness); only the symbolic ones stay.
SERENA = os.environ.get("TASKDESK_SERENA_SERVER", "serena")
SERENA_BASIC = ("search_for_pattern", "replace_content", "replace_regex", "list_dir", "find_file", "read_file",
                "create_text_file", "execute_shell_command")
# Prefixes the desk puts before what it sends: «me voy» mode, and a voice call (short spoken answers).
AWAY = ("[no tengo el PC delante: no me cuentes cambios de código ni menciones ficheros; resume solo lo funcional y "
        "nombra funciones muy de pasada] ")
VOICE = ("[llamada de voz: contesta hablado, una o dos frases, menos de 150 caracteres; sin listas, markdown, rutas ni "
         "código; si necesitas detalle, dilo corto y ofrece escribirlo; si preguntas con ask, opciones de 3 a 5 palabras; "
         "siempre en este orden: una marca de estado (✅ ⚠️ ❌ ⏳ ❓), qué ha pasado, y ➡️ lo siguiente] ")
MASTER_PROMPT = (
    "Eres la sesión maestra de taskdesk. No programas: coordinas las demás sesiones con agent_list, agent_start, "
    "agent_say, agent_read y agent_show (para llevarme a una sesión) del MCP taskdesk; para empezar una tarea usa "
    "card_open con su número, que abre la sesión de esa tarjeta (o la crea) y me la enseña en el desk; úsalo también "
    "para «ve a la N». agent_start solo para lo que no es una tarjeta. Te llegarán mensajes «[aviso]» cuando otra "
    "sesión acabe un turno: "
    "cuéntamelo en una frase y dime si necesita algo de mí. Te llegarán mensajes «[plan]» cuando una sesión abra una "
    "tarjeta: dímelo en una frase, «el plan para #N es…», y recuérdame que espera mi OK en su sesión. "
    "Ahora espera mi primera instrucción sin hacer nada.")


def _append(file: Path, line: str) -> None:
    with file.open("a") as handle:
        handle.write(line + "\n")


def _short(value: Any, size: int = 160) -> str:
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    return text if len(text) <= size else text[: size - 1] + "…"


@dataclass
class Agent:
    id: str
    cwd: str
    session: str | None = None
    status: str = "starting"
    master: bool = False
    card: str | None = None
    title: str = ""
    created: float = field(default_factory=time.time)
    hidden: bool = False
    ide_port: int | None = None
    events: list[dict] = field(default_factory=list, repr=False)
    inbox: asyncio.Queue = field(default_factory=asyncio.Queue, repr=False)
    loop: asyncio.Task | None = field(default=None, repr=False)
    client: ClaudeSDKClient | None = field(default=None, repr=False)
    reconnect: bool = field(default=False, repr=False)

    META = ("id", "cwd", "session", "status", "master", "card", "title", "created", "hidden", "ide_port")

    def meta(self) -> dict:
        return {k: getattr(self, k) for k in self.META}

    @property
    def task(self) -> dict | None:
        """The registry entry that /task wrote for this session (worktree, tmux, nvim socket), if any."""
        entry = REGISTRY / f"{self.session}.json"
        return json.loads(entry.read_text()) if self.session and entry.exists() else None

    @property
    def label(self) -> str:
        task = self.task
        return f"{task['repo']} #{task['task']}" if task else self.card or self.title or Path(self.cwd).name


class Runner:
    def __init__(self) -> None:
        self.agents: dict[str, Agent] = {}
        self.listeners: set[asyncio.Queue] = set()
        # What the desk tells agents with each notice: «me voy» (away) and whether a call is on (voice).
        self.prefixes = {"away": "", "voice": ""}
        RUNS.mkdir(parents=True, exist_ok=True)
        for meta in sorted(RUNS.glob("*.json")):
            agent = Agent(**{k: v for k, v in json.loads(meta.read_text()).items() if k in Agent.META})
            if agent.status in LIVE:
                agent.status = "idle"
            log = meta.with_suffix(".jsonl")
            agent.events = [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []
            self.agents[agent.id] = agent

    # --- public API (desk routes and MCP agent_* tools) ---

    def list(self, everything: bool = False) -> list[dict]:
        shown = [a for a in self.agents.values() if everything or (not a.hidden and (a.status in LIVE or a.master))]
        return [{**a.meta(), "run": a.id, "label": a.label, "connected": a.client is not None, "task": a.task,
                 "tools": tool_counts(a.events),
                 "last": next((e["text"] for e in reversed(a.events) if e["kind"] == "text"), "")}
                for a in sorted(shown, key=lambda a: a.created)]

    def get(self, run: str) -> Agent:
        agent = self.agents.get(run) or next((a for a in self.agents.values() if a.session == run), None)
        if not agent:
            raise TaskError(f"no agent {run}")
        return agent

    def by_card(self, card: str) -> Agent | None:
        return next((a for a in self.agents.values() if a.card == card and not a.hidden), None)

    @property
    def master(self) -> Agent | None:
        return next((a for a in self.agents.values() if a.master and not a.hidden), None)

    def start(self, prompt: str, cwd: Path, card: str | None = None, title: str = "", master: bool = False) -> Agent:
        busy = [a for a in self.agents.values() if a.loop and not a.loop.done() and not a.master]
        if not master and len(busy) >= LIMIT:
            raise TaskError(f"ya hay {LIMIT} agentes en marcha: para uno o espera")
        agent = Agent(id=uuid.uuid4().hex[:8], cwd=str(cwd), card=card, title=title or prompt[:80], master=master)
        self.agents[agent.id] = agent
        self._save(agent)
        self.say(agent.id, prompt)
        return agent

    def ensure_master(self) -> Agent:
        agent = self.master
        if not agent:
            return self.start(MASTER_PROMPT, ROOT, title="Maestra", master=True)
        self._connect(agent)
        return agent

    def say(self, run: str, text: str) -> Agent:
        agent = self.get(run)
        self._connect(agent)
        agent.inbox.put_nowait(text)
        return agent

    def read(self, run: str, last: int = 3) -> list[str]:
        return [e["text"] for e in self.get(run).events if e["kind"] == "text"][-last:]

    async def stop(self, run: str, forget: bool = False) -> None:
        agent = self.get(run)
        if agent.loop:
            agent.loop.cancel()
        agent.status, agent.hidden = "stopped", agent.hidden or forget
        self._save(agent)
        self._broadcast({"agent": agent.id, "status": agent.status})

    async def interrupt(self, run: str) -> None:
        agent = self.get(run)
        if agent.client:
            await agent.client.interrupt()

    def subscribe(self) -> asyncio.Queue:
        queue: asyncio.Queue = asyncio.Queue()
        self.listeners.add(queue)
        return queue

    def unsubscribe(self, queue: asyncio.Queue) -> None:
        self.listeners.discard(queue)

    # --- the agent loop ---

    def _connect(self, agent: Agent) -> None:
        if agent.loop and not agent.loop.done():
            return
        agent.hidden = False
        agent.loop = asyncio.get_running_loop().create_task(self._run(agent))

    def _options(self, agent: Agent) -> ClaudeAgentOptions:
        env = {"CLAUDE_CODE_SSE_PORT": str(agent.ide_port), "ENABLE_IDE_INTEGRATION": "true"} if agent.ide_port else {}
        return ClaudeAgentOptions(
            cwd=agent.cwd, resume=agent.session, permission_mode="bypassPermissions",
            system_prompt={"type": "preset", "preset": "claude_code", "append": DESK_PROMPT},
            mcp_servers={"desk": self._tools(agent)}, cli_path=shutil.which("claude"), env=env,
            disallowed_tools=[f"mcp__{SERENA}__{name}" for name in SERENA_BASIC],
            stderr=lambda line: _append(RUNS / f"{agent.id}.stderr", line))

    async def _run(self, agent: Agent) -> None:
        try:
            while True:
                agent.reconnect = False
                async with ClaudeSDKClient(self._options(agent)) as client:
                    agent.client = client
                    self._status(agent, "idle")
                    while not agent.reconnect:
                        text = await agent.inbox.get()
                        self._status(agent, "working")
                        self._event(agent, {"kind": "user", "text": text})
                        await client.query(text)
                        async for message in client.receive_response():
                            self._record(agent, message)
                        self._status(agent, "idle")
                        self._follow_ide(agent)
                agent.client = None
        except asyncio.CancelledError:
            raise
        except Exception as error:  # noqa: BLE001 - shown to the user, the loop ends
            self._event(agent, {"kind": "error", "text": f"{type(error).__name__}: {error}"})
            self._status(agent, "error")
        finally:
            agent.client = None

    def _follow_ide(self, agent: Agent) -> None:
        """Once /task has a worktree, reconnect (resuming) with the task nvim's claudecode.nvim port."""
        if not (task := agent.task):
            return
        try:
            port = Editor(Workspace.of(Path(task["worktree"]))).ide_port()
        except TaskError:
            return
        if port and port != agent.ide_port:
            agent.ide_port, agent.reconnect = port, True
            self._save(agent)

    def _record(self, agent: Agent, message: Any) -> None:
        if isinstance(message, SystemMessage) and message.subtype == "init":
            agent.session = message.data.get("session_id") or agent.session
            self._save(agent)
        elif isinstance(message, AssistantMessage):
            nested = message.parent_tool_use_id is not None
            for block in message.content:
                if isinstance(block, TextBlock) and block.text.strip():
                    self._event(agent, {"kind": "step" if nested else "text", "text": block.text})
                elif isinstance(block, ThinkingBlock) and block.thinking.strip():
                    self._event(agent, {"kind": "thinking", "text": block.thinking})
                elif isinstance(block, ToolUseBlock):
                    self._event(agent, {"kind": "tool", "name": block.name, "text": _short(block.input)})
        elif isinstance(message, UserMessage) and isinstance(message.content, list):
            for block in message.content:
                if isinstance(block, ToolResultBlock):
                    content = block.content if isinstance(block.content, str) else " ".join(
                        c.get("text", "") for c in block.content or [] if isinstance(c, dict))
                    self._event(agent, {"kind": "result_tool", "text": _short(content, 300), "error": bool(block.is_error)})
        elif isinstance(message, ResultMessage):
            agent.session = message.session_id or agent.session
            self._save(agent)
            self._event(agent, {"kind": "done", "error": message.is_error, "cost": message.total_cost_usd})
            master = self.master
            if master and not agent.master:
                self.say(master.id, f"{self.prefixes['away']}{self.prefixes['voice']}[aviso] {agent.label} (run {agent.id}) "
                                    f"ha acabado su turno: {_short(message.result or '', 500)}")

    def _tools(self, agent: Agent):
        @tool("report", "Manda al master (que me lo dice por voz y en su chat) un informe corto: el plan de una tarjeta "
                        "(como mucho 5 líneas). `diagram`: ruta opcional a un HTML de Archify que lo acompaña.",
              {"type": "object", "properties": {"text": {"type": "string"}, "diagram": {"type": "string"}},
               "required": ["text"]})
        async def report(args: dict) -> dict:
            self._event(agent, {"kind": "report", "text": args["text"]})
            shown = self._show(agent, args["diagram"], "Plan") if args.get("diagram") else None
            master = self.ensure_master()
            if shown:
                self._event(master, {**shown, "from": agent.id})
            self.say(master.id, f"{self.prefixes['away']}{self.prefixes['voice']}[plan] {agent.label} (run {agent.id}): {args['text']}")
            return {"content": [{"type": "text", "text": "enviado al master"}]}

        @tool("show", "Enseña en tu conversación del desk un diagrama de Archify (fichero .html; su JSON con el mismo "
                      "nombre da los ficheros de cada nodo, que se abren en nvim al hacer clic) o una imagen (png, jpg, svg).",
              {"type": "object", "properties": {"path": {"type": "string"}, "title": {"type": "string"}},
               "required": ["path"]})
        async def show(args: dict) -> dict:
            try:
                self._show(agent, args["path"], args.get("title", ""))
            except TaskError as error:
                return {"content": [{"type": "text", "text": str(error)}], "is_error": True}
            return {"content": [{"type": "text", "text": "mostrado"}]}

        return create_sdk_mcp_server("desk", tools=[report, show])

    def _show(self, agent: Agent, path: str, title: str) -> dict:
        file = (Path(agent.task["worktree"] if agent.task else agent.cwd) / path).resolve()
        if not file.is_file():
            raise TaskError(f"no existe {file}")
        kind = "diagram" if file.suffix in (".html", ".htm") else "image"
        event = {"kind": kind, "path": str(file), "title": title or file.stem}
        if kind == "diagram":
            event["sources"] = diagram_sources(file)
        return self._event(agent, event)

    # --- bookkeeping ---

    def _event(self, agent: Agent, event: dict) -> dict:
        event = {"n": len(agent.events), "at": time.time(), **event}
        agent.events.append(event)
        _append(RUNS / f"{agent.id}.jsonl", json.dumps(event, ensure_ascii=False))
        self._broadcast({"agent": agent.id, "event": event})
        return event

    def _status(self, agent: Agent, status: str) -> None:
        agent.status = status
        self._save(agent)
        self._broadcast({"agent": agent.id, "status": status})

    def _save(self, agent: Agent) -> None:
        (RUNS / f"{agent.id}.json").write_text(json.dumps(agent.meta()))

    def _broadcast(self, message: dict) -> None:
        for queue in self.listeners:
            queue.put_nowait(message)


TOOL_GROUPS = (("CBM", "codebase-memory"), ("Serena", "serena"), ("context-mode", "context-mode"), ("context-mode", "ctx_"),
               ("LSP", "LSP"), ("Grep", "Grep"), ("Glob", "Glob"), ("Read", "Read"), ("Edit", "Edit"), ("Edit", "MultiEdit"),
               ("Edit", "Write"), ("Bash", "Bash"))


def tool_counts(events: list[dict]) -> dict[str, int]:
    """How often an agent used each kind of code tool, to see whether the tool rules are followed."""
    counts: dict[str, int] = {}
    for event in events:
        if event["kind"] != "tool":
            continue
        name = event["name"]
        mcp = name.startswith("mcp__")
        group = next((g for g, key in TOOL_GROUPS if (key in name if mcp else name == key)), None)
        if group:
            counts[group] = counts.get(group, 0) + 1
    return counts


def diagram_sources(html: Path) -> dict[str, list[dict]]:
    """Archify node id → its source files, from the diagram's JSON (same name, .json instead of .html)."""
    for candidate in (html.with_suffix(".json"), html.parent / f"{html.name.split('.')[0]}.json"):
        if candidate.is_file():
            try:
                ir = json.loads(candidate.read_text())
            except ValueError:
                continue
            nodes = ir.get("components") or ir.get("nodes") or []
            return {n["id"]: n["sources"] for n in nodes if isinstance(n, dict) and n.get("id") and n.get("sources")}
    return {}
