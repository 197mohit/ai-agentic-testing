"""Sequential pipeline runner — executes agents in order and updates SQLite state."""
from __future__ import annotations

import threading
from typing import Optional

from ..agents.jira_agent import JiraAgent
from ..agents.memory_agent import MemoryAgent
from ..agents.pr_agent import PRAgent
from ..agents.qa_agent import QAAgent
from ..core.run_state import complete_run, fail_run, load_artifact, save_artifact
from . import state as db


class PipelineRunner:
    def __init__(
        self,
        run_id: str,
        jira_id: str,
        service: Optional[str] = None,
        base: Optional[str] = None,
        llm: Optional[str] = None,
        full: bool = False,
        skip_memory: bool = False,
        max_repair_attempts: int = 1,
        compile_gate_enabled: bool = True,
    ) -> None:
        self.run_id = run_id
        self.jira_id = jira_id
        self.service = service
        self.base = base
        self.llm = llm
        self.full = full
        self.skip_memory = skip_memory
        self.max_repair_attempts = max(0, int(max_repair_attempts))
        self.compile_gate_enabled = bool(compile_gate_enabled)

    def _emit(self, stage: str, status: str, payload: dict = None, error: str = None) -> None:
        db.add_event(self.run_id, f"stage.{status}", stage, status, payload, error)
        db.update_run(self.run_id, current_stage=stage)
        if status == "failed":
            fail_run(self.run_id, stage, error or "unknown error")
            db.update_run(self.run_id, status="failed", error=f"{stage}: {error}")

    def run(self) -> None:
        db.update_run(self.run_id, status="running")
        issue = None
        diff_summary = ""

        # ── Stage 1: Jira ──────────────────────────────────────────────────────
        self._emit("jira", "started")
        try:
            agent = JiraAgent()
            issue = agent.fetch(self.jira_id)
            svc = self.service or (
                issue.components[0].lower().replace(" ", "-") if issue.components else None
            )
            if not svc:
                raise ValueError("Cannot determine service — pass service in request")
            self.service = svc
            artifact = {
                "key": issue.key,
                "summary": issue.summary,
                "status": issue.status,
                "components": issue.components,
                "labels": issue.labels,
                "branch": issue.branch,
                "pr_url": issue.pr_url,
                "assignee": issue.assignee,
                "comments": issue.comments[-20:],
                "description": issue.description[:3000],
            }
            save_artifact(self.run_id, "jira", artifact)
            db.update_run(self.run_id, service=svc)

            from ..workers.ta_doc_helpers import trigger_ta_doc_generation

            ta_doc = trigger_ta_doc_generation(
                self.jira_id,
                run_id=self.run_id,
                log_run_id=self.run_id[:8],
            )
            artifact["ta_doc"] = {
                "success": ta_doc.get("success"),
                "skipped": ta_doc.get("skipped"),
                "error": ta_doc.get("error"),
                "reason": ta_doc.get("reason"),
            }
            save_artifact(self.run_id, "jira", artifact)

            self._emit("jira", "completed", {"key": issue.key, "service": svc, "ta_doc": artifact["ta_doc"]})
        except Exception as e:
            self._emit("jira", "failed", error=str(e))
            return

        # ── Stage 2: Diff (PR-first strategy, mirrors DiffWorker) ────────────────
        self._emit("diff", "started")
        try:
            from ..core.change_context import ChangeContext
            from ..core.pr_reader import PRReader
            from ..core.pr_sufficiency import score_or_fallback
            # Load Jira artifact to get pr_url (written in Stage 1 above)
            jira_art = load_artifact(self.run_id, "jira") or {}
            pr_url = jira_art.get("pr_url")

            change_ctx: ChangeContext | None = None

            if pr_url:
                pr_data = None
                fetch_error = None
                try:
                    pr_data = PRReader().read(pr_url)
                except Exception as _e:
                    fetch_error = str(_e)

                result = score_or_fallback(pr_data, fetch_error)

                if result.decision == "pr_analysis" and pr_data:
                    change_ctx = ChangeContext.from_pr(pr_data, result, self.jira_id, self.service)
                elif result.decision == "hybrid" and pr_data:
                    try:
                        git_data = PRAgent(llm_override=self.llm).generate_diff(self.service, self.base)
                        change_ctx = ChangeContext.from_hybrid(pr_data, git_data, result, self.jira_id, self.service)
                    except Exception:
                        change_ctx = ChangeContext.from_pr(pr_data, result, self.jira_id, self.service)

            if change_ctx is None:
                git_data = PRAgent(llm_override=self.llm).generate_diff(self.service, self.base)
                change_ctx = ChangeContext.from_git(git_data, self.jira_id, self.service)

            # LLM summarization — PR-aware prompt when PR data available
            from ..core.diff_summary_prompt import build_diff_summary_prompt_from_context

            from ..llm.phases import DIFF_SUMMARY
            from ..llm.router import get_provider_for_phase

            llm_provider = get_provider_for_phase(DIFF_SUMMARY, llm_override=self.llm)
            prompt = build_diff_summary_prompt_from_context(
                self.jira_id,
                change_ctx,
            )
            resp = llm_provider.complete(prompt)
            change_ctx.summary = resp.text
            diff_summary = change_ctx.summary

            # Write full diff to disk (5 MB cap)
            from ..core.config import get_platform_root as _get_platform_root
            _diff_dir = _get_platform_root() / "outputs" / "diffs"
            _diff_dir.mkdir(parents=True, exist_ok=True)
            _diff_file = _diff_dir / f"full_diff_{self.jira_id}_{self.run_id[:8]}.txt"
            _DIFF_MAX = 5 * 1024 * 1024
            full_diff_path = ""
            if change_ctx.full_diff:
                _encoded = change_ctx.full_diff.encode("utf-8")
                if len(_encoded) > _DIFF_MAX:
                    _encoded = _encoded[:_DIFF_MAX]
                _diff_file.write_bytes(_encoded)
                full_diff_path = str(_diff_file)

            from ..utils.metrics_writer import record_diff_decision
            record_diff_decision(
                run_id=self.run_id,
                jira_id=self.jira_id,
                service=self.service,
                source=change_ctx.source,
                confidence=change_ctx.confidence,
                changed_files_count=len(change_ctx.changed_files),
                pr_url=change_ctx.pr_url,
                fallback_reason=change_ctx.fallback_reason,
            )

            artifact = change_ctx.to_diff_payload()
            artifact["service"] = self.service
            artifact["full_diff_path"] = full_diff_path
            artifact["full_diff"] = change_ctx.full_diff[:8000]  # inline copy for backward compat
            save_artifact(self.run_id, "diff", artifact)
            self._emit("diff", "completed", {
                "changed_files_count": len(change_ctx.changed_files),
                "source": change_ctx.source,
                "confidence": change_ctx.confidence,
            })
        except Exception as e:
            self._emit("diff", "failed", error=str(e))
            # non-fatal — continue with empty diff summary

        # ── Stage 3: QA Plan ───────────────────────────────────────────────────
        self._emit("qa_plan", "started")
        try:
            if self.full:
                from pathlib import Path as _Path
                from ..agents.context_test_agent import ContextTestAgent, _post_test_cases_to_jira

                ctx_agent = ContextTestAgent(llm_override=self.llm)
                diff_art = load_artifact(self.run_id, "diff") or {}

                # Prefer the on-disk full diff (written above) to avoid 8000-char truncation.
                full_diff = ""
                _fdp = diff_art.get("full_diff_path", "")
                if _fdp:
                    p = _Path(_fdp)
                    if p.exists():
                        full_diff = p.read_text(encoding="utf-8", errors="ignore")
                if not full_diff:
                    full_diff = diff_art.get("full_diff", "")

                out_path, skill_meta = ctx_agent.analyze(
                    issue=issue,
                    service=self.service,
                    diff_stat=diff_art.get("stat", ""),
                    full_diff=full_diff,
                    changed_files=diff_art.get("changed_files", []),
                    commit_log=diff_art.get("commit_log", ""),
                    base_branch=diff_art.get("base_branch", "master"),
                )
                qa_artifact = {"type": "context_test", "output_path": str(out_path), **skill_meta}
                save_artifact(self.run_id, "qa_plan", qa_artifact)
                self._emit("qa_plan", "completed", qa_artifact)
                # Post test cases to Jira after artifact is durably saved (same as QAWorker._on_stage_done).
                try:
                    _post_test_cases_to_jira(self.jira_id, out_path)
                except Exception as _jira_err:
                    import logging as _log
                    _log.getLogger(__name__).warning(
                        "[%s] Jira comment failed (non-fatal): %s", self.run_id[:8], _jira_err
                    )
            else:
                qa_agent = QAAgent(llm_override=self.llm)
                out_path = qa_agent.plan(issue, diff_summary=diff_summary)
                qa_artifact = {"type": "qa_plan", "output_path": str(out_path)}
                save_artifact(self.run_id, "qa_plan", qa_artifact)
                self._emit("qa_plan", "completed", qa_artifact)
        except Exception as e:
            self._emit("qa_plan", "failed", error=str(e))
            return

        # ── Stage 4: Scaffold (when --full / context_test — same as ScaffoldWorker) ─
        if self.full:
            self._emit("scaffold", "started")
            from ..workers.base_worker import TransientError
            from ..workers.scaffold_helpers import run_scaffold_stage_from_qa_payload

            qa_art = load_artifact(self.run_id, "qa_plan") or {}
            try:
                sc_result = run_scaffold_stage_from_qa_payload(
                    jira_id=self.jira_id,
                    service=self.service or "",
                    qa_plan_artifact=qa_art,
                    llm_override=self.llm,
                    max_repair_attempts=self.max_repair_attempts,
                    compile_gate_enabled=self.compile_gate_enabled,
                    log_run_id=self.run_id[:8],
                    run_id=self.run_id,
                )
                save_artifact(self.run_id, "scaffold", sc_result)
                # Match BaseWorker: runs UI pr_url is automation PR only (not Jira issue.pr_url).
                if not sc_result.get("skipped"):
                    url = (sc_result.get("pr_url") or "").strip()
                    if url:
                        db.update_run(self.run_id, pr_url=url)
                    else:
                        db.update_run(self.run_id, pr_url=None)
                if isinstance(sc_result, dict) and sc_result.get("skipped"):
                    self._emit("scaffold", "skipped", sc_result)
                else:
                    self._emit("scaffold", "completed", sc_result)
                    if sc_result.get("pr_url"):
                        import logging as _log
                        _log.getLogger(__name__).warning(
                            "[%s] PR raised (%s) but Jenkins deployment is NOT triggered in "
                            "direct mode — trigger manually or switch to Kafka mode.",
                            self.run_id[:8], sc_result["pr_url"],
                        )
            except TransientError as e:
                self._emit("scaffold", "failed", error=str(e))
                return

        # ── Stage 5: Memory ────────────────────────────────────────────────────
        if not self.skip_memory:
            self._emit("memory", "started")
            try:
                mem_agent = MemoryAgent(llm_override=self.llm)
                mem_path = mem_agent.update(service=self.service, ticket_id=self.jira_id)
                artifact = {"service": self.service, "memory_path": str(mem_path)}
                save_artifact(self.run_id, "memory", artifact)
                self._emit("memory", "completed", artifact)
            except Exception as e:
                self._emit("memory", "failed", error=str(e))
                # non-fatal

        complete_run(self.run_id)
        db.update_run(self.run_id, status="completed", current_stage="done")

        try:
            from ..hooks.post_execution import run_post_execution_hooks

            run_post_execution_hooks(
                run_id=self.run_id,
                jira_id=self.jira_id,
                status="completed",
            )
        except Exception as _hook_err:
            import logging as _log

            _log.getLogger(__name__).warning(
                "[%s] post_execution hook failed (non-fatal): %s",
                self.run_id[:8],
                _hook_err,
            )

    def run_in_thread(self) -> threading.Thread:
        t = threading.Thread(target=self.run, daemon=True, name=f"runner-{self.run_id[:8]}")
        t.start()
        return t
