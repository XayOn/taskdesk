import json
import os
import subprocess
import time
from pathlib import Path

from taskdesk.workspace import Workspace

FOCUS_CODE_WINDOW = ("for _, w in ipairs(vim.api.nvim_tabpage_list_wins(0)) do local b = vim.api.nvim_win_get_buf(w) "
                     "if vim.bo[b].buftype == '' and vim.api.nvim_win_get_config(w).relative == '' then "
                     "vim.api.nvim_set_current_win(w) break end end")


CURSOR = ('local function code(w) local b = vim.api.nvim_win_get_buf(w) return vim.bo[b].buftype == "" '
          'and vim.api.nvim_win_get_config(w).relative == "" end '
          'local w = vim.api.nvim_get_current_win() '
          'if not code(w) then for _, x in ipairs(vim.api.nvim_tabpage_list_wins(0)) do if code(x) then w = x break end end end '
          'local b = vim.api.nvim_win_get_buf(w) local row = vim.api.nvim_win_get_cursor(w)[1] local first, last = row, row '
          'if w == vim.api.nvim_get_current_win() and vim.fn.mode():match("[vV\\22]") then '
          'first, last = math.min(vim.fn.line("v"), row), math.max(vim.fn.line("v"), row) end '
          'return { vim.api.nvim_buf_get_name(b), first, last, '
          'table.concat(vim.api.nvim_buf_get_lines(b, first - 1, math.min(last, first + 30), false), "\\n") }')


# claudecode.nvim (coder/claudecode.nvim), if the user's nvim has it: start its server and return its port, which the
# runner passes to the agent's claude as CLAUDE_CODE_SSE_PORT so the agent's IDE is this task's nvim.
IDE_PORT = ("local ok, c = pcall(require, 'claudecode') if not ok then return 0 end "
            "if not c.state.initialized then pcall(c.setup, {}) end "
            "if not c.state.server then pcall(c.start, false) end return c.state.port or 0")


class Editor:
    def __init__(self, workspace: Workspace) -> None:
        self.workspace = workspace

    def ensure(self, *nvim_args: str) -> None:
        windows = subprocess.run(["tmux", "list-windows", "-t", f"={self.workspace.tmux}", "-F", "#{pane_current_command}"],
                                 capture_output=True, text=True, check=False)
        where = ["new-window", "-t", f"={self.workspace.tmux}:"] if windows.returncode == 0 else [
            "new-session", "-d", "-e", "TASKDESK=1", "-s", self.workspace.tmux]
        if "nvim" not in windows.stdout.split():
            self.workspace.nvim_socket.unlink(missing_ok=True)
            subprocess.run(["tmux", *where, "-n", f"vim - {self.workspace.task}", "-c", str(self.workspace.path),
                            "nvim", "--listen", str(self.workspace.nvim_socket), *nvim_args], check=True)

    def close(self) -> None:
        subprocess.run(["tmux", "kill-session", "-t", f"={self.workspace.tmux}"], capture_output=True, check=False)

    def review(self, files: list[Path]) -> None:
        socket = self.workspace.nvim_socket
        self.ensure()
        for _ in range(50):
            if socket.is_socket():
                break
            time.sleep(0.1)
        names = [str(f).replace(" ", "\\ ") for f in files]
        keys = (f"<C-\\><C-N>:lua {FOCUS_CODE_WINDOW}<CR>:cclose | {''.join(f'silent! badd {n} | ' for n in names)}drop {names[0]}"
                " | silent! lua pcall(DiffFold, true)<CR>")
        subprocess.run(["nvim", "--server", str(socket), "--remote-send", keys], capture_output=True, check=False)

    def step(self, direction: int, buffer: bool = False) -> None:
        move = ("bnext" if direction > 0 else "bprevious") if buffer else f"silent! lua StepChange({direction})"
        keys = f"<C-\\><C-N>:lua {FOCUS_CODE_WINDOW}<CR>:{move}<CR>"
        subprocess.run(["nvim", "--server", str(self.workspace.nvim_socket), "--remote-send", keys], capture_output=True, check=False)

    def cursor(self) -> dict:
        done = subprocess.run(["nvim", "--server", str(self.workspace.nvim_socket), "--remote-expr",
                               f"json_encode(luaeval('(function() {CURSOR} end)()'))"], capture_output=True, text=True, check=True)
        file, first, last, code = json.loads(done.stdout)
        span = f"{first}-{last}" if last > first else str(first)
        return {"at": f"{Path(file).relative_to(self.workspace.path)}:{span}", "code": code}

    def ide_port(self) -> int | None:
        done = subprocess.run(["nvim", "--server", str(self.workspace.nvim_socket), "--remote-expr",
                               f"luaeval('(function() {IDE_PORT} end)()')"], capture_output=True, text=True, check=False)
        return int(done.stdout) if done.returncode == 0 and done.stdout.strip().isdigit() and int(done.stdout) else None

    def open(self, file: Path, line: int | None = None) -> None:
        socket = self.workspace.nvim_socket
        alive = socket.is_socket() and subprocess.run(["nvim", "--server", str(socket), "--remote-expr", "1"],
                                                      capture_output=True, text=True, check=False).stdout == "1"
        if not alive and self.workspace.task:
            socket.unlink(missing_ok=True)
            self.ensure(*([f"+{line}"] if line else []), str(file))
            return
        if not alive:
            return
        if "TMUX_PANE" in os.environ and self.workspace.task:
            subprocess.run(["tmux", "rename-window", "-t", os.environ["TMUX_PANE"], f"claude - {self.workspace.task}"], check=False)
        jump = f" | {line}" if line else ""
        keys = (f"<C-\\><C-N>:lua {FOCUS_CODE_WINDOW}<CR>:set shortmess+=A | checktime | drop {str(file).replace(' ', '\\ ')}{jump}"
                " | silent! lua pcall(DiffFold, true)<CR>")
        subprocess.run(["nvim", "--server", str(socket), "--remote-send", keys], capture_output=True, check=False)
