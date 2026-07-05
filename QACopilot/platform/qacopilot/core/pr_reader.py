"""PRReader — deterministic PR data fetch for Bitbucket Server, Bitbucket Cloud, and GitHub.

Credentials (from .env):
  BITBUCKET_USERNAME     — Bitbucket username / email
  BITBUCKET_APP_PASSWORD — Bitbucket Cloud app password or Server personal access token
  GITHUB_TOKEN           — GitHub personal access token (required for private repos)

No LLM calls, no caching — every fetch hits the real API.
Network failures degrade confidence score but never block the pipeline.

Concurrency: a per-process BoundedSemaphore(3) limits parallel PR API bursts
(same pattern as RepoWorker's _CLONE_SEMAPHORE).
"""
from __future__ import annotations

import logging
import os
import re
import threading
import time
from dataclasses import dataclass, field
from typing import Dict, List, Optional
from urllib.parse import urlparse

import requests

logger = logging.getLogger(__name__)

_TIMEOUT = 10   # seconds per API call (tight — PR API should be fast)
_PR_SEMAPHORE = threading.BoundedSemaphore(3)


# ── Parsed PR coordinates ──────────────────────────────────────────────────────

@dataclass
class PRCoordinates:
    platform: str   # "bitbucket_server" | "bitbucket_cloud" | "github"
    host: str       # e.g. "bitbucket.paytmpayments.com" or "bitbucket.org"
    project: str    # Bitbucket project key or GitHub owner
    repo: str
    pr_id: int
    api_base: str   # fully-qualified REST API base URL for this PR


_PATTERNS = [
    # Bitbucket Server: https://bitbucket.paytmpayments.com/projects/PG/repos/merchant-status/pull-requests/142
    (
        r"https?://([^/]+)/projects/([^/]+)/repos/([^/]+)/pull-requests/(\d+)",
        "bitbucket_server",
    ),
    # Bitbucket Cloud: https://bitbucket.org/workspace/repo/pull-requests/42
    (
        r"https?://bitbucket\.org/([^/]+)/([^/]+)/pull-requests?/(\d+)",
        "bitbucket_cloud",
    ),
    # GitHub: https://github.com/org/repo/pull/99
    (
        r"https?://github\.com/([^/]+)/([^/]+)/pull/(\d+)",
        "github",
    ),
]


def parse_pr_url(pr_url: str) -> Optional[PRCoordinates]:
    """Parse *pr_url* into a PRCoordinates object. Returns None on no match."""
    url = pr_url.rstrip("/")
    for pattern, platform in _PATTERNS:
        m = re.match(pattern, url, re.IGNORECASE)
        if not m:
            continue
        if platform == "bitbucket_server":
            host, project, repo, pr_id = m.group(1), m.group(2), m.group(3), int(m.group(4))
            api_base = (
                f"https://{host}/rest/api/1.0/projects/{project}/repos/{repo}/pull-requests/{pr_id}"
            )
        elif platform == "bitbucket_cloud":
            host = "bitbucket.org"
            project, repo, pr_id = m.group(1), m.group(2), int(m.group(3))
            api_base = (
                f"https://api.bitbucket.org/2.0/repositories/{project}/{repo}/pullrequests/{pr_id}"
            )
        else:  # github
            host = "github.com"
            project, repo, pr_id = m.group(1), m.group(2), int(m.group(3))
            api_base = f"https://api.github.com/repos/{project}/{repo}/pulls/{pr_id}"
        return PRCoordinates(
            platform=platform,
            host=host,
            project=project,
            repo=repo,
            pr_id=pr_id,
            api_base=api_base,
        )
    return None


# ── Data model ─────────────────────────────────────────────────────────────────

@dataclass
class ReviewComment:
    author: str
    text: str
    resolved: bool = False
    file_path: Optional[str] = None
    line_number: Optional[int] = None


@dataclass
class FileStat:
    path: str
    lines_added: int = 0
    lines_removed: int = 0


