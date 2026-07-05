"""Shared scaffold stage — used by ScaffoldWorker, PipelineRunner, and CLI `run` direct path."""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Optional

from ..core.run_control import RunCancelled, assert_run_not_cancelled
from .base_worker import TransientError

logger = logging.getLogger(__name__)


def run_scaffold_stage_from_qa_payload(
    *,
    jira_id: str,
    service: str,
    qa_plan_artifact: dict[str, Any],
    llm_override: Optional[str],
    max_repair_attempts: int,
    compile_gate_enabled: bool,
    log_run_id: str = "",
    batch_id: Optional[str] = None,
    run_id: Optional[str] = None,
) -> dict[str, Any]:
    """
    Run pgp_automation git setup + ScaffoldAgent from qa_plan / context_test artifact.

    Returns the same shape as :meth:`ScaffoldWorker.process` (skipped dict or success dict).
    On unexpected errors from :meth:`ScaffoldAgent.run`, raises :class:`TransientError` for Kafka retry.
    """
    prefix = f"[{log_run_id}] " if log_run_id else ""
    effective_run_id = run_id or log_run_id or None
    assert_run_not_cancelled(effective_run_id)

    plan_type = qa_plan_artifact.get("type", "qa_plan")
    output_path = qa_plan_artifact.get("output_path", "")

    logger.info("%splan type: %s | source: %s", prefix, plan_type, output_path or "none")

    if plan_type != "context_test":
        logger.info(
            "%sskipping scaffold — needs --full (context_test) output, got %s",
            prefix,
            plan_type,
        )
        return {"skipped": True, "reason": "basic qa_plan — rerun with --full for scaffold"}

    if not output_path or not Path(output_path).exists():
        logger.warning("%scontext_test file not found at %r — skipping scaffold", prefix, output_path)
        return {"skipped": True, "reason": f"output file not found: {output_path}"}

    from ..core.config import should_skip_automation_scaffold
    from ..core.run_state import load_artifact as _load_jira_art

    jira_components: list[str] = []
    if effective_run_id:
        _jira = _load_jira_art(effective_run_id, "jira") or {}
        jira_components = list(_jira.get("components") or [])
    skip_scaffold, skip_reason = should_skip_automation_scaffold(jira_components)
    if skip_scaffold:
        logger.info("%s%s", prefix, skip_reason)
        return {
            "skipped": True,
            "reason": skip_reason,
            "skip_automation_scaffold": True,
        }

    from ..core.automation_context import bind_automation_service, unbind_automation_service
    from ..core.config import get_automation_base_branch, get_automation_java_version, get_automation_repo_key

    _svc_token = bind_automation_service(service)
    try:
        try:
            auto_root = get_automation_root(service)
            logger.info("%sautomation repo (%s): %s", prefix, service or "default", auto_root)
        except (FileNotFoundError, RuntimeError) as e:
            logger.warning("%sautomation repo not configured — skipping scaffold: %s", prefix, e)
            return {"skipped": True, "reason": str(e)}

        from ..core import pgp_git_client as pgp_git

        branch_name = pgp_git.branch_name_for(jira_id, batch_id=batch_id, service=service)
        logger.info("%ssetting up automation branch: %s", prefix, branch_name)

        max_rep = max(0, int(max_repair_attempts))
        compile_gate = bool(compile_gate_enabled)

        try:
            with pgp_git._repo_lock(service):
                try:
                    git_log = pgp_git._setup_branch_for_ticket_unlocked(
                        jira_id, batch_id=batch_id, service=service,
                    )
                    for step in git_log:
                        logger.info("%s  git: %s", prefix, step)
                except RuntimeError as e:
                    logger.warning("%sgit setup failed — skipping scaffold: %s", prefix, e)
                    return {"skipped": True, "reason": f"git setup failed: {e}"}

                logger.info(
                    "%sloading full context stack (PROJECT_CONTEXT, CLAUDE.md, .mdc, memory/*.md, docs/*.md)",
                    prefix,
                )
                assert_run_not_cancelled(effective_run_id)

                from ..core.demo_scaffold import is_demo_scaffold_enabled as _is_demo
                if service and not _is_demo():
                    try:
                        from ..agents.api_wrapper_agent import ApiWrapperAgent
                        from ..core.context_loader import load_diff_hints_for_ticket

                        _diff_text, _changed_files = load_diff_hints_for_ticket(
                            jira_id, run_id=run_id
                        )
                        if _changed_files:
                            _wrapper_agent = ApiWrapperAgent(llm_override=llm_override)
                            _wrapper_result = _wrapper_agent.detect_and_generate(
                                service=service,
                                changed_files=_changed_files,
                                diff_text=_diff_text,
                                run_id=run_id,
                            )
                            if _wrapper_result.generated_wrappers:
                                logger.info(
                                    "%sPhase-0 wrappers: %d new file(s) written, index_updated=%s",
                                    prefix,
                                    len(_wrapper_result.generated_wrappers),
                                    _wrapper_result.index_updated,
                                )
                                for _w in _wrapper_result.generated_wrappers:
                                    logger.info(
                                        "%s  → %s (from %s)",
                                        prefix, _w.relative_path, _w.source_service_file,
                                    )
                            elif _wrapper_result.skipped_reason:
                                logger.info(
                                    "%sPhase-0 wrappers skipped: %s",
                                    prefix, _wrapper_result.skipped_reason,
                                )
                    except Exception as _wrap_exc:
                        logger.warning(
                            "%sApiWrapperAgent (Phase 0) failed — non-critical, scaffold continues: %s",
                            prefix, _wrap_exc,
                        )

                try:
                    from ..agents.scaffold_agent import ScaffoldAgent

                    agent = ScaffoldAgent()
                    from ..core.demo_scaffold import is_demo_scaffold_enabled

                    if is_demo_scaffold_enabled():
                        logger.info(
                            "%sdemo scaffold for %s — copy skills demo Java, skip LLM | compile_gate=%s",
                            prefix,
                            jira_id,
                            compile_gate,
                        )
                    else:
                        logger.info(
                            "%sgenerating full Java for %s via %s | compile_gate=%s max_repair=%d",
                            prefix,
                            jira_id,
                            llm_override or "default",
                            compile_gate,
                            max_rep,
                        )
                    result = agent.run(
                        ticket_id=jira_id,
                        service=service or "",
                        source_file=Path(output_path),
                        write=True,
                        skip_git=True,
                        implement=not is_demo_scaffold_enabled(),
                        llm_override=llm_override,
                        compile_gate_enabled=compile_gate,
                        max_repair_attempts=max_rep,
                        batch_id=batch_id,
                        raise_pr=True,
                        run_id=run_id or log_run_id or None,
                    )
                except FileNotFoundError as e:
                    logger.warning("%sscaffold skipped — file not found: %s", prefix, e)
                    return {"skipped": True, "reason": str(e)}
                except ValueError as e:
                    logger.warning("%sscaffold skipped — no test cases parsed: %s", prefix, e)
                    return {"skipped": True, "reason": str(e)}
                except RuntimeError as e:
                    logger.warning("%sscaffold git error: %s", prefix, e)
                    return {"skipped": True, "reason": f"git error: {e}"}
                except RunCancelled:
                    raise
                except Exception as e:
                    raise TransientError(str(e)) from e
        except RuntimeError as lock_err:
            logger.warning("%srepo lock timeout — will retry: %s", prefix, lock_err)
            raise TransientError(str(lock_err)) from lock_err

        java_files = [str(gf.path) for gf in result.java_files]
        xml_path = str(result.xml_path)

        logger.info(
            "%sscaffold done — branch: %s | %d Java file(s) | XML: %s",
            prefix,
            branch_name,
            len(java_files),
            xml_path or "none",
        )
        for f in java_files:
            logger.info("%s  → %s", prefix, f)

        if result.pr_url:
            logger.info("%sPR raised → %s", prefix, result.pr_url)
        elif result.pr_error:
            logger.warning("%sPR skipped — %s", prefix, result.pr_error)
            _notify_pr_skipped(
                jira_id=jira_id,
                branch=branch_name,
                base_branch=get_automation_base_branch(service),
                pr_error=result.pr_error,
                compile_error_tail=result.compile_error_tail or "",
                prefix=prefix,
            )

        return {
            "skipped": False,
            "branch": branch_name,
            "java_files": java_files,
            "xml_path": xml_path,
            "automation_repo": get_automation_repo_key(service),
            "automation_java_version": get_automation_java_version(service),
            "source": output_path,
            "compile_ok": result.compile_ok,
            "compile_attempts": result.compile_attempts,
            "compile_error_tail": result.compile_error_tail,
            "repair_fallback": getattr(result, "repair_fallback", None),
            "pr_url": result.pr_url,
            "pr_error": result.pr_error,
        }
    finally:
        unbind_automation_service(_svc_token)


def _notify_pr_skipped(
    *,
    jira_id: str,
    branch: str,
    base_branch: str,
    pr_error: str,
    compile_error_tail: str,
    prefix: str,
) -> None:
    """Post a Jira comment explaining why the PR was not raised."""
    try:
        from ..core.jira_client import JiraClient

        client = JiraClient()

        error_section = ""
        if compile_error_tail:
            # Take last 20 lines of compile output to keep comment readable
            tail_lines = compile_error_tail.strip().splitlines()[-20:]
            error_section = "\n\nCompile errors (last 20 lines):\n" + "\n".join(tail_lines)

        body = (
            f"[QACopilot] PR was NOT raised for {jira_id}.\n\n"
            f"Reason: {pr_error}\n\n"
            f"Branch: {branch}\n"
            f"The branch has been pushed. Fix the compile errors below and either:\n"
            f"  1. Rerun: python main.py run {jira_id} --full\n"
            f"  2. Or fix manually and push the branch, then raise a PR against {base_branch}."
            f"{error_section}"
        )

        client.post_comment(jira_id, body)
        logger.info("%sJira comment posted on %s — PR skip notification", prefix, jira_id)
    except Exception as e:
        logger.warning("%sFailed to post Jira PR-skip notification: %s", prefix, e)
