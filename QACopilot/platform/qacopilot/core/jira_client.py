"""Jira REST API v3 client."""
from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

import requests
from requests.auth import HTTPBasicAuth

from .config import get_jira_url, get_jira_token, get_jira_email

logger = logging.getLogger(__name__)

READY_FOR_QA_STATUS = "Ready For QA"


@dataclass
class JiraIssue:
    key: str
    summary: str
    status: str
    components: List[str]
    description: str
    comments: List[str]
    branch: Optional[str]
    pr_url: Optional[str]
    assignee: Optional[str]
    labels: List[str] = field(default_factory=list)
    raw: Dict[str, Any] = field(default_factory=dict)


def _extract_adf_text(node: Any) -> str:
    """Recursively extract plain text from an Atlassian Document Format node.

    Text nodes carrying a ``link`` mark also emit the link's href inline so
    downstream regex-based extractors (PR URLs, etc.) can recover URLs that
    ADF stores only on ``marks[].attrs.href`` (and never in the visible text).
    """
    if isinstance(node, str):
        return node
    if isinstance(node, dict):
        if node.get("type") == "text":
            text = node.get("text", "")
            for mark in node.get("marks") or []:
                if mark.get("type") == "link":
                    href = ((mark.get("attrs") or {}).get("href") or "").strip()
                    if href and href not in text:
                        text = f"{text} {href}"
                    break
            return text
        if node.get("type") == "inlineCard":
            return (node.get("attrs") or {}).get("url", "")
        parts = []
        for child in node.get("content", []):
            parts.append(_extract_adf_text(child))
        return " ".join(p for p in parts if p.strip())
    if isinstance(node, list):
        return " ".join(_extract_adf_text(n) for n in node)
    return ""


