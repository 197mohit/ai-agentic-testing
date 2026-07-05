"""RepoWorker — consumes jira.fetched, checks out the feature branch, emits repo.ready."""
from __future__ import annotations

import logging
import re
import threading
from typing import Any, Dict, Optional

from ..agents.repo_agent import RepoAgent

# Cap concurrent git-clone operations to avoid overwhelming the network/disk.
# Checkout operations (fast, local) are not gated by this semaphore.
_CLONE_SEMAPHORE = threading.BoundedSemaphore(3)
from ..core.kafka_config import get_topic
from ..events.schema import QACopilotEvent
from .base_worker import BaseWorker, TransientError

logger = logging.getLogger(__name__)

# Codion / Jira comments often use {{feat/foo}}; branch field is sometimes null on workers.
_CODION_AFTER_BRANCH_KW = re.compile(r"branch\s*[:,]\s*\{\{\s*([a-zA-Z0-9/_.\-]+)\s*\}\}", re.IGNORECASE)
_CODION_ANY = re.compile(r"\{\{\s*([a-zA-Z0-9/_.\-]+)\s*\}\}")


def _branch_from_jira_payload(payload: Dict[str, Any]) -> Optional[str]:
    """Recover git branch from comments/description when ``payload['branch']`` is missing."""
    texts: list[str] = []
    for c in payload.get("comments") or []:
        if c:
            texts.append(str(c))
    desc = payload.get("description")
    if desc:
        texts.append(str(desc))
    for t in texts:
        m = _CODION_AFTER_BRANCH_KW.search(t)
        if m:
            cand = m.group(1).strip()
            if _looks_like_git_branch(cand):
                logger.info("repo: derived branch from Codion comment (after 'branch'): %s", cand)
                return cand
    for t in texts:
        for m in _CODION_ANY.finditer(t):
            cand = m.group(1).strip()
            # Prefer plausible refs — skip bare commit hashes like {{7b26b1c4}}
            if _looks_like_git_branch(cand):
                logger.info("repo: derived branch from {{…}} in Jira payload: %s", cand)
                return cand
    return None


def _looks_like_git_branch(s: str) -> bool:
    if not s:
        return False
    low = s.lower()
    if low.endswith(".md") or "context_test" in low:
        return False
    return "/" in s or "-" in s or "_" in s


class RepoWorker(BaseWorker):
    topic_in = get_topic("jira_fetched")
    topic_out = get_topic("repo_ready")
    stage_name = "repo"
    group_key = "repo"

    def process(self, event: QACopilotEvent) -> dict:
        jira_payload = event.payload
        branch = jira_payload.get("branch") or event.metadata.get("branch")

        if not branch or (isinstance(branch, str) and branch.strip().lower() in ("none", "null")):
            derived = _branch_from_jira_payload(jira_payload)
            if derived:
                branch = derived

        service = event.service or jira_payload.get("service", "")
        pr_url = jira_payload.get("pr_url")

        if not service:
            raise ValueError("No service in event — cannot checkout repo")

        logger.info("[%s] service: %s | branch from Jira: %s", event.run_id[:8], service, branch or "none")

        _bad = {"not found", "name", "unknown", "n/a", "none", ""}
        if not branch or branch.lower() in _bad or (
            "/" not in branch and "-" not in branch and "_" not in branch
        ):
            logger.info("[%s] no valid branch (%r) — skipping checkout, diff will run without branch context",
                        event.run_id[:8], branch)
            return {"service": service, "branch": branch or "unknown", "skipped": True, "reason": "no valid branch", "pr_url": pr_url}

        agent = RepoAgent()
        # Batch runs get an isolated worktree; single-Jira runs use the shared checkout.
        batch_run_id = event.run_id if event.batch_id else None

        logger.info("[%s] checking out %s @ %s", event.run_id[:8], service, branch)
        try:
            result = agent.checkout(service, branch, run_id=batch_run_id)
            logger.info("[%s] %s", event.run_id[:8], result)
            return {"service": service, "branch": branch, "result": result, "skipped": False, "pr_url": pr_url}

        except (FileNotFoundError, ValueError):
            # Repo not cloned yet — auto-clone from services.yaml config
            logger.info("[%s] repo not found locally — attempting auto-clone from services.yaml", event.run_id[:8])
            try:
                logger.info("[%s] waiting for clone semaphore (%s)", event.run_id[:8], service)
                with _CLONE_SEMAPHORE:
                    clone_result = agent.clone_service(service)
                logger.info("[%s] %s", event.run_id[:8], clone_result)
            except FileExistsError:
                # Another concurrent worker already cloned this service — proceed to checkout.
                logger.info("[%s] clone race: repo already cloned by sibling worker, continuing", event.run_id[:8])
            except ValueError as e:
                # Service not in services.yaml — cannot clone
                logger.warning("[%s] cannot auto-clone: %s", event.run_id[:8], e)
                return {"service": service, "branch": branch, "skipped": True, "reason": str(e), "pr_url": pr_url}
            except Exception as e:
                logger.warning("[%s] auto-clone failed: %s", event.run_id[:8], e)
                return {"service": service, "branch": branch, "skipped": True, "reason": f"clone failed: {e}", "pr_url": pr_url}

            # Clone succeeded — now checkout the feature branch
            from ..core.config import get_service_config
            svc_cfg = get_service_config(service) or {}
            base_branch = svc_cfg.get("base_branch", "master")

            try:
                result = agent.checkout(service, branch, run_id=batch_run_id)
                logger.info("[%s] checked out feature branch %s after clone", event.run_id[:8], branch)
                return {"service": service, "branch": branch, "result": result, "skipped": False, "pr_url": pr_url}
            except Exception as e:
                # Feature branch doesn't exist remotely. Checking out base_branch would produce
                # a diff of base vs itself (empty) — mark skipped so DiffWorker emits an empty
                # diff and QAWorker logs a visible warning instead of silently degrading quality.
                logger.warning(
                    "[%s] feature branch %r not found on remote (%s) — "
                    "skipping checkout; diff will have no code context",
                    event.run_id[:8], branch, e,
                )
                return {
                    "service": service,
                    "branch": branch,
                    "skipped": True,
                    "reason": f"feature branch {branch!r} not found on remote — no diff context available",
                    "pr_url": pr_url,
                }

        except Exception as e:
            raise TransientError(str(e))


if __name__ == "__main__":
    import logging
    logging.basicConfig(level=logging.INFO)
    RepoWorker().run()
