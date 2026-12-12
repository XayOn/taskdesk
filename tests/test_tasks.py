import json
import subprocess
from pathlib import Path

import pytest

from taskdesk import hooks, workspace
from taskdesk.tasks import Tasks
from taskdesk.workspace import TaskError


def run(cwd: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(cwd), *args], check=True, capture_output=True)


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    origin, main = tmp_path / "origin.git", tmp_path / "demo"
    run(tmp_path, "init", "-q", "--bare", "-b", "staging", str(origin))
    run(tmp_path, "clone", "-q", str(origin), str(main))
    run(main, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "init")
    run(main, "push", "-q", "origin", "HEAD:staging")
    run(main, "fetch", "-q")
    monkeypatch.setattr(workspace, "REGISTRY", tmp_path / "registry")
    monkeypatch.setattr(Tasks, "open_views", lambda self, ws, title: {"worktree": str(ws.path)})
    return main


def test_a_task_is_found_by_its_number_and_named_after_it(repo: Path) -> None:
    tasks = Tasks(repo)
    started = tasks.start("42", "feat/42-demo", "Demo")
    found = tasks.find("42")
    assert started["worktree"] == str(found.path)
    assert (found.task, found.tmux, found.nvim_socket.name) == ("42", "demo-42", "nvim-demo-42.sock")
    found.register("s1", None)
    assert json.loads((workspace.REGISTRY / "s1.json").read_text())["tmux"] == "demo-42"


def test_done_keeps_a_worktree_whose_branch_is_not_on_origin(repo: Path) -> None:
    tasks = Tasks(repo)
    tasks.start("7", "fix/7-demo", "Demo")
    with pytest.raises(TaskError, match="no origin/fix/7-demo"):
        tasks.done("7")
    assert tasks.find("7").path.exists()


def test_reading_code_through_bash_is_denied_but_piping_output_is_not() -> None:
    deny = json.loads(hooks.run("bash-guard", json.dumps({"tool_input": {"command": "cd x && sed -n 1,9p src/a.py"}})))
    assert deny["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert hooks.run("bash-guard", json.dumps({"tool_input": {"command": "uv run pytest | tail -5"}})) == ""
