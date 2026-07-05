"""
config_pr_worker.py — Config PR phase worker.

Sits between PRMergeWaitWorker (pr.merged) and ConfigPRMergeWaiter (config.pr.raised).

Pipeline position:
  PRMergeWaitWorker → [pr.merged] → ConfigPRWorker → [config.pr.raised] → ConfigPRMergeWaiter

Flow:
  1. Fetch Jira description and parse for property changes.
  2. If no property changes found → pass-through immediately.
  3. For each repo type with changes:
       a. Checkout base branch + pull latest.
       b. Create branch: config/<jira-key>/<timestamp>.
       c. Update property files (key=value insert/replace).
       d. Commit + push.
       e. Raise PR on Bitbucket.
  4. Post Jira comment with all PR URLs.
  5. Emit config_pr_urls list to config.pr.raised topic.

Kafka:
  topic_in  = qacopilot.pr.merged
  topic_out = qacopilot.config.pr.raised
  group_key = config_pr
"""
from __future__ import annotations

import logging
import os
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from ..core.config_pr_parser import PropertyChange, parse_jira_description
from ..core.config_repo_client import (
    checkout_base_and_pull,
    commit_and_push,
    create_branch,
    get_repo_config,
    raise_pr,
    update_properties_file,
    update_yaml_file,
)
from ..core.jira_client import JiraClient
from ..core.kafka_config import get_topic
from ..events.schema import QACopilotEvent
from .base_worker import BaseWorker

logger = logging.getLogger(__name__)


