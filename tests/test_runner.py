import json
from pathlib import Path

import pytest
from claude_agent_sdk import AssistantMessage, ResultMessage, SystemMessage, TextBlock, ThinkingBlock, ToolUseBlock

from taskdesk import github, runner


@pytest.fixture
def desk(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> runner.Runner:
    monkeypatch.setattr(runner, "RUNS", tmp_path / "runs")
    return runner.Runner()


def test_only_text_is_conversation_and_the_rest_is_folded(desk: runner.Runner) -> None:
    agent = runner.Agent(id="a1", cwd="/tmp")
    desk.agents["a1"] = agent
    desk._record(agent, SystemMessage("init", {"session_id": "s1"}))
    desk._record(agent, AssistantMessage([ThinkingBlock("hmm", "sig"), ToolUseBlock("t1", "Read", {"file_path": "a.py"}),
                                          TextBlock("El plan es X")], model="m"))
    assert agent.session == "s1"
    assert [e["kind"] for e in agent.events] == ["thinking", "tool", "text"]
    assert desk.read("a1") == ["El plan es X"]
    assert json.loads((runner.RUNS / "a1.json").read_text())["session"] == "s1"
    assert len((runner.RUNS / "a1.jsonl").read_text().splitlines()) == 3


def test_a_finished_turn_is_told_to_the_master(desk: runner.Runner, monkeypatch: pytest.MonkeyPatch) -> None:
    said = []
    monkeypatch.setattr(desk, "say", lambda run, text: said.append((run, text)))
    master, worker = runner.Agent(id="m", cwd="/", master=True), runner.Agent(id="w", cwd="/", card="o/r#4")
    desk.agents |= {"m": master, "w": worker}
    desk._record(worker, ResultMessage("success", 1, 1, False, 1, "s2", result="listo"))
    desk._record(master, ResultMessage("success", 1, 1, False, 1, "s3", result="vale"))
    assert said == [("m", "[aviso] o/r#4 (run w) ha acabado su turno: listo")]


def test_agents_come_back_after_a_restart_and_resume_on_the_next_message(desk: runner.Runner) -> None:
    agent = runner.Agent(id="a2", cwd="/tmp", session="s9", status="working", card="o/r#1")
    desk._save(agent)
    again = runner.Runner()
    assert again.get("s9").id == "a2" and again.get("a2").status == "idle" and again.by_card("o/r#1").id == "a2"


def test_diagram_sources_map_archify_nodes_to_files(tmp_path: Path) -> None:
    (tmp_path / "plan.json").write_text(json.dumps({"components": [
        {"id": "api", "sources": [{"path": "src/api.py", "line": 3}]}, {"id": "users"}]}))
    (tmp_path / "plan.html").write_text("<html></html>")
    assert runner.diagram_sources(tmp_path / "plan.html") == {"api": [{"path": "src/api.py", "line": 3}]}


def test_cards_keep_the_org_project_items_that_are_not_done(monkeypatch: pytest.MonkeyPatch) -> None:
    def node(number: str, status: str, kind: str = "Issue") -> dict:
        return {"__typename": kind, "number": number, "title": f"t{number}", "url": f"u{number}",
                "repository": {"name": "optim00", "nameWithOwner": "insight-solutions-es/optim00"},
                "projectItems": {"nodes": [{"project": {"number": 1, "owner": {"login": github.OWNER}},
                                            "status": {"name": status}}]}}
    assert github._card(node("1", "Done"), "assigned") is None
    card = github._card(node("2", "In progress"), "assigned")
    assert (card["id"], card["ref"], card["kind"], card["status"]) == ("insight-solutions-es/optim00#2", "optim00#2", "issue", "In progress")
    assert github._card(node("3", "Todo", "PullRequest"), "review")["kind"] == "review"


def test_a_diagram_is_served_with_the_click_bridge(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from starlette.testclient import TestClient

    from taskdesk import desk

    monkeypatch.setattr(runner, "RUNS", tmp_path / "runs")
    (tmp_path / "plan.html").write_text('<html><body><g data-node-id="api"></g></body></html>')
    (tmp_path / "plan.json").write_text(json.dumps({"components": [{"id": "api", "sources": [{"path": "a.py", "line": 2}]}]}))
    with TestClient(desk.app) as client:
        agent = runner.Agent(id="d1", cwd=str(tmp_path))
        desk.runner.agents["d1"] = agent
        desk.runner._show(agent, "plan.html", "Plan")
        page = client.get("/_taskdesk/diagram/d1/0")
        assert page.status_code == 200 and "sandbox" in page.headers["content-security-policy"]
        assert '{"api": [{"path": "a.py", "line": 2}]}' in page.text and page.text.index("postMessage") < page.text.index("</body>")
        assert client.get("/_taskdesk/image/d1/0").status_code == 404
        assert client.post("/_taskdesk/open/d1", json={"path": "a.py"}).json()["error"].startswith("esta sesión no tiene tarea")


def test_a_card_opens_by_its_number_and_a_second_time_it_is_the_same_session(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from starlette.testclient import TestClient

    from taskdesk import desk

    monkeypatch.setattr(runner, "RUNS", tmp_path / "runs")
    monkeypatch.setattr(desk, "FOCUS", tmp_path / "focus")
    card = {"id": "o/optim00#5234", "ref": "optim00#5234", "number": 5234, "repo": "optim00", "title": "t", "url": "u", "kind": "issue"}

    async def cards(fresh: bool = False) -> list[dict]:
        return [card]
    monkeypatch.setattr(github, "cards", cards)
    with TestClient(desk.app) as client:
        monkeypatch.setattr(desk.runner, "say", lambda run, text: None)
        first = client.post("/api/cards/open?show=1", json={"id": "5234"}).json()
        again = client.post("/api/cards/open?show=1", json={"id": "#5234"}).json()
        assert first["created"] and not again["created"] and first["run"] == again["run"]
        assert desk.runner.get(first["run"]).card == "o/optim00#5234" and (tmp_path / "focus").read_text() == first["run"]
        assert client.post("/api/cards/open", json={"id": "1"}).status_code == 404


def test_tool_counts_group_the_code_tools() -> None:
    events = [{"kind": "tool", "name": n} for n in ("Grep", "Grep", "mcp__codebase-memory__search_graph", "Edit", "Write",
                                                     "mcp__serena__replace_symbol_body", "mcp__plugin_context-mode_context-mode__ctx_execute",
                                                     "LSP", "TodoWrite")]
    assert runner.tool_counts(events) == {"Grep": 2, "CBM": 1, "Edit": 2, "Serena": 1, "context-mode": 1, "LSP": 1}


def test_ua_lists_only_repos_with_a_graph(tmp_path, monkeypatch):
    from taskdesk import ua

    (tmp_path / "optim00/.ua").mkdir(parents=True)
    (tmp_path / "optim00/.ua/knowledge-graph.json").write_text("{}")
    (tmp_path / "stt").mkdir()
    monkeypatch.setattr(ua, "ROOT", tmp_path)
    assert ua.repos() == ["optim00"]
    with pytest.raises(ua.TaskError):
        ua.url("stt")
