import hashlib
import json
import os
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

RUNTIME = Path(os.environ.get("XDG_RUNTIME_DIR", "/tmp"))
ROOT = Path(os.environ.get("TASKDESK_ROOT", Path.home() / "devel")).expanduser()
REGISTRY = Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local/state")) / "taskdesk/sessions"
FOCUS = REGISTRY.parent / "focus"
ASKS = REGISTRY.parent / "asks"
MONITOR = os.environ.get("TASKDESK_MONITOR", "http://127.0.0.1:4820")
HUNK = re.compile(r"^@@ -\S+ \+(\d+)(?:,(\d+))? @@")
TEST_FILE = re.compile(r"(^|/)tests?/|(^|/)test_|_test\.|\.spec\.|\.test\.")


class TaskError(Exception):
    pass


def git(cwd: Path, *args: str) -> str:
    done = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, check=False)
    if done.returncode:
        raise TaskError(f"git {' '.join(args)}: {done.stderr.strip()}")
    return done.stdout.strip()


def base_ref(cwd: Path) -> str:
    for ref in ("origin/staging", "origin/HEAD"):
        if subprocess.run(["git", "-C", str(cwd), "rev-parse", "-q", "--verify", ref], capture_output=True, check=False).returncode == 0:
            return ref
    raise TaskError(f"no origin/staging nor origin/HEAD in {cwd}")


@dataclass(frozen=True)
class Workspace:
    main: Path
    path: Path

    @classmethod
    def of(cls, inside: Path) -> "Workspace":
        common, top = git(inside, "rev-parse", "--path-format=absolute", "--git-common-dir", "--show-toplevel").splitlines()
        return cls(Path(common).parent.resolve(), Path(top).resolve())

    @property
    def repo(self) -> str:
        return self.main.name

    @property
    def task(self) -> str | None:
        if self.path == self.main:
            return None
        found = re.search(r"\d+", f"{git(self.path, 'branch', '--show-current')} {self.path.name}")
        return found and found.group()

    @property
    def tmux(self) -> str:
        return f"{self.repo}-{self.task}"

    @property
    def nvim_socket(self) -> Path:
        suffix = "" if self.path == self.main else f"-{self.path.name}"
        return RUNTIME / f"nvim-{self.repo}{suffix}.sock"

    @property
    def viewer_info(self) -> Path:
        return RUNTIME / f"ua-viewer-{hashlib.sha1(str(self.path).encode()).hexdigest()[:12]}.json"

    @property
    def plan(self) -> Path:
        return Path(git(self.path, "rev-parse", "--absolute-git-dir")) / "ua-plan.json"

    @property
    def planned(self) -> set[str]:
        return {t.split(":")[0] for t in json.loads(self.plan.read_text())} if self.plan.exists() else set()

    @property
    def review(self) -> Path:
        return Path(git(self.path, "rev-parse", "--absolute-git-dir")) / "ua-review"

    @property
    def base(self) -> str:
        return git(self.path, "merge-base", "HEAD", base_ref(self.path))

    def hunks(self) -> list[tuple[str, int, int]]:
        found: list[tuple[str, int, int]] = []
        current = ""
        for line in git(self.path, "diff", "-U0", self.base).splitlines():
            if line.startswith("+++ b/"):
                current = line[6:]
            elif (hunk := HUNK.match(line)) and not TEST_FILE.search(current):
                start, count = int(hunk[1]), int(hunk[2] or 1)
                found.append((current, start, start + max(count - 1, 0)))
        return found

    def changed(self) -> list[str]:
        return [f for f in git(self.path, "diff", "--name-only", self.base).splitlines() if not TEST_FILE.search(f)]

    def register(self, session_id: str, ua_url: str | None) -> None:
        REGISTRY.mkdir(parents=True, exist_ok=True)
        entry = {"session_id": session_id, "task": self.task, "repo": self.repo, "worktree": str(self.path),
                 "tmux": self.tmux, "nvim_socket": str(self.nvim_socket), "ua_url": ua_url}
        (REGISTRY / f"{session_id}.json").write_text(json.dumps(entry))

    def unregister(self) -> None:
        for entry in REGISTRY.glob("*.json"):
            if json.loads(entry.read_text())["worktree"] == str(self.path):
                entry.unlink()