class ConfigPRWorker(BaseWorker):
    """
    Raises config property PRs on resources_qa, middleware_pgp_qa,
    and config-resource-server based on Jira description content.

    Pass-through when no property changes are found in the Jira description.
    """

    topic_in   = get_topic("pr_merged")
    topic_out  = get_topic("config_pr_raised")
    stage_name = "config_pr"
    group_key  = "config_pr"

    def process(self, event: QACopilotEvent) -> Dict[str, Any]:
        jira_id = event.jira_id
        payload = event.payload

        # ── Fetch Jira description ─────────────────────────────────────────────
        description = self._fetch_jira_description(jira_id)
        if not description:
            logger.info("[%s] No Jira description — skipping config PRs", jira_id)
            return {**payload, "config_pr_urls": [], "_config_pr": "passthrough_no_description"}

        # ── Parse property changes ─────────────────────────────────────────────
        changes = parse_jira_description(description)
        if not changes:
            logger.info("[%s] No property changes in Jira description — passing through", jira_id)
            return {**payload, "config_pr_urls": [], "_config_pr": "passthrough_no_changes"}

        logger.info(
            "[%s] Found %d property change(s) — raising config PRs",
            jira_id, len(changes),
        )

        # Determine env for config_server base branch
        env = payload.get("env") or os.environ.get("POLLER_ENV") or "ite"

        # ── Group changes by repo_type ─────────────────────────────────────────
        by_repo: Dict[str, List[PropertyChange]] = {}
        for change in changes:
            by_repo.setdefault(change.repo_type, []).append(change)

        # ── Process each repo ──────────────────────────────────────────────────
        branch_name = _make_branch_name(jira_id)
        pr_urls: List[str] = []
        pr_details: List[str] = []

        for repo_type, repo_changes in by_repo.items():
            try:
                pr_url = self._process_repo(
                    jira_id=jira_id,
                    repo_type=repo_type,
                    changes=repo_changes,
                    branch_name=branch_name,
                    env=env,
                )
                if pr_url:
                    pr_urls.append(pr_url)
                    pr_details.append(f"• {repo_type}: {pr_url}")
            except Exception as exc:
                logger.error(
                    "[%s] Config PR failed for repo_type=%s: %s",
                    jira_id, repo_type, exc, exc_info=True,
                )
                raise RuntimeError(
                    f"Config PR creation failed for {repo_type}: {exc}"
                ) from exc

        # ── Post Jira comment with PR URLs ─────────────────────────────────────
        if pr_urls:
            self._post_jira_comment(jira_id, pr_details)

        return {
            **payload,
            "config_pr_urls": pr_urls,
            "_config_pr": "raised",
            "_config_pr_branch": branch_name,
        }

    # ── Repo processing ────────────────────────────────────────────────────────

    def _process_repo(
        self,
        jira_id: str,
        repo_type: str,
        changes: List[PropertyChange],
        branch_name: str,
        env: str,
    ) -> Optional[str]:
        """
        For a single repo type: checkout → branch → update files → commit+push → PR.
        Returns the PR URL.
        """
        repo_cfg = get_repo_config(repo_type)
        local_path = Path(repo_cfg["local_path"]).expanduser()

        # Determine base branch
        if repo_cfg.get("base_branch_from_env"):
            base_branch = env
        else:
            base_branch = repo_cfg["base_branch"]

        remote_url = repo_cfg["remote_url"]

        logger.info(
            "[%s] Processing repo_type=%s  local=%s  base=%s",
            jira_id, repo_type, local_path, base_branch,
        )

        # ── Git: checkout base + create branch ────────────────────────────────
        checkout_base_and_pull(local_path, base_branch)
        create_branch(local_path, branch_name)

        # ── Update files ───────────────────────────────────────────────────────
        files_changed: List[str] = []
        for change in changes:
            file_rel_path = _build_file_path(repo_cfg, change, env)
            file_abs_path = local_path / file_rel_path

            if change.is_yaml:
                update_yaml_file(file_abs_path, change.changes)
            else:
                update_properties_file(file_abs_path, change.changes)

            files_changed.append(str(file_rel_path))
            logger.info(
                "[%s] Updated %s — %d key(s)", jira_id, file_rel_path, len(change.changes)
            )

        # ── Commit + push ──────────────────────────────────────────────────────
        commit_msg = f"[{jira_id}] Config property update — {', '.join(files_changed)}"
        commit_and_push(local_path, branch_name, commit_msg)

        # ── Raise PR ───────────────────────────────────────────────────────────
        pr_title = f"[{jira_id}] Config update — {repo_type}"
        pr_desc = _build_pr_description(jira_id, repo_type, changes, files_changed)

        pr_url = raise_pr(
            remote_url=remote_url,
            branch=branch_name,
            base_branch=base_branch,
            title=pr_title,
            description=pr_desc,
        )

        logger.info("[%s] Config PR raised for %s: %s", jira_id, repo_type, pr_url)
        return pr_url

    # ── Jira helpers ───────────────────────────────────────────────────────────

    def _fetch_jira_description(self, jira_id: str) -> Optional[str]:
        try:
            client = JiraClient()
            issue = client.get_issue(jira_id)
            return (issue.get("fields") or {}).get("description") or ""
        except Exception as exc:
            logger.warning("[%s] Could not fetch Jira description: %s", jira_id, exc)
            return None

    def _post_jira_comment(self, jira_id: str, pr_details: List[str]) -> None:
        comment = (
            "[Codion] 🔧 Config PRs Raised — Please Merge Before Deployment\n\n"
            "The following config property PRs have been raised.\n"
            "**Deployment will be blocked until all PRs are merged.**\n\n"
            + "\n".join(pr_details)
            + "\n\nPlease review, approve, and merge all PRs above."
        )
        try:
            client = JiraClient()
            client.post_comment(jira_id, comment)
            logger.info("[%s] Posted config PR Jira comment", jira_id)
        except Exception as exc:
            logger.warning(
                "[%s] Could not post config PR Jira comment (non-fatal): %s", jira_id, exc
            )


# ── Helpers ────────────────────────────────────────────────────────────────────

def _make_branch_name(jira_id: str) -> str:
    ts = datetime.utcnow().strftime("%Y%m%d-%H%M%S")
    return f"config/{jira_id}/{ts}"


def _build_file_path(repo_cfg: dict, change: PropertyChange, env: str) -> Path:
    """Construct relative file path inside the repo from PropertyChange."""
    template = repo_cfg["path_template"]
    filename = change.filename.lstrip("/")
    rel = template.format(
        env=env,
        service=change.service,
        filename=filename,
    )
    return Path(rel)


def _build_pr_description(
    jira_id: str,
    repo_type: str,
    changes: List[PropertyChange],
    files_changed: List[str],
) -> str:
    lines = [
        f"## Config Property Update — {jira_id}",
        "",
        f"**Repo type:** {repo_type}",
        f"**Jira:** {jira_id}",
        "",
        "### Files changed",
    ]
    for f in files_changed:
        lines.append(f"- `{f}`")
    lines += [
        "",
        "### Changes",
    ]
    for change in changes:
        lines.append(f"\n**{change.service} / {change.filename}**")
        for k, v in change.changes.items():
            lines.append(f"- `{k}` = `{v}`")
    lines += [
        "",
        "---",
        "_Raised automatically by QACopilot ConfigPRWorker_",
    ]
    return "\n".join(lines)
