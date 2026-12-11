import os
import subprocess
import time
from pathlib import Path

from taskdesk.workspace import Workspace

FOCUS_CODE_WINDOW = ("for _, w in ipairs(vim.api.nvim_tabpage_list_wins(0)) do local b = vim.api.nvim_win_get_buf(w) "
                     "if vim.bo[b].buftype == '' and vim.api.nvim_win_get_config(w).relative == '' then "
                     "vim.api.nvim_set_current_win(w) break end end")


class Editor:
    def __init__(self, workspace: Workspace) -> None:
        self.workspace = workspace

    def ensure(self, *nvim_args: str) -> None:
        if subprocess.run(["tmux", "has-session", "-t", f"={self.workspace.tmux}"], capture_output=True, check=False).returncode:
            subprocess.run(["tmux", "new-session", "-d", "-e", "TASKDESK=1", "-s", self.workspace.tmux,
                            "-n", f"vim - {self.workspace.task}", "-c", str(self.workspace.path), "nvim", *nvim_args], check=True)

    def close(self) -> None:
        subprocess.run(["tmux", "kill-session", "-t", f"={self.workspace.tmux}"], capture_output=True, check=False)

    def review(self, listing: Path) -> None:
        socket = self.workspace.nvim_socket
        self.ensure()
        for _ in range(50):
            if socket.is_socket():
                break
            time.sleep(0.1)
        keys = (f"<C-\\><C-N>:lua {FOCUS_CODE_WINDOW}<CR>:cgetfile {listing} | vertical botright copen 35 | wincmd p | cfirst"
                " | silent! lua pcall(DiffFold, true); pcall(ChangeComments, true)<CR>")
        subprocess.run(["nvim", "--server", str(socket), "--remote-send", keys], capture_output=True, check=False)

    def open(self, file: Path, line: int | None = None) -> None:
        socket = self.workspace.nvim_socket
        if not socket.is_socket() and self.workspace.task:
            self.ensure(*([f"+{line}"] if line else []), str(file))
            return
        if not socket.is_socket():
            return
        if "TMUX_PANE" in os.environ and self.workspace.task:
            subprocess.run(["tmux", "rename-window", "-t", os.environ["TMUX_PANE"], f"claude - {self.workspace.task}"], check=False)
        jump = f" | {line}" if line else ""
        keys = (f"<C-\\><C-N>:lua {FOCUS_CODE_WINDOW}<CR>:checktime | drop {str(file).replace(' ', '\\ ')}{jump}"
                " | silent! lua pcall(DiffFold, true); pcall(ChangeComments, true)<CR>")
        subprocess.run(["nvim", "--server", str(socket), "--remote-send", keys], capture_output=True, check=False)
