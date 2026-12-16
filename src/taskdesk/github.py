"""Cards: the user's assigned issues and PRs in the org's GitHub Project, and the PRs that ask for their review.

Read with the user's own `gh` token (GraphQL); nothing here writes to GitHub.
"""

import asyncio
import json
import os
import time

from taskdesk.workspace import TaskError

OWNER = os.environ.get("TASKDESK_PROJECT_OWNER", "insight-solutions-es")
# The Project's number under OWNER; unset: any of the org's Projects (or none) counts.
PROJECT = os.environ.get("TASKDESK_PROJECT")
DONE = {"done", "hecho", "cerrado", "closed"}
FIELDS = """number title url repository { name nameWithOwner }
  projectItems(first: 10) { nodes { project { number title owner { ... on Organization { login } } }
    status: fieldValueByName(name: "Status") { ... on ProjectV2ItemFieldSingleSelectValue { name } } } }"""
QUERY = ("query($q: String!) { search(query: $q, type: ISSUE, first: 50) { nodes { __typename "
         f"... on Issue {{ {FIELDS} }} ... on PullRequest {{ {FIELDS} }} }} }} }}")
SEARCHES = {"assigned": f"is:open assignee:@me org:{OWNER}", "review": f"is:open is:pr review-requested:@me org:{OWNER}"}

_cache: tuple[float, list[dict]] = (0.0, [])


async def _search(query: str) -> list[dict]:
    process = await asyncio.create_subprocess_exec("gh", "api", "graphql", "-f", f"query={QUERY}", "-F", f"q={query}",
                                                   stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    out, err = await process.communicate()
    if process.returncode:
        raise TaskError(f"gh api graphql: {err.decode().strip()}")
    return json.loads(out)["data"]["search"]["nodes"]


def _card(node: dict, why: str) -> dict | None:
    items = [i for i in node["projectItems"]["nodes"] if (i["project"].get("owner") or {}).get("login") == OWNER]
    if PROJECT:
        items = [i for i in items if str(i["project"]["number"]) == PROJECT]
        if not items and why == "assigned":
            return None
    status = next((i["status"]["name"] for i in items if i.get("status")), None)
    if status and status.lower() in DONE:
        return None
    pr = node["__typename"] == "PullRequest"
    return {"id": f"{node['repository']['nameWithOwner']}#{node['number']}", "number": node["number"],
            "ref": f"{node['repository']['name']}#{node['number']}", "repo": node["repository"]["name"],
            "title": node["title"], "url": node["url"], "status": status,
            "kind": "review" if why == "review" else "pr" if pr else "issue"}


async def cards(fresh: bool = False) -> list[dict]:
    global _cache
    if not fresh and time.time() - _cache[0] < 60:
        return _cache[1]
    found: dict[str, dict] = {}
    for why, query in SEARCHES.items():
        for node in await _search(query):
            if node and (card := _card(node, why)) and card["id"] not in found:
                found[card["id"]] = card
    _cache = (time.time(), list(found.values()))
    return _cache[1]