@dataclass
class PRData:
    """All PR data fetched for a single pull-request."""

    pr_id: int
    platform: str
    pr_url: str
    title: str
    description: str
    state: str              # OPEN | MERGED | DECLINED | LOCKED | SUPERSEDED
    author: str
    base_branch: str        # target branch (dest / base)
    head_branch: str        # source branch
    created_at: str
    merged_at: Optional[str]

    changed_files_stat: List[FileStat] = field(default_factory=list)
    diff_stat: str = ""                     # short human-readable stat string
    full_diff: str = ""                     # raw unified diff
    commit_messages: List[str] = field(default_factory=list)
    reviewer_comments: List[ReviewComment] = field(default_factory=list)
    approvals: List[str] = field(default_factory=list)   # display names who approved
    unresolved_count: int = 0
    reviewer_comments_resolved_unknown: bool = False     # True for Bitbucket Cloud (API doesn't expose resolved state)

    @property
    def changed_files(self) -> List[str]:
        return [f.path for f in self.changed_files_stat]

    @property
    def commits(self) -> List[str]:
        """Alias kept for backward compat with older call sites."""
        return self.commit_messages

    @property
    def comments(self) -> List[str]:
        """Plain-text review comment bodies (for backward compat)."""
        return [c.text for c in self.reviewer_comments]

    @property
    def diff(self) -> str:
        """Alias for full_diff (backward compat)."""
        return self.full_diff

    @property
    def stat_summary(self) -> str:
        lines = []
        for f in self.changed_files_stat:
            lines.append(f"{f.path} | +{f.lines_added} -{f.lines_removed}")
        return "\n".join(lines)


# ── Reader ─────────────────────────────────────────────────────────────────────

