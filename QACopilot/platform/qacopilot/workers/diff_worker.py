"""DiffWorker — consumes repo.ready, generates diff + LLM summary, emits diff.done.

PR-first strategy (Phase 13):
  1. Load Jira artifact → get pr_url.
  2. If pr_url present → PRReader fetches Bitbucket/GitHub PR data.
  3. pr_sufficiency.score_or_fallback() produces a ConfidenceResult:
       pr_analysis (≥0.65) → ChangeContext.from_pr()    — git diff skipped
       hybrid      (≥0.40) → ChangeContext.from_hybrid() — PR + git diff merged
       git_diff    (<0.40) → ChangeContext.from_git()    — existing git path
  4. full_diff written to disk (5 MB cap); payload extended with PR keys.
"""
from __future__ import annotations

import logging

from ..agents.pr_agent import PRAgent
from ..core.change_context import ChangeContext
from ..core.kafka_config import get_topic
from ..core.pr_reader import PRReader
from ..core.pr_sufficiency import score_or_fallback
from ..core.run_state import load_artifact
from ..events.schema import QACopilotEvent
from ..llm.phases import DIFF_SUMMARY
from ..llm.router import get_provider_for_phase
from ..llm.gemini_provider import GeminiQuotaExhaustedError, is_gemini_quota_exhausted
from .base_worker import BaseWorker, TransientError

logger = logging.getLogger(__name__)

_DIFF_MAX_BYTES = 5 * 1024 * 1024  # 5 MB OOM guard


