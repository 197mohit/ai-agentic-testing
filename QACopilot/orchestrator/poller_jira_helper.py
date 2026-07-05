#!/usr/bin/env python3
"""
poller_jira_helper.py — Jira query helper called as subprocess by poller.py.

Runs inside the QACopilot venv (invoked by poller.py via subprocess).

Commands:
    fetch_tasks     <JQL>              → qualifying non-epic tickets
    fetch_epic_tasks <EPIC_KEY> <JQL>  → child tasks of an epic matching JQL

Output: JSON list to stdout.
"""
from __future__ import annotations

import json
import sys

sys.path.insert(0, "platform")

from qacopilot.core.jira_client import JiraClient  # noqa: E402

_FIELDS = ["summary", "components", "assignee", "status", "issuetype"]


def _ticket_dict(issue: dict, epic_key: str = "") -> dict:
    fields = issue.get("fields", {})
    components = fields.get("components") or []
    return {
        "key":       issue["key"],
        "summary":   fields.get("summary", ""),
        "component": components[0]["name"] if components else "",
        "issuetype": (fields.get("issuetype") or {}).get("name", ""),
        "status":    (fields.get("status") or {}).get("name", ""),
        "epic_key":  epic_key,
    }


def fetch_tasks(jql: str) -> None:
    """Fetch direct (non-epic) qualifying tickets."""
    client = JiraClient()
    data = client._search_issues(jql, 50, _FIELDS)
    out = [_ticket_dict(i) for i in data.get("issues", [])]
    print(json.dumps(out))


def fetch_epic_tasks(epic_key: str, child_jql: str) -> None:
    """
    Find child tasks of an epic that match child_jql.

    Tries both link styles so classic and next-gen Jira projects work:
      - "Epic Link" = EPIC_KEY   (classic / company-managed Jira)
      - parent = EPIC_KEY        (next-gen / team-managed Jira)

    Results are deduplicated by key so a ticket returned by both queries
    is only emitted once.
    """
    client = JiraClient()
    seen: dict[str, dict] = {}

    for link_field in ('"Epic Link"', "parent"):
        jql = f"{link_field} = {epic_key} AND {child_jql}"
        try:
            data = client._search_issues(jql, 50, _FIELDS)
            for issue in data.get("issues", []):
                key = issue["key"]
                if key not in seen:
                    seen[key] = _ticket_dict(issue, epic_key=epic_key)
        except Exception as exc:
            # One link style may not be supported — silently continue with the other
            sys.stderr.write(
                f"[epic_tasks] {link_field}={epic_key} query failed: {exc}\n"
            )

    print(json.dumps(list(seen.values())))


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""

    if cmd == "fetch_tasks":
        fetch_tasks(sys.argv[2])
    elif cmd == "fetch_epic_tasks":
        fetch_epic_tasks(sys.argv[2], sys.argv[3])
    else:
        sys.stderr.write(f"Unknown command: {cmd!r}\n")
        print(json.dumps([]))
        sys.exit(1)