class PRReader:
    """Fetches PR data from Bitbucket Server, Bitbucket Cloud, or GitHub."""

    def __init__(self) -> None:
        self._bb_username = os.getenv("BITBUCKET_USERNAME", "").strip()
        self._bb_password = os.getenv("BITBUCKET_APP_PASSWORD", "").strip()
        self._github_token = os.getenv("GITHUB_TOKEN", "").strip()

    def read(self, pr_url: str) -> Optional[PRData]:
        """Fetch all PR data for *pr_url*. Returns None on any failure.

        Uses _PR_SEMAPHORE to cap concurrent API bursts at 3 per process.
        Retries once after 3-second backoff on Timeout, ConnectionError, and
        HTTP 429/503. All other errors return None immediately (no retry).
        """
        coords = parse_pr_url(pr_url)
        if not coords:
            logger.warning("PRReader: unrecognised PR URL format: %r", pr_url)
            return None

        with _PR_SEMAPHORE:
            last_exc: Optional[Exception] = None
            for attempt in range(2):
                if attempt:
                    time.sleep(3)
                try:
                    if coords.platform == "bitbucket_server":
                        return self._fetch_bitbucket_server(coords, pr_url)
                    elif coords.platform == "bitbucket_cloud":
                        return self._fetch_bitbucket_cloud(coords, pr_url)
                    elif coords.platform == "github":
                        return self._fetch_github(coords, pr_url)
                    else:
                        logger.warning("PRReader: unsupported platform %r", coords.platform)
                        return None
                except (requests.exceptions.Timeout, requests.exceptions.ConnectionError) as e:
                    logger.warning("PRReader: transient error (attempt %d/2) — retrying: %s", attempt + 1, pr_url)
                    last_exc = e
                except requests.exceptions.HTTPError as e:
                    status = e.response.status_code if e.response is not None else 0
                    if status in (429, 503):
                        logger.warning("PRReader: HTTP %d (attempt %d/2) — retrying: %s", status, attempt + 1, pr_url)
                        last_exc = e
                    else:
                        logger.warning("PRReader: HTTP %s for %s", status, pr_url)
                        return None
                except Exception as e:
                    logger.warning("PRReader: unexpected error for %s: %s", pr_url, e)
                    return None
            logger.warning("PRReader: all attempts failed for %s: %s", pr_url, last_exc)
            return None

    # ── Bitbucket Server ───────────────────────────────────────────────────────

    def _fetch_bitbucket_server(self, c: PRCoordinates, pr_url: str) -> Optional[PRData]:
        if not self._bb_username or not self._bb_password:
            logger.warning("PRReader: BITBUCKET credentials not set (Server)")
            return None
        auth = (self._bb_username, self._bb_password)
        base = c.api_base

        meta = self._get(base, auth=auth)

        # Changed files
        changed_files_stat = []
        try:
            changes = self._get(f"{base}/changes", auth=auth)
            for v in changes.get("values", []):
                path = (v.get("path") or {}).get("toString", "")
                if path:
                    changed_files_stat.append(FileStat(path=path))
        except Exception as e:
            logger.debug("Server: changes failed: %s", e)

        # Raw diff
        full_diff = ""
        try:
            resp = requests.get(f"{base}/diff", auth=auth, timeout=_TIMEOUT)
            resp.raise_for_status()
            full_diff = resp.text
        except Exception as e:
            logger.debug("Server: diff failed: %s", e)

        # Commit messages
        commit_messages = []
        try:
            commits = self._get(f"{base}/commits", auth=auth)
            for v in commits.get("values", []):
                msg = (v.get("message") or "").strip().splitlines()[0]
                if msg:
                    commit_messages.append(msg)
        except Exception as e:
            logger.debug("Server: commits failed: %s", e)

        # Activities (comments + approvals)
        reviewer_comments = []
        approvals = []
        unresolved = 0
        try:
            activities = self._get(f"{base}/activities", auth=auth)
            for v in activities.get("values", []):
                action = v.get("action", "")
                if action == "APPROVED":
                    name = (v.get("user") or {}).get("displayName", "")
                    if name:
                        approvals.append(name)
                elif action == "COMMENTED":
                    c_obj = v.get("comment") or {}
                    text = (c_obj.get("text") or "").strip()
                    if not text:
                        continue
                    resolved = c_obj.get("state", "") == "RESOLVED"
                    if not resolved:
                        unresolved += 1
                    anchor = v.get("commentAnchor") or {}
                    reviewer_comments.append(ReviewComment(
                        author=(v.get("user") or {}).get("displayName", ""),
                        text=text,
                        resolved=resolved,
                        file_path=anchor.get("path"),
                        line_number=anchor.get("line"),
                    ))
        except Exception as e:
            logger.debug("Server: activities failed: %s", e)

        from_ref = meta.get("fromRef", {})
        to_ref = meta.get("toRef", {})

        return PRData(
            pr_id=c.pr_id,
            platform="bitbucket_server",
            pr_url=pr_url,
            title=meta.get("title", ""),
            description=(meta.get("description") or "").strip(),
            state=meta.get("state", "").upper(),
            author=(meta.get("author") or {}).get("user", {}).get("displayName", ""),
            base_branch=(to_ref.get("displayId") or to_ref.get("id", "")).removeprefix("refs/heads/"),
            head_branch=(from_ref.get("displayId") or from_ref.get("id", "")).removeprefix("refs/heads/"),
            created_at=str(meta.get("createdDate", "")),
            merged_at=str(meta.get("updatedDate", "")) if meta.get("state", "").upper() == "MERGED" else None,
            changed_files_stat=changed_files_stat,
            full_diff=full_diff,
            commit_messages=commit_messages,
            reviewer_comments=reviewer_comments,
            approvals=approvals,
            unresolved_count=unresolved,
        )

    # ── Bitbucket Cloud ────────────────────────────────────────────────────────

    def _fetch_bitbucket_cloud(self, c: PRCoordinates, pr_url: str) -> Optional[PRData]:
        if not self._bb_username or not self._bb_password:
            logger.warning("PRReader: BITBUCKET credentials not set (Cloud)")
            return None
        auth = (self._bb_username, self._bb_password)
        base = c.api_base

        meta = self._get(base, auth=auth)

        # Diffstat
        changed_files_stat = []
        try:
            diffstat = self._get(f"{base}/diffstat", auth=auth)
            for entry in diffstat.get("values", []):
                fdata = entry.get("new") or entry.get("old") or {}
                path = fdata.get("path", "")
                if path:
                    changed_files_stat.append(FileStat(
                        path=path,
                        lines_added=entry.get("lines_added", 0),
                        lines_removed=entry.get("lines_removed", 0),
                    ))
        except Exception as e:
            logger.debug("Cloud: diffstat failed: %s", e)

        # Raw diff
        full_diff = ""
        try:
            resp = requests.get(f"{base}/diff", auth=auth, timeout=_TIMEOUT, allow_redirects=True)
            resp.raise_for_status()
            full_diff = resp.text
        except Exception as e:
            logger.debug("Cloud: diff failed: %s", e)

        # Commits
        commit_messages = []
        try:
            cdata = self._get(f"{base}/commits", auth=auth)
            for v in cdata.get("values", []):
                msg = (v.get("message") or "").strip().splitlines()[0]
                if msg:
                    commit_messages.append(msg)
        except Exception as e:
            logger.debug("Cloud: commits failed: %s", e)

        # Comments
        reviewer_comments = []
        unresolved = 0
        try:
            cdata = self._get(f"{base}/comments", auth=auth)
            for v in cdata.get("values", []):
                body = (v.get("content") or {}).get("raw", "").strip()
                if not body:
                    continue
                inline = v.get("inline") or {}
                reviewer_comments.append(ReviewComment(
                    author=(v.get("user") or {}).get("display_name", ""),
                    text=body,
                    resolved=False,  # Cloud API doesn't expose resolved state simply
                    file_path=inline.get("path"),
                    line_number=inline.get("to"),
                ))
        except Exception as e:
            logger.debug("Cloud: comments failed: %s", e)

        source = meta.get("source") or {}
        dest = meta.get("destination") or {}

        return PRData(
            pr_id=c.pr_id,
            platform="bitbucket_cloud",
            pr_url=pr_url,
            title=meta.get("title", ""),
            description=(meta.get("description") or "").strip(),
            state=meta.get("state", "").upper(),
            author=(meta.get("author") or {}).get("display_name", ""),
            base_branch=(dest.get("branch") or {}).get("name", ""),
            head_branch=(source.get("branch") or {}).get("name", ""),
            created_at=meta.get("created_on", ""),
            merged_at=meta.get("updated_on") if meta.get("state", "").upper() == "MERGED" else None,
            changed_files_stat=changed_files_stat,
            full_diff=full_diff,
            commit_messages=commit_messages,
            reviewer_comments=reviewer_comments,
            approvals=[],
            unresolved_count=unresolved,
            reviewer_comments_resolved_unknown=True,
        )

    # ── GitHub ─────────────────────────────────────────────────────────────────

    def _fetch_github(self, c: PRCoordinates, pr_url: str) -> Optional[PRData]:
        if not self._github_token:
            logger.info("PRReader: GITHUB_TOKEN not set — GitHub PR analysis skipped")
            return None
        headers = {
            "Authorization": f"token {self._github_token}",
            "Accept": "application/vnd.github.v3+json",
        }
        base = c.api_base  # /repos/{owner}/{repo}/pulls/{id}

        meta = self._get(base, headers=headers)

        # Changed files
        changed_files_stat = []
        try:
            files = self._get(f"{base}/files", headers=headers)
            for f in files:
                changed_files_stat.append(FileStat(
                    path=f.get("filename", ""),
                    lines_added=f.get("additions", 0),
                    lines_removed=f.get("deletions", 0),
                ))
        except Exception as e:
            logger.debug("GitHub: files failed: %s", e)

        # Full diff
        full_diff = ""
        try:
            resp = requests.get(
                base,
                headers={**headers, "Accept": "application/vnd.github.v3.diff"},
                timeout=_TIMEOUT,
            )
            resp.raise_for_status()
            full_diff = resp.text
        except Exception as e:
            logger.debug("GitHub: diff failed: %s", e)

        # Commits
        commit_messages = []
        try:
            commits = self._get(f"{base}/commits", headers=headers)
            for v in commits:
                msg = (v.get("commit") or {}).get("message", "").strip().splitlines()[0]
                if msg:
                    commit_messages.append(msg)
        except Exception as e:
            logger.debug("GitHub: commits failed: %s", e)

        # Reviews + comments
        reviewer_comments = []
        approvals = []
        unresolved = 0
        try:
            reviews = self._get(f"{base}/reviews", headers=headers)
            for r in reviews:
                if r.get("state") == "APPROVED":
                    name = (r.get("user") or {}).get("login", "")
                    if name:
                        approvals.append(name)
        except Exception as e:
            logger.debug("GitHub: reviews failed: %s", e)
        try:
            comments = self._get(f"{base}/comments", headers=headers)
            for v in comments:
                body = (v.get("body") or "").strip()
                if not body:
                    continue
                reviewer_comments.append(ReviewComment(
                    author=(v.get("user") or {}).get("login", ""),
                    text=body,
                    resolved=False,
                    file_path=v.get("path"),
                    line_number=v.get("line"),
                ))
        except Exception as e:
            logger.debug("GitHub: comments failed: %s", e)

        head = meta.get("head") or {}
        base_ref = meta.get("base") or {}

        return PRData(
            pr_id=c.pr_id,
            platform="github",
            pr_url=pr_url,
            title=meta.get("title", ""),
            description=(meta.get("body") or "").strip(),
            state=meta.get("state", "").upper(),
            author=(meta.get("user") or {}).get("login", ""),
            base_branch=(base_ref.get("ref") or ""),
            head_branch=(head.get("ref") or ""),
            created_at=meta.get("created_at", ""),
            merged_at=meta.get("merged_at"),
            changed_files_stat=changed_files_stat,
            full_diff=full_diff,
            commit_messages=commit_messages,
            reviewer_comments=reviewer_comments,
            approvals=approvals,
            unresolved_count=unresolved,
        )

    # ── helpers ────────────────────────────────────────────────────────────────

    def _get(self, url: str, auth=None, headers: Dict = None) -> dict:
        resp = requests.get(
            url,
            auth=auth,
            headers=headers,
            timeout=_TIMEOUT,
            allow_redirects=True,
        )
        resp.raise_for_status()
        return resp.json()
