"""The ttyd page the desk embeds: ttyd's own index, without scrollbars, passing Alt+keys up to the desk.

ttyd serves one custom index (-I). Its page lives on ttyd's origin, so the desk cannot listen to its keys; this script
posts the desk's shortcuts (Alt+→, Alt+X, Alt+1…) to the parent page and keeps every other key for nvim.
"""

import gzip
import os
import subprocess
import time
import urllib.request
from pathlib import Path

STYLE = ("<style>.xterm .xterm-viewport{overflow-y:hidden!important}html,body{overflow:hidden!important}"
         "#terminal-container{width:calc(100% + 15px)!important;margin:0!important}</style>")
KEYS = """<script>addEventListener("keydown", (e) => {
  if (!e.altKey || e.ctrlKey || e.metaKey || window === parent) return;
  const key = /^Key[A-Z]$/.test(e.code) ? e.code.slice(3).toLowerCase() : /^Digit\\d$/.test(e.code) ? e.code.slice(5) : e.key;
  if (!/^([1-9]|[xjkmnhl?+-]|ArrowLeft|ArrowRight)$/.test(key)) return;
  e.preventDefault(); e.stopImmediatePropagation();
  parent.postMessage({ taskdesk: "key", key }, "*");
}, true);</script>"""
DEFAULT = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share")) / "taskdesk/ttyd-index.html"


def write_index(out: Path | None = None) -> Path:
    """Start a throwaway ttyd, take its index, add the style and the keys script, and save it for `ttyd -I`."""
    out = out or DEFAULT
    out.parent.mkdir(parents=True, exist_ok=True)
    ttyd = subprocess.Popen(["ttyd", "-p", "7699", "-i", "127.0.0.1", "true"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(50):
            try:
                raw = urllib.request.urlopen("http://127.0.0.1:7699/", timeout=1).read()
                html = (gzip.decompress(raw) if raw[:2] == b"\x1f\x8b" else raw).decode()
                break
            except OSError:
                time.sleep(0.1)
        else:
            raise SystemExit("ttyd did not start")
    finally:
        ttyd.terminate()
    out.write_text(html.replace("</head>", STYLE + KEYS + "</head>", 1))
    return out
