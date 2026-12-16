import json
import sys
from pathlib import Path

from taskdesk import hooks
from taskdesk.editor import Editor
from taskdesk.tasks import Tasks
from taskdesk.workspace import TaskError, Workspace

USAGE = "usage: taskdesk hook <edited|bash-guard> | open <file> [line] | check <N> | desk | ttyd-index [out]"


def main() -> None:
    match sys.argv[1:]:
        case ["hook", name]:
            print(hooks.run(name, sys.stdin.read()))
        case ["open", file, *line]:
            path = Path(file).resolve()
            Editor(Workspace.of(path.parent)).open(path, int(line[0]) if line and line[0] else None)
        case ["check", number]:
            try:
                results = Tasks(Path.cwd()).check(number)
            except TaskError as error:
                sys.exit(str(error))
            print(json.dumps(results, indent=1))
            sys.exit(0 if all(r["ok"] for r in results) else 1)
        case ["desk"]:
            from taskdesk.desk import serve
            serve()
        case ["ttyd-index", *out]:
            from taskdesk.terminal import write_index
            print(write_index(Path(out[0]) if out else None))
        case _:
            sys.exit(USAGE)