class JiraClient:
    def __init__(self) -> None:
        self.base_url = get_jira_url().rstrip("/")
        email = get_jira_email()
        token = get_jira_token()
        if not self.base_url:
            raise RuntimeError("JIRA_URL not configured. Set JIRA_BASE_URL in .env")
        if not email or not token:
            raise RuntimeError("Set JIRA_EMAIL and JIRA_TOKEN in .env")
        self.auth = HTTPBasicAuth(email, token)
        self.session = requests.Session()
        self.session.auth = self.auth
        self.session.headers.update({"Accept": "application/json", "Content-Type": "application/json"})

    def _get(self, path: str, params: Dict[str, Any] | None = None, base: str | None = None) -> Dict[str, Any]:
        root = base or f"{self.base_url}/rest/api/3"
        url = f"{root}{path}"
        resp = self.session.get(url, params=params, timeout=30)
        resp.raise_for_status()
        return resp.json()

    def _search_issues(self, jql: str, max_results: int, fields: list) -> Dict[str, Any]:
        """Jira Cloud returns 410 Gone for /rest/api/3/search; use /rest/api/3/search/jql."""
        url = f"{self.base_url}/rest/api/3/search/jql"
        payload: Dict[str, Any] = {
            "jql": jql,
            "maxResults": max_results,
            "fields": fields,
        }
        resp = self.session.post(url, json=payload, timeout=60)
        resp.raise_for_status()
        return resp.json()

    def get_issue(self, ticket: str) -> JiraIssue:
        data = self._get(f"/issue/{ticket}", params={"expand": "renderedFields,names"})
        fields = data.get("fields", {})
        issue_id = data.get("id", "")

        # Parse comments with full ADF extraction
        comments_raw = self._get(f"/issue/{ticket}/comment", params={"maxResults": 50})
        comments = []
        for c in comments_raw.get("comments", []):
            body = c.get("body", "")
            if isinstance(body, dict):
                text = _extract_adf_text(body).strip()
            else:
                text = str(body).strip()
            if text:
                comments.append(text)

        # Parse description with ADF extraction
        desc_raw = fields.get("description", "")
        description = _extract_adf_text(desc_raw).strip() if isinstance(desc_raw, dict) else str(desc_raw or "")

        # Branch resolution priority (highest → lowest):
        #   1. Codion {{feat/…}} in comments  — explicitly posted after implementation; most authoritative
        #   2. dev-info API                   — may include any branch the dev pushed (WIP, variable-named)
        #   3. Generic comment patterns        — heuristic extraction
        #   4. Same sources from description
        # {{…}} is ranked above dev-info because Codion posts it deliberately as the final branch;
        # dev-info can link stale/WIP branches (e.g. a JS variable name pushed as a local ref).
        branch = (
            self._extract_double_brace_branch(comments)
            or self._get_branch_from_dev_info(issue_id)
            or self._extract_branch_from_comments(comments)
            or self._extract_branch_from_new_pr_url(comments)
            or self._extract_double_brace_branch([description] if description else [])
            or self._extract_branch_from_comments([description])
            or self._extract_branch_from_new_pr_url([description] if description else [])
        )
        # ADF/plain-text extraction can differ across environments; scan raw API JSON for Codion {{branch}}.
        if not branch:
            branch = self._extract_double_brace_from_raw_json(comments_raw, fields.get("description"))

        components = [c["name"] for c in fields.get("components", [])]
        service_key = components[0].lower().replace(" ", "-") if components else ""
        pr_url: Optional[str] = None

        # Priority 1: Codion pipeline-complete summary in the latest comment —
        # explicit `[<repo-slug>] PR <url>` line pinned to the service's repo.
        if service_key:
            pr_url = self._extract_service_pr_from_latest_comment(comments, service_key)

        if not pr_url:
            pr_candidates: List[str] = []
            pr_candidates.extend(self._get_prs_from_dev_info(issue_id))
            pr_candidates.extend(self._extract_pr_urls_from_comments(comments))
            if service_key:
                from .bitbucket_client import select_service_pr_url

                pr_url = select_service_pr_url(pr_candidates, service_key)
            elif pr_candidates:
                pr_url = pr_candidates[0]

        return JiraIssue(
            key=data["key"],
            summary=fields.get("summary", ""),
            status=fields.get("status", {}).get("name", ""),
            components=components,
            description=description,
            comments=comments,
            branch=branch,
            pr_url=pr_url,
            assignee=fields.get("assignee", {}).get("displayName") if fields.get("assignee") else None,
            labels=fields.get("labels", []),
            raw=data,
        )

    def get_ready_for_qa_issues(self, project: str = "PG", max_results: int = 20) -> List[JiraIssue]:
        jql = f'project = {project} AND status = "{READY_FOR_QA_STATUS}" ORDER BY updated DESC'
        field_list = ["summary", "status", "components", "assignee", "labels"]
        data = self._search_issues(jql, max_results, field_list)
        issues = []
        for item in data.get("issues", []):
            try:
                issues.append(self.get_issue(item["key"]))
            except Exception as e:
                logger.warning("Failed to fetch issue %s: %s", item.get("key", "?"), e)
        return issues

    def branch_from_issue_body(self, issue: JiraIssue) -> Optional[str]:
        """Re-scan comments + description (Kafka worker belt-and-suspenders if ``issue.branch`` is unset)."""
        texts: List[str] = []
        texts.extend(issue.comments or [])
        if issue.description:
            texts.append(issue.description)
        return (
            self._extract_double_brace_branch(texts)
            or self._extract_branch_from_comments(texts)
            or self._extract_branch_from_new_pr_url(texts)
        )

    def _extract_branch_from_new_pr_url(self, texts: List[str]) -> Optional[str]:
        """Extract source branch from Bitbucket 'create PR' URLs in comments.

        Handles: .../pull-requests/new?source=feat/PG-6517&dest=revamp_redirection
        Returns the source branch, or None.
        """
        import re as _re
        _NEW_PR = _re.compile(
            r"https?://bitbucket\.org/[^/\s]+/[^/\s]+/pull-requests/new\?[^\s\"<>]*source=([a-zA-Z0-9/_.\-]+)",
            _re.IGNORECASE,
        )
        for text in texts:
            m = _NEW_PR.search(text or "")
            if m:
                branch = m.group(1).split("&")[0].strip()
                if branch:
                    logger.info("branch from new-PR URL: %s", branch)
                    return branch
        return None

    def get_new_pr_info_from_comments(self, issue: "JiraIssue") -> Optional[dict]:
        """Return {'workspace', 'repo', 'source_branch', 'dest_branch'} parsed from a
        Bitbucket 'create PR' URL found in comments/description, or None."""
        from .bitbucket_client import parse_new_pr_url
        import re as _re
        _URL_PAT = _re.compile(
            r"https?://bitbucket\.org/[^\s\"<>]*pull-requests/new[^\s\"<>]*",
            _re.IGNORECASE,
        )
        texts = list(issue.comments or []) + ([issue.description] if issue.description else [])
        for text in reversed(texts):   # newest comment first
            for m in _URL_PAT.finditer(text or ""):
                info = parse_new_pr_url(m.group(0).rstrip(".,;:)]"))
                if info and info.get("source_branch"):
                    return info
        return None

    def get_parent_issue(self, ticket: str) -> Optional["JiraIssue"]:
        """Return the full JiraIssue for the parent Epic/Task of *ticket*, or None.

        Tries both Jira link styles:
          - fields.parent.key          (team-managed / next-gen projects)
          - fields["Epic Link"] custom field  (classic / company-managed)
        """
        try:
            data = self._get(f"/issue/{ticket}", params={"fields": "parent,customfield_10014"})
            fields = data.get("fields", {})

            parent_key = (fields.get("parent") or {}).get("key")
            if not parent_key:
                parent_key = fields.get("customfield_10014")

            if not parent_key:
                logger.debug("get_parent_issue: no parent found for %s", ticket)
                return None

            logger.info("get_parent_issue: %s → parent %s", ticket, parent_key)
            return self.get_issue(parent_key)

        except Exception as exc:
            logger.debug("get_parent_issue: lookup failed for %s: %s", ticket, exc)
            return None

    def get_parent_epic_branch(self, ticket: str) -> Optional[str]:
        """Return the branch from the parent Epic of *ticket*, or None."""
        parent = self.get_parent_issue(ticket)
        if parent and parent.branch:
            logger.info("branch_from_parent_epic: using parent %s branch: %s", parent.key, parent.branch)
        return parent.branch if parent else None

    @staticmethod
    def extract_design_doc_urls(text: str) -> List[Dict[str, str]]:
        """Extract Confluence page URLs from Jira description text.

        Handles two forms:
          - Labeled:   [PRD] https://…/wiki/spaces/…/pages/{id}/…
          - Unlabeled: https://…/wiki/spaces/…/pages/{id}/…  (no bracket prefix)

        Returns a list of dicts: {"label": "PRD"|"HLD"|"SA"|"LLD"|"UNLABELED",
                                   "url": "<full url>", "page_id": "<numeric id>"}
        Deduplicates by page_id — labeled entries take precedence over unlabeled.
        """
        if not text:
            return []

        labeled_re = re.compile(
            r'\[(PRD|HLD|SA|LLD)\]\s*(https?://\S+/wiki/\S+)', re.IGNORECASE
        )
        unlabeled_re = re.compile(
            r'https?://\S+/wiki/spaces/\S+/pages/(\d+)\S*'
        )
        page_id_re = re.compile(r'/pages/(\d+)')

        results: List[Dict[str, str]] = []
        seen_page_ids: set = set()

        for m in labeled_re.finditer(text):
            url = m.group(2).rstrip('.,;:)"')
            pid_m = page_id_re.search(url)
            if pid_m:
                pid = pid_m.group(1)
                if pid not in seen_page_ids:
                    seen_page_ids.add(pid)
                    results.append({"label": m.group(1).upper(), "url": url, "page_id": pid})

        for m in unlabeled_re.finditer(text):
            pid = m.group(1)
            if pid not in seen_page_ids:
                url = m.group(0).rstrip('.,;:)"')
                seen_page_ids.add(pid)
                results.append({"label": "UNLABELED", "url": url, "page_id": pid})

        return results

    def _extract_double_brace_from_raw_json(
        self, comments_raw: Dict[str, Any], description_field: Any
    ) -> Optional[str]:
        """Match ``{{feat/foo}}`` inside serialized Jira payloads (bypasses ADF text quirks)."""
        pat = re.compile(r"\{\{\s*([a-zA-Z0-9/_.\-]+)\s*\}\}")
        blobs = [json.dumps(comments_raw, default=str)]
        if description_field:
            blobs.append(json.dumps(description_field, default=str))
        for blob in blobs:
            for m in pat.finditer(blob):
                cleaned = self._sanitize_branch_value(m.group(1))
                if cleaned:
                    logger.info("branch from raw Jira JSON {{…}} scan: %s", cleaned)
                    return cleaned
        return None

    @staticmethod
    def _normalize_branch_markup(text: str) -> str:
        """Jira ADF occasionally uses fullwidth braces instead of ASCII ``{{ … }}``."""
        if not text:
            return text
        return text.replace("\uff5b", "{").replace("\uff5d", "}")

    def _extract_double_brace_branch(self, texts: List[str]) -> Optional[str]:
        """Last-resort: ``{{feat/foo}}`` style placeholders Codion comments use."""
        pat = re.compile(r"\{\{\s*([a-zA-Z0-9/_.\-]+)\s*\}\}")
        for raw in texts:
            t = self._normalize_branch_markup((raw or "").strip())
            if not t:
                continue
            for m in pat.finditer(t):
                cleaned = self._sanitize_branch_value(m.group(1))
                if cleaned:
                    logger.info("branch from {{…}} placeholder: %s", cleaned)
                    return cleaned
        return None

    def _sanitize_branch_value(self, raw: Optional[str]) -> Optional[str]:
        """Return a plausible git branch name, or None if *raw* is a report path / doc / artifact."""
        if not raw:
            return None
        s = raw.strip().splitlines()[0].strip()
        if not s:
            return None
        low = s.lower()
        for ext in self._FILE_EXTENSIONS:
            if low.endswith(ext.lower()):
                logger.info("Ignoring Jira branch candidate (file extension): %s", s)
                return None
        if "context_test" in low:
            logger.info("Ignoring Jira branch candidate (context_test artifact path): %s", s)
            return None
        if "outputs/" in low or low.startswith("outputs/"):
            logger.info("Ignoring Jira branch candidate (outputs path): %s", s)
            return None
        if "tech-solutioning" in low or low.endswith("-solutioning"):
            logger.info("Ignoring Jira branch candidate (Confluence doc slug): %s", s)
            return None
        # Leading dot → CSS class (.ptm-arrow-icon), hidden file, or invalid git ref.
        if s.startswith("."):
            logger.info("Ignoring Jira branch candidate (starts with dot — CSS class or invalid ref): %s", s)
            return None
        # Pure camelCase / alphanumeric only (no '/', '-', '_') — almost certainly a
        # variable name or WIP local ref, not an authoritative feature branch.
        if re.match(r"^[a-zA-Z][a-zA-Z0-9]+$", s):
            logger.info("Ignoring Jira branch candidate (pure alphanumeric — looks like variable name): %s", s)
            return None
        # Dot-separated but no '/' or '-': looks like a JS property path (obj.prop.value),
        # a Java package (com.paytm.foo), or a numeric version (1.2.3) — not a branch.
        if "." in s and "/" not in s and "-" not in s:
            logger.info("Ignoring Jira branch candidate (dot-separated, no slash/hyphen — looks like property path or package): %s", s)
            return None
        return s

    def _get_branch_from_dev_info(self, issue_id: str) -> Optional[str]:
        """Query Jira dev-status API for linked branches."""
        if not issue_id:
            return None
        for app_type in ("stash", "github", "bitbucket"):
            try:
                data = self._get(
                    "/detail",
                    params={"issueId": issue_id, "applicationType": app_type, "dataType": "branch"},
                    base=f"{self.base_url}/rest/dev-status/1.0/issue",
                )
                for detail in data.get("detail", []):
                    for b in detail.get("branches", []):
                        name = b.get("name")
                        if not name:
                            continue
                        cleaned = self._sanitize_branch_value(name)
                        if cleaned:
                            logger.info("dev-info API (%s) found branch: %s", app_type, cleaned)
                            return cleaned
                        logger.info(
                            "dev-info API (%s) returned implausible ref (ignored): %s",
                            app_type,
                            name,
                        )
                logger.debug("dev-info API (%s): no branches in response", app_type)
            except Exception as e:
                logger.debug("dev-info API (%s) failed: %s", app_type, e)
        return None

    def _get_prs_from_dev_info(self, issue_id: str) -> List[str]:
        """Collect linked PR URLs from Jira dev-status (stash, bitbucket, github)."""
        if not issue_id:
            return []
        urls: List[str] = []
        seen: set = set()
        for app_type in ("stash", "bitbucket", "github"):
            try:
                data = self._get(
                    "/detail",
                    params={"issueId": issue_id, "applicationType": app_type, "dataType": "pullrequest"},
                    base=f"{self.base_url}/rest/dev-status/1.0/issue",
                )
                for detail in data.get("detail", []):
                    for pr in detail.get("pullRequests", []):
                        url = (pr.get("url") or "").strip()
                        if url and url not in seen:
                            seen.add(url)
                            urls.append(url)
                            logger.info("dev-info API (%s) found PR: %s", app_type, url)
                if not urls:
                    logger.debug("dev-info API (%s): no PRs in response", app_type)
            except Exception as e:
                logger.debug("dev-info API (%s) PR lookup failed: %s", app_type, e)
        return urls

    _INVALID_BRANCH_WORDS = {
        "name", "not", "found", "unknown", "available", "the", "a", "an",
        "is", "was", "be", "been", "has", "have", "in", "on", "at", "to",
    }

    # File extensions that indicate a path, not a branch name
    _FILE_EXTENSIONS = {
        ".md", ".xml", ".java", ".txt", ".json", ".yaml", ".yml", ".properties", ".py", ".sh",
        ".js", ".ts", ".jsx", ".tsx", ".css", ".scss", ".html", ".vue", ".kt", ".go", ".rb",
    }

    def _extract_branch_from_comments(self, comments: List[str]) -> Optional[str]:
        _bc = r"[a-zA-Z0-9/_.\-]+"
        patterns = [
            # Template syntax: {{feat/PG-5423}} or {{ tests/my-branch }}
            rf"\{{\{{[\s]*({_bc})[\s]*\}}\}}",
            # "branch name: X" / "branch name is X" / "branch name = X"
            rf"branch\s+name[\s:=is]+({_bc})",
            # "branch: X" / "branch - X" / "branch = X" (any non-word separator)
            rf"branch[\s:=\-]+({_bc})",
            # Context keywords: "checkout X", "on branch X", "created branch X", "raised PR for X", "working on X"
            rf"(?:checkout|on\s+branch|created\s+branch|raised\s+pr\s+for|working\s+on)\s+({_bc})",
            # Explicit Paytm-convention prefixes (feature/, tests/, fix/, refactor/, etc.)
            rf"((?:feature|bugfix|hotfix|release|tests?|fix|refactor)/\s*{_bc})",
            # DEV_xxx / dev_xxx / dev1_xxx patterns
            rf"(DEV\d*[/_]{_bc})",
            rf"(dev\d*[/_]{_bc})",
            # Ticket-keyed: PG-5850-fix, PG-5850_desc (at least 3 chars after ticket key)
            r"([A-Z]+-\d+[-_][a-zA-Z0-9/_.\-]{3,})",
        ]
        # Newest comments first — Codion Apply-Fixes / Implementation blocks are usually latest.
        for comment in reversed(comments):
            comment = self._normalize_branch_markup(comment)
            for pattern in patterns:
                match = re.search(pattern, comment, re.IGNORECASE)
                if match:
                    candidate = match.group(1).strip().rstrip(".,;:)")
                    if candidate.lower() in self._INVALID_BRANCH_WORDS:
                        continue
                    cleaned = self._sanitize_branch_value(candidate)
                    if not cleaned:
                        continue
                    # Generic "branch: X" — require it to look like a branch (has / - or _)
                    if pattern.startswith(rf"branch[\s") and "/" not in cleaned and "-" not in cleaned and "_" not in cleaned:
                        continue
                    logger.info("branch extracted from comment pattern (%s): %s", pattern, cleaned)
                    return cleaned
        return None

    def _extract_pr_urls_from_comments(self, comments: List[str]) -> List[str]:
        patterns = [
            # Bitbucket Server: https://bitbucket.paytmpayments.com/projects/PG/repos/foo/pull-requests/142
            r"(https?://[a-zA-Z0-9._-]+/projects/[A-Z0-9_-]+/repos/[^/\s]+/pull-requests/\d+)",
            # Bitbucket Cloud: https://bitbucket.org/workspace/repo/pull-requests/42
            r"(https?://bitbucket\.org/[^/\s]+/[^/\s]+/pull-requests?/\d+)",
            # GitHub: https://github.com/org/repo/pull/99
            r"(https?://github\.com/[^/\s]+/[^/\s]+/pull/\d+)",
            # Generic fallback: any URL containing pull or pr (original pattern)
            r"(https?://[^\s]+(?:pull|pr)[^\s]*)",
        ]
        urls: List[str] = []
        seen: set = set()
        for comment in comments:
            for pattern in patterns:
                match = re.search(pattern, comment, re.IGNORECASE)
                if match:
                    url = match.group(1).rstrip(".,;:)]")
                    if url not in seen:
                        seen.add(url)
                        urls.append(url)
        return urls

    def _extract_service_pr_from_latest_comment(
        self,
        comments: List[str],
        service: str,
    ) -> Optional[str]:
        """Pick the PR URL whose bracketed component label matches the service.

        Walks comments newest-first (Jira returns oldest-first in our list) and
        matches Codion's pipeline-complete shape ``[<repo-slug>] PR <url>``.
        Returns the first URL whose ``<repo-slug>`` is one of the service's
        configured repo slugs (e.g. ``insta`` → ``instaproxy``).
        """
        if not service or not comments:
            return None
        try:
            from .bitbucket_client import get_service_repo_slugs
        except Exception:
            return None
        slugs = get_service_repo_slugs(service)
        if not slugs:
            return None
        slug_alt = "|".join(re.escape(s) for s in slugs)
        url_alt = (
            r"https?://[a-zA-Z0-9._-]+/projects/[A-Z0-9_-]+/repos/[^/\s]+/pull-requests/\d+"
            r"|https?://bitbucket\.org/[^/\s]+/[^/\s]+/pull-requests?/\d+"
            r"|https?://github\.com/[^/\s]+/[^/\s]+/pull/\d+"
        )
        # `[slug]` then any non-newline filler (PR label, whitespace), then the URL.
        pattern = re.compile(
            rf"\[\s*(?:{slug_alt})\s*\][^\n]*?({url_alt})",
            re.IGNORECASE,
        )
        for comment in reversed(comments):
            match = pattern.search(comment or "")
            if match:
                return match.group(1).rstrip(".,;:)]")
        return None

    def assign_issue(self, ticket: str, email: str) -> None:
        """Reassign a Jira ticket to the user with the given email address.

        Looks up the Jira Cloud accountId for the email first, then PUTs
        to /rest/api/3/issue/{ticket}/assignee.
        """
        # 1. Resolve email → accountId
        search_url = f"{self.base_url}/rest/api/3/user/search"
        resp = self.session.get(search_url, params={"query": email}, timeout=30)
        resp.raise_for_status()
        users = resp.json()
        if not users:
            raise ValueError(f"No Jira user found for email: {email}")
        account_id = users[0]["accountId"]

        # 2. PUT assignee
        url = f"{self.base_url}/rest/api/3/issue/{ticket}/assignee"
        resp = self.session.put(url, json={"accountId": account_id}, timeout=30)
        resp.raise_for_status()
        logger.info("Assigned %s to %s (accountId=%s)", ticket, email, account_id)

    def transition_issue(self, ticket: str, status_name: str) -> None:
        """Transition a Jira ticket to the named status (case-insensitive match).

        Fetches available transitions first, finds the one whose name matches
        ``status_name``, then POSTs to /rest/api/3/issue/{ticket}/transitions.
        """
        # 1. Fetch available transitions
        url = f"{self.base_url}/rest/api/3/issue/{ticket}/transitions"
        resp = self.session.get(url, timeout=30)
        resp.raise_for_status()
        transitions = resp.json().get("transitions", [])

        match = next(
            (t for t in transitions if t["name"].lower() == status_name.lower()),
            None,
        )
        if not match:
            available = [t["name"] for t in transitions]
            raise ValueError(
                f"No transition named '{status_name}' for {ticket}. "
                f"Available: {available}"
            )

        # 2. POST transition
        resp = self.session.post(url, json={"transition": {"id": match["id"]}}, timeout=30)
        resp.raise_for_status()
        logger.info("Transitioned %s → '%s' (id=%s)", ticket, status_name, match["id"])

    def post_comment(self, ticket: str, body: str) -> None:
        """Post a plain-text comment on a Jira ticket (Atlassian Document Format v3).

        Each line becomes its own ADF paragraph so newlines render correctly in Jira Cloud.
        Blank lines produce an empty paragraph (visual spacing).
        """
        url = f"{self.base_url}/rest/api/3/issue/{ticket}/comment"
        paragraphs = []
        for line in body.split("\n"):
            if line.strip():
                paragraphs.append({
                    "type": "paragraph",
                    "content": [{"type": "text", "text": line}],
                })
            else:
                paragraphs.append({"type": "paragraph", "content": []})
        payload = {
            "body": {
                "type": "doc",
                "version": 1,
                "content": paragraphs,
            }
        }
        resp = self.session.post(url, json=payload, timeout=30)
        resp.raise_for_status()
        logger.info("Posted comment on %s", ticket)