class DiffWorker(BaseWorker):
    topic_in = get_topic("repo_ready")
    topic_out = get_topic("diff_done")
    stage_name = "diff"
    group_key = "diff"

    def process(self, event: QACopilotEvent) -> dict:
        service = event.service or event.payload.get("service", "")
        base = event.metadata.get("base")
        llm_override = event.metadata.get("llm")
        repo_skipped = event.payload.get("skipped", False)

        if not service:
            raise ValueError("No service in event")

        logger.info("[%s] service=%s | base=%s | repo_skipped=%s",
                    event.run_id[:8], service, base or "auto", repo_skipped)

        # ── Load Jira artifact (needed by all paths) ───────────────────────────
        jira_art = load_artifact(event.run_id, "jira") or {}
        pr_url   = jira_art.get("pr_url")
        branch   = jira_art.get("branch") or event.payload.get("branch")

        batch_run_id = event.run_id if event.batch_id else None

        change_ctx: ChangeContext | None = None

        # ══════════════════════════════════════════════════════════════════════
        # Case 1 — Open PR available (pr_url is a numeric Bitbucket/GitHub PR)
        #   → diff directly from the PR (source..dest as defined in the PR)
        #   → works regardless of whether repo checkout succeeded or was skipped
        # ══════════════════════════════════════════════════════════════════════
        if pr_url:
            logger.info("[%s] [Case 1] pr_url found → PR-first diff: %s", event.run_id[:8], pr_url)
            pr_data = None
            fetch_error: str | None = None
            try:
                pr_data = PRReader().read(pr_url)
            except Exception as e:
                fetch_error = str(e)
                logger.warning("[%s] PRReader raised: %s", event.run_id[:8], e)

            result = score_or_fallback(pr_data, fetch_error)
            logger.info(
                "[%s] PR sufficiency: %.2f → %s | fallback=%s",
                event.run_id[:8], result.score, result.decision,
                result.fallback_reason or "none",
            )

            if result.decision == "pr_analysis" and pr_data:
                change_ctx = ChangeContext.from_pr(pr_data, result, event.jira_id, service)
                logger.info("[%s] Case 1: pr_analysis (%.2f) — git diff skipped", event.run_id[:8], result.score)

            elif result.decision == "hybrid" and pr_data:
                logger.info("[%s] Case 1: hybrid (%.2f) — augmenting with git diff", event.run_id[:8], result.score)
                try:
                    git_data = PRAgent(llm_override=llm_override).generate_diff(
                        service, base, run_id=batch_run_id
                    )
                    change_ctx = ChangeContext.from_hybrid(pr_data, git_data, result, event.jira_id, service)
                except Exception as e:
                    logger.warning("[%s] git diff failed in hybrid — PR only: %s", event.run_id[:8], e)
                    change_ctx = ChangeContext.from_pr(pr_data, result, event.jira_id, service)

            else:
                logger.info("[%s] Case 1: low PR confidence (%.2f) — falling through to git/API diff",
                            event.run_id[:8], result.score)
                # change_ctx stays None → falls through to Case 2

        # ══════════════════════════════════════════════════════════════════════
        # Case 2a — No PR, branch available, repo checkout succeeded
        #   → git diff (branch vs services.yaml base_branch)
        # ══════════════════════════════════════════════════════════════════════
        if change_ctx is None and branch and not repo_skipped:
            logger.info("[%s] [Case 2a] no PR, repo ok → git diff: %s vs %s",
                        event.run_id[:8], branch, base or "services.yaml base")
            try:
                git_data = PRAgent(llm_override=llm_override).generate_diff(
                    service, base, run_id=batch_run_id
                )
                change_ctx = ChangeContext.from_git(git_data, event.jira_id, service)
                logger.info("[%s] Case 2a: git diff ready — %d files | %s",
                            event.run_id[:8], len(change_ctx.changed_files),
                            change_ctx.diff_stat[:80] or "empty")
            except Exception as e:
                raise TransientError(str(e))

        # ══════════════════════════════════════════════════════════════════════
        # Case 2b — No PR, branch available, repo was skipped
        #   → Bitbucket API branch-comparison diff (branch vs services.yaml base_branch)
        # ══════════════════════════════════════════════════════════════════════
        if change_ctx is None and branch and repo_skipped:
            logger.info("[%s] [Case 2b] no PR, repo skipped → Bitbucket API diff for branch: %s",
                        event.run_id[:8], branch)
            try:
                from ..core.config import get_service_config
                from ..core.bitbucket_client import fetch_branch_comparison_diff, get_bitbucket_coords_for_service

                svc_cfg = get_service_config(service) or {}
                api_base = base or svc_cfg.get("base_branch", "master")
                coords = get_bitbucket_coords_for_service(service)
                if coords:
                    ws, repo_slug = coords[0]
                    raw_diff = fetch_branch_comparison_diff(ws, repo_slug, branch, api_base)
                    if raw_diff:
                        git_data = {
                            "diff": raw_diff,
                            "stat": f"Bitbucket API: {branch} vs {api_base} ({ws}/{repo_slug})",
                            "changed_files": [],
                        }
                        change_ctx = ChangeContext.from_git(git_data, event.jira_id, service)
                        change_ctx.fallback_reason = f"repo_skipped:bitbucket_api:{api_base}"
                        logger.info("[%s] Case 2b: Bitbucket API diff — %d bytes vs base=%s",
                                    event.run_id[:8], len(raw_diff), api_base)
                    else:
                        logger.warning("[%s] Case 2b: Bitbucket API returned empty diff", event.run_id[:8])
                else:
                    logger.warning("[%s] Case 2b: no Bitbucket coords for service %s", event.run_id[:8], service)
            except Exception as _e:
                logger.warning("[%s] Case 2b: Bitbucket API diff failed: %s", event.run_id[:8], _e)

        # ══════════════════════════════════════════════════════════════════════
        # Case 3 — No PR, no branch (or all above failed)
        #   → jira_only context (ticket description + comments only)
        # ══════════════════════════════════════════════════════════════════════
        if change_ctx is None:
            logger.info("[%s] [Case 3] no PR, no branch → jira_only context", event.run_id[:8])
            change_ctx = ChangeContext.jira_only(jira_id=event.jira_id, service=service)
            # jira_only: no code diff available — build summary from Jira artifact directly.
            # Skips the haiku LLM call; the Jira description is more informative than
            # what an LLM would produce from an empty diff prompt.
            _jira_title = (jira_art.get("summary") or "").strip()
            _jira_desc = (jira_art.get("description") or "").strip()
            _jira_comments = jira_art.get("comments") or []
            _parts = []
            if _jira_title:
                _parts.append(f"Ticket: {_jira_title}")
            if _jira_desc:
                _parts.append(_jira_desc[:2000])
            if _jira_comments:
                _recent = "\n".join(str(c) for c in _jira_comments[-3:])
                _parts.append(f"Recent comments:\n{_recent[:500]}")
            change_ctx.summary = (
                "[No code diff — Jira context only]\n\n" + "\n\n".join(_parts)
                if _parts
                else "[No code diff or Jira description available]"
            )
            logger.info(
                "[%s] jira_only: LLM skipped — summary from Jira artifact (%d chars)",
                event.run_id[:8], len(change_ctx.summary),
            )

        else:
            # ── LLM summarization (all paths that have actual diff) ────────────
            logger.info("[%s] summarising diff (%s) | source=%s confidence=%.2f",
                        event.run_id[:8], llm_override or "default", change_ctx.source, change_ctx.confidence)
            from ..core.diff_summary_prompt import build_diff_summary_prompt_from_context

            llm = get_provider_for_phase(DIFF_SUMMARY, llm_override=llm_override)
            prompt = build_diff_summary_prompt_from_context(
                event.jira_id,
                change_ctx,
            )

            try:
                import concurrent.futures as _cf
                with _cf.ThreadPoolExecutor(max_workers=1) as _ex:
                    _fut = _ex.submit(llm.complete, prompt)
                    try:
                        resp = _fut.result(timeout=120)
                    except _cf.TimeoutError as _te:
                        raise TransientError(f"LLM summarization timed out after 120s: {_te}")
            except TransientError:
                raise
            except GeminiQuotaExhaustedError:
                raise
            except Exception as e:
                if is_gemini_quota_exhausted(e):
                    raise GeminiQuotaExhaustedError(str(e)) from e
                raise TransientError(f"LLM summarization failed: {e}")

            change_ctx.summary = resp.text

        # ── Write full diff to disk (5 MB cap) ────────────────────────────────
        full_diff_path = ""
        if change_ctx.full_diff:
            from datetime import datetime as _dt
            from ..utils.file_utils import OUTPUTS_DIR
            diff_dir = OUTPUTS_DIR / "diffs"
            diff_dir.mkdir(parents=True, exist_ok=True)
            ts = _dt.now().strftime("%Y%m%d_%H%M%S")
            diff_file = diff_dir / f"full_diff_{event.jira_id}_{event.run_id[:8]}_{ts}.txt"
            encoded = change_ctx.full_diff.encode("utf-8")
            if len(encoded) > _DIFF_MAX_BYTES:
                logger.warning("[%s] full_diff truncated %d → %d bytes (5 MB cap)",
                               event.run_id[:8], len(encoded), _DIFF_MAX_BYTES)
                encoded = encoded[:_DIFF_MAX_BYTES]
            diff_file.write_bytes(encoded)
            full_diff_path = str(diff_file)
            logger.info("[%s] full_diff written → %s (%d bytes) [source=%s]",
                        event.run_id[:8], full_diff_path, len(encoded), change_ctx.source)

        from ..utils.metrics_writer import record_diff_decision
        record_diff_decision(
            run_id=event.run_id,
            jira_id=event.jira_id,
            service=service,
            source=change_ctx.source,
            confidence=change_ctx.confidence,
            changed_files_count=len(change_ctx.changed_files),
            pr_url=change_ctx.pr_url,
            fallback_reason=change_ctx.fallback_reason,
        )

        payload = change_ctx.to_diff_payload()
        payload["service"] = service
        payload["full_diff_path"] = full_diff_path
        return payload


if __name__ == "__main__":
    import logging
    logging.basicConfig(level=logging.INFO)
    DiffWorker().run()
