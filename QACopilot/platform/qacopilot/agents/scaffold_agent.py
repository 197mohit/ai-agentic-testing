"""
Scaffold agent — orchestrates 6 steps:
  1. pgp_automation git: base_branch → pull → create/checkout <jira>_branch
  2. Parse context-test-agent markdown output
  3. Generate Java (full impl via LLM if implement=True, else stubs)
  4. Generate TestNG XML
  5. Write to disk (only when write=True)
  6. Commit + push + raise Bitbucket PR (only when write=True and credentials set)
"""
from __future__ import annotations

import hashlib
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional

from ..core import compile_gate
from ..core import metrics as metrics_log
from ..core import pgp_git_client as pgp_git
from ..core import testng_xml_generator as xml_gen
from ..core.java_generator import GeneratedFile, generate as generate_java, strip_methods_for_repair
from ..core.spec_validator import validate_spec
from ..core.test_parser import TestCase, find_latest_output, parse

import logging
logger = logging.getLogger(__name__)


@dataclass
class ScaffoldResult:
    ticket_id: str
    source_file: Path
    cases: List[TestCase]
    java_files: List[GeneratedFile]
    xml_path: Path
    xml_source: str
    xml_is_new: bool
    xml_methods_added: int
    git_log: List[str] = field(default_factory=list)
    skipped_git: bool = False
    implemented: bool = False
    pr_url: Optional[str] = None
    pr_error: Optional[str] = None
    compile_ok: Optional[bool] = None
    compile_attempts: int = 0
    compile_error_tail: Optional[str] = None
    compile_skipped_reason: Optional[str] = None
    dirty_main_java_warning: Optional[str] = None
    repair_fallback: Optional[str] = None
    repair_methods_regenerated: int = 0
    forbidden_hits: int = 0
    code_validation_failures: int = 0
    llm_failures: int = 0
    llm_calls: int = 0
    llm_input_tokens: int = 0
    llm_output_tokens: int = 0
    static_prefix_chars: int = 0
    duration_seconds: float = 0.0

    def summary(self) -> str:
        lines = []
        if self.git_log:
            lines.append("[1/6] pgp_automation git setup")
            for entry in self.git_log:
                lines.append(f"  → {entry}")

        lines.append(f"\n[2/6] Parsing context-test-agent output")
        lines.append(f"  → Source: {self.source_file}")
        lines.append(f"  → Found {len(self.cases)} test case(s) across {len(self.java_files)} class(es)")

        if self.implemented and not self.llm_calls:
            mode = "Java implementations (demo copy, no LLM)"
        elif self.implemented:
            mode = "Java implementations (LLM-generated)"
        else:
            mode = "Java stubs"
        lines.append(f"\n[3/6] {mode}")
        for gf in self.java_files:
            action = "CREATE" if gf.is_new else "APPEND"
            if gf.methods_added == 0:
                lines.append(f"  → SKIP   {gf.path.name} (all methods already exist)")
            else:
                lines.append(f"  → {action}  {gf.path}")
                lines.append(f"             {gf.methods_added} method(s)")

        lines.append(f"\n[4/6] TestNG XML")
        xml_action = "CREATE" if self.xml_is_new else "APPEND"
        lines.append(f"  → {xml_action}  {self.xml_path}")
        lines.append(f"             {self.xml_methods_added} method(s) included")

        if self.compile_ok is True:
            lines.append(f"\n[5b/6] Compile gate: PASS  (attempts: {self.compile_attempts})")
        elif self.compile_ok is False:
            lines.append(f"\n[5b/6] Compile gate: FAIL  (attempts: {self.compile_attempts})")
            if self.compile_error_tail:
                tail = "\n    ".join(self.compile_error_tail.splitlines()[-25:])
                lines.append(f"    {tail}")
        elif self.compile_skipped_reason:
            lines.append(f"\n[5b/6] Compile gate: SKIPPED — {self.compile_skipped_reason}")

        if self.pr_url:
            lines.append(f"\n[6/6] PR raised")
            lines.append(f"  → {self.pr_url}")
        elif self.pr_error:
            lines.append(f"\n[6/6] PR skipped — {self.pr_error}")

        if self.repair_fallback:
            lines.append(f"\nRepair note: {self.repair_fallback}")

        return "\n".join(lines)

    def next_steps(self, write_mode: bool) -> str:
        lines = ["\nNext steps:"]
        if not write_mode:
            lines.append("  (dry-run — nothing written yet)")
            lines.append(f"  Run with --write to create files on branch {pgp_git.branch_name_for(self.ticket_id)}")
            return "\n".join(lines)

        has_stubs = any(
            gf.methods_added > 0 and not self.implemented
            for gf in self.java_files
        )
        step = 1
        if has_stubs:
            lines.append(f"  {step}. Implement the TODO stubs in:")
            for gf in self.java_files:
                if gf.methods_added > 0:
                    lines.append(f"       {gf.path}")
            step += 1
        else:
            lines.append(f"  {step}. Review the generated implementations in:")
            for gf in self.java_files:
                if gf.methods_added > 0:
                    lines.append(f"       {gf.path}")
            step += 1

        lines.append(f"  {step}. Build check:\n       cd pgp_automation && mvn clean install -DskipTests -q")
        step += 1
        lines.append(f"  {step}. Run suite:\n       mvn clean test -DsuiteXmlFile=testsuite/temp/{self.ticket_id}.xml")
        step += 1

        if self.pr_url:
            lines.append(f"  {step}. Review + merge PR:\n       {self.pr_url}")
        else:
            lines.append(
                f"  {step}. Commit + push + raise PR:\n"
                f'       git add . && git commit -m "tests: {self.ticket_id} automation"\n'
                f"       git push origin {pgp_git.branch_name_for(self.ticket_id)}"
            )
        return "\n".join(lines)


class ScaffoldAgent:
    def run(
        self,
        ticket_id: str,
        service: str = "",
        source_file=None,
        write: bool = False,
        skip_git: bool = False,
        implement: bool = False,
        llm_override: Optional[str] = None,
        compile_gate_enabled: bool = True,
        max_repair_attempts: int = 1,
        record_metrics: bool = True,
        batch_id: Optional[str] = None,
        raise_pr: bool = True,
        run_id: Optional[str] = None,
    ) -> ScaffoldResult:

        started = time.time()

        from ..core.automation_context import bind_automation_service, unbind_automation_service
        _svc_token = bind_automation_service(service)

        try:
            return self._run_impl(
                ticket_id=ticket_id,
                service=service,
                source_file=source_file,
                write=write,
                skip_git=skip_git,
                implement=implement,
                llm_override=llm_override,
                compile_gate_enabled=compile_gate_enabled,
                max_repair_attempts=max_repair_attempts,
                record_metrics=record_metrics,
                batch_id=batch_id,
                raise_pr=raise_pr,
                run_id=run_id,
                started=started,
            )
        finally:
            unbind_automation_service(_svc_token)

    def _run_impl(
        self,
        *,
        ticket_id: str,
        service: str,
        source_file,
        write: bool,
        skip_git: bool,
        implement: bool,
        llm_override: Optional[str],
        compile_gate_enabled: bool,
        max_repair_attempts: int,
        record_metrics: bool,
        batch_id: Optional[str],
        raise_pr: bool,
        run_id: Optional[str],
        started: float,
    ) -> ScaffoldResult:

        # Step 1: Git setup in automation repo
        git_log: List[str] = []
        if not skip_git:
            git_log = pgp_git.setup_branch_for_ticket(ticket_id, batch_id=batch_id)

        # Step 2: Locate context-test markdown (parse only when not in demo scaffold mode)
        import logging as _logging

        _slog = _logging.getLogger(__name__)

        if source_file is None:
            source_file = find_latest_output(ticket_id)
        if source_file is None or not Path(source_file).exists():
            raise FileNotFoundError(
                f"No context-test output found for {ticket_id}.\n"
                f"Run first: python main.py qa plan {ticket_id} --full"
            )

        from ..core.config import get_automation_root, get_automation_suite_temp_dir
        from ..core.demo_scaffold import (
            copy_demo_java_files,
            demo_scaffold_artifact_paths,
            is_demo_scaffold_enabled,
            resolve_demo_service,
        )

        demo_mode = is_demo_scaffold_enabled()

        if demo_mode:
            cases: List[TestCase] = []
            _slog.info(
                "Demo scaffold enabled — skipping QA plan parse; "
                "copying hardcoded Java/XML from skills/services/*/demo"
            )
        else:
            cases = parse(source_file)
            if not cases:
                raise ValueError(
                    f"No test cases parsed from {source_file}.\n"
                    "Check the markdown — expected **Class:** / **Method:** fields."
                )
            for tc in cases:
                if not tc.ticket_id:
                    tc.ticket_id = ticket_id

            # Step 2b: Validate specs — skip hard-error cases, warn on soft issues
            _spec_svc = service or _infer_service(ticket_id)
            cases, spec_result = validate_spec(cases, service=_spec_svc)
            for err in spec_result.errors:
                _slog.warning("spec: %s", err)
            if not spec_result.ok:
                _slog.warning(
                    "%d case(s) skipped due to hard spec errors.",
                    len(spec_result.hard_errors),
                )
            if not cases:
                raise ValueError(
                    f"All {len(spec_result.hard_errors)} parsed test cases have hard spec errors — nothing to generate.\n"
                    "Fix the QA plan markdown and re-run."
                )

        # Step 2c / 3: Demo copy vs LLM — decide before cleanup so QA-plan paths are not touched.
        impl_map: Optional[Dict[str, str]] = None
        implemented = False
        impl_stats: Dict[str, int] = {}
        diff_text = ""
        changed_files: List[str] = []
        svc = service or _infer_service(ticket_id)
        pgp_root = get_automation_root(service)
        compile_cases = cases
        compile_implement = implement

        if demo_mode:
            demo_svc = resolve_demo_service(service, ticket_id)
            svc = demo_svc
            demo_java_paths, xml_candidate = demo_scaffold_artifact_paths(
                demo_svc, ticket_id, pgp_root=pgp_root
            )
            java_candidates = set(demo_java_paths)
            compile_cases = []
            compile_implement = False
        else:
            xml_candidate = get_automation_suite_temp_dir(service) / f"{ticket_id}.xml"
            java_candidates = {tc.java_file_path for tc in cases}

        for line in pgp_git.clean_untracked_scaffold_artifacts(java_candidates, xml_candidate):
            _slog.info("[2c] %s", line)

        if demo_mode:
            _slog.info(
                "[3/6] Demo scaffold — copying Java from skills/services/%s/demo (LLM skipped); "
                "suite XML from demo suite template → testsuite/temp/%s.xml; "
                "QA-plan Java ignored for compile/repair",
                demo_svc,
                ticket_id,
            )
            java_files = copy_demo_java_files(demo_svc, pgp_root=pgp_root)
            implemented = True
        elif implement:
            from ..core.run_control import assert_run_not_cancelled

            assert_run_not_cancelled(run_id)
            _slog.info("[3/6] Calling LLM to generate full test implementations...")
            from .test_impl_agent import TestImplAgent
            from ..core.context_loader import load_diff_hints_for_ticket

            agent = TestImplAgent(llm_override=llm_override)
            svc = service or _infer_service(ticket_id)
            diff_text, changed_files = load_diff_hints_for_ticket(ticket_id, run_id=run_id)
            impl_map = agent.generate_implementations(
                cases,
                ticket_id,
                svc,
                diff_text=diff_text,
                changed_files=changed_files or None,
                run_id=run_id,
            )
            implemented = any(v is not None for v in impl_map.values())
            impl_stats = dict(agent.last_stats)
            java_files = generate_java(cases, ticket_id, impl_map=impl_map)
        else:
            java_files = generate_java(cases, ticket_id, impl_map=impl_map)

        # Step 4: Generate XML
        xml_path, xml_source, xml_is_new, xml_methods_added = xml_gen.generate(
            ticket_id, cases, service=svc
        )

        result = ScaffoldResult(
            ticket_id=ticket_id,
            source_file=Path(source_file),
            cases=cases,
            java_files=java_files,
            xml_path=xml_path,
            xml_source=xml_source,
            xml_is_new=xml_is_new,
            xml_methods_added=xml_methods_added,
            git_log=git_log,
            skipped_git=skip_git,
            implemented=implemented,
            forbidden_hits=int(impl_stats.get("forbidden_hits", 0)),
            code_validation_failures=int(impl_stats.get("code_validation_failures", 0)),
            llm_failures=int(impl_stats.get("llm_failures", 0)),
            llm_calls=int(impl_stats.get("llm_calls", 0)),
            llm_input_tokens=int(impl_stats.get("llm_input_tokens", 0)),
            llm_output_tokens=int(impl_stats.get("llm_output_tokens", 0)),
            static_prefix_chars=int(impl_stats.get("static_prefix_chars", 0)),
        )

        # Step 5: Write only if requested
        if write:
            for gf in java_files:
                if gf.methods_added > 0:
                    gf.write()
            xml_gen.write(xml_path, xml_source)

            # Step 5b: Compile gate (block PR/push on failure)
            if compile_gate_enabled:
                self._run_compile_gate(
                    result=result,
                    cases=compile_cases,
                    ticket_id=ticket_id,
                    service=svc if demo_mode else service,
                    implement=compile_implement,
                    llm_override=llm_override,
                    max_repair_attempts=max(0, int(max_repair_attempts)),
                    run_id=run_id,
                )
            else:
                result.compile_skipped_reason = "compile gate disabled (--no-compile-gate)"

            # Step 6: Commit + push + raise PR.
            # raise_pr=True (default) means: always commit/push/PR when write=True.
            # Callers that manage git externally (scaffold_helpers) pass skip_git=True
            # but must still raise a PR — raise_pr covers that case explicitly.
            if raise_pr:
                if compile_gate_enabled and result.compile_ok is False:
                    result.pr_error = (
                        f"compile gate failed after {result.compile_attempts} attempt(s) — "
                        "PR skipped. Fix the compile errors, then rerun scaffold or push manually."
                    )
                elif compile_gate_enabled and result.compile_ok is None:
                    # Gate was enabled but mvn could not be executed (binary not found,
                    # skipped_reason set). Never raise a PR without compile verification.
                    reason = getattr(result, "compile_skipped_reason", "mvn not found")
                    result.pr_error = (
                        f"compile gate could not run ({reason}) — PR skipped to prevent pushing unverified Java."
                    )
                elif compile_gate_enabled:
                    # A4: block PR if any UnsupportedOperationException stubs survived compile.
                    stub_count = _count_uoe_stubs(result.java_files)
                    if stub_count > 0:
                        result.pr_error = (
                            f"{stub_count} method(s) still contain UnsupportedOperationException stub(s) — "
                            "PR skipped. Rerun scaffold to regenerate or implement manually."
                        )
                    else:
                        result.pr_url, result.pr_error = _commit_push_pr(
                            ticket_id=ticket_id,
                            java_files=result.java_files,
                            xml_path=xml_path,
                            cases=result.cases,
                            batch_id=batch_id,
                        )
                else:
                    # compile_gate disabled — skip stub scan, raise PR directly.
                    result.pr_url, result.pr_error = _commit_push_pr(
                        ticket_id=ticket_id,
                        java_files=result.java_files,
                        xml_path=xml_path,
                        cases=result.cases,
                        batch_id=batch_id,
                    )

        result.duration_seconds = round(time.time() - started, 2)

        # Phase 3: async-mark test methods as covering their nearest scenario node
        if write and result.compile_ok is True and result.cases:
            try:
                from ..retrieval.config import RetrievalConfig as _RC_cov
                from ..retrieval.coverage_graph import get_manager as _get_cov
                if _RC_cov.is_enabled_for("coverage"):
                    _cov_mgr = _get_cov()
                    _svc_cov = service or _infer_service(ticket_id)
                    for _tc in result.cases:
                        _query = " ".join(filter(None, [
                            _tc.precondition, _tc.assertion,
                            " ".join(_tc.steps or []),
                        ]))[:200] or _tc.method_name
                        _cov_mgr.mark_scenario_covered_async(
                            service=_svc_cov,
                            scenario_query=_query,
                            test_method=_tc.method_name,
                            test_class=_tc.class_name,
                            run_id=run_id or "",
                            compile_success=True,
                        )
            except Exception:
                pass  # never interrupt the scaffold flow

        # Phase 1: async-index generated examples when compile succeeded
        if write and result.compile_ok is True:
            try:
                from .retrieval.config import RetrievalConfig as _RC3
            except ImportError:
                try:
                    from ..retrieval.config import RetrievalConfig as _RC3
                except ImportError:
                    _RC3 = None
            if _RC3 and _RC3.is_enabled_for("examples"):
                try:
                    from ..retrieval.indexer import index_generated_examples_async
                    written_paths = [str(gf.path) for gf in result.java_files if gf.methods_added > 0]
                    svc_name = service or _infer_service(ticket_id)
                    index_generated_examples_async(
                        java_file_paths=written_paths,
                        service=svc_name,
                        run_id=run_id or "",
                        jira_id=ticket_id,
                        compiled_successfully=True,
                    )
                except Exception:
                    pass

        if record_metrics and write:
            self._record_metrics(
                result=result,
                service=service,
                implement=implement,
                llm_override=llm_override,
            )

        if run_id and write and implement and impl_map is not None and not demo_mode:
            try:
                from ..skill_learning.skill_feedback_collector import collect_and_save as _fb_save
                feedback_path = _fb_save(
                    result=result,
                    impl_map=impl_map,
                    cases=cases,
                    service=svc,
                    run_id=run_id,
                    ticket_id=ticket_id,
                    diff_text=diff_text,
                    changed_files=list(changed_files or []),
                    java_api_file_count=impl_stats.get("java_api_file_count", 0),
                    repair_mode=bool(impl_stats.get("repair_mode", 0)),
                )
            except Exception as _fb_exc:
                _slog.warning("skill_feedback collection failed (non-fatal): %s", _fb_exc)
                feedback_path = None

            # P3 — overlay confidence updater BEFORE P1 so occurrence_count seen by P3
            # reflects the pre-P1 state. P1 increments occ; if P3 ran after, occ>1 would
            # trigger the recurrence bonus instead of the first-run decay on a wrong entry.
            # active_overlay_paths scopes credit to entries actually loaded this run.
            try:
                from ..skill_learning.skill_overlay_updater import update_overlay_after_run as _overlay_update
                from ..skill_learning.skill_overlay_loader import get_active_overlay_paths as _active_paths
                from ..skill_learning.skill_feedback_collector import _extract_missing_symbols
                _overlay_update(
                    service=svc,
                    run_id=run_id,
                    compile_ok=bool(result.compile_ok),
                    missing_symbols=_extract_missing_symbols(result.compile_error_tail or ""),
                    active_overlay_paths=_active_paths(svc, tier=impl_stats.get("java_api_tier", "minimal")),
                )
            except Exception as _upd_exc:
                _slog.warning("overlay confidence update failed (non-fatal): %s", _upd_exc)

            # P1 — propose learned API overlay from failure signals (runs after P3)
            added: List[str] = []
            if feedback_path is not None:
                try:
                    from ..skill_learning.skill_patch_proposer import propose_and_save as _patch_save
                    added = _patch_save(feedback_path, service=svc)
                    if added:
                        _slog.info("[scaffold] learned overlay updated for %s: %s", svc, added)
                except Exception as _patch_exc:
                    _slog.warning("skill_patch proposal failed (non-fatal): %s", _patch_exc)

            # P2 — review queue for signals requiring human action
            if feedback_path is not None:
                try:
                    from ..skill_learning.review_queue_manager import generate_review_suggestions as _review_gen
                    review_files = _review_gen(feedback_path, service=svc, already_learned_paths=added)
                    if review_files:
                        _slog.info(
                            "[scaffold] %d review suggestion(s) written for %s: %s",
                            len(review_files), svc, [f.name for f in review_files],
                        )
                except Exception as _rev_exc:
                    _slog.warning("review queue generation failed (non-fatal): %s", _rev_exc)

            # P6 — stale overlay pruner (silently removes definitively failed entries)
            try:
                from ..skill_learning.skill_overlay_pruner import prune_stale_entries as _prune
                n_pruned, pruned_paths = _prune(svc)
                if n_pruned:
                    _slog.info(
                        "[scaffold] pruned %d stale overlay entries for %s: %s",
                        n_pruned, svc, pruned_paths,
                    )
            except Exception as _prune_exc:
                _slog.warning("overlay pruning failed (non-fatal): %s", _prune_exc)

            # P7 — auto-promote high-confidence overlay entries to canonical (opt-in)
            try:
                from ..skill_learning.skill_auto_promoter import auto_promote_if_configured as _auto_promote
                promoted = _auto_promote(service=svc, run_id=run_id)
                if promoted:
                    _slog.info(
                        "[scaffold] auto-promoted %d entry/entries to canonical for %s: %s",
                        len(promoted), svc, promoted,
                    )
            except Exception as _promo_exc:
                _slog.warning("auto-promotion failed (non-fatal): %s", _promo_exc)

            # P8 — forbidden token candidate tracker (aggregates across run history)
            try:
                from ..skill_learning.skill_forbidden_learner import update_forbidden_candidates as _forbidden_update
                _forbidden_update(svc)
            except Exception as _forb_exc:
                _slog.warning("forbidden candidate update failed (non-fatal): %s", _forb_exc)

        return result

    @staticmethod
    def _record_metrics(
        result: ScaffoldResult,
        service: str,
        implement: bool,
        llm_override: Optional[str],
    ) -> None:
        files_new = sum(1 for gf in result.java_files if gf.is_new and gf.methods_added > 0)
        files_appended = sum(
            1 for gf in result.java_files if not gf.is_new and gf.methods_added > 0
        )
        methods_added = sum(gf.methods_added for gf in result.java_files)

        if result.compile_ok is True:
            compile_ok_str = "true"
        elif result.compile_ok is False:
            compile_ok_str = "false"
        else:
            compile_ok_str = "skipped"

        repair_used = max(0, result.compile_attempts - 1) if result.compile_attempts else 0

        metrics_log.record_run(
            {
                "ticket_id": result.ticket_id,
                "service": service or "",
                "mode": "implement" if implement else "stubs",
                "llm_provider": llm_override or "",
                "cases_total": len(result.cases),
                "files_new": files_new,
                "files_appended": files_appended,
                "methods_added": methods_added,
                "compile_ok": compile_ok_str,
                "compile_attempts": result.compile_attempts,
                "repair_attempts_used": repair_used,
                "forbidden_hits": result.forbidden_hits,
                "code_validation_failures": result.code_validation_failures,
                "llm_failures": result.llm_failures,
                "duration_seconds": result.duration_seconds,
                "pr_url": result.pr_url or "",
                "pr_error": result.pr_error or "",
                "compile_skipped_reason": result.compile_skipped_reason or "",
                "repair_fallback": result.repair_fallback or "",
                "repair_methods_regenerated": result.repair_methods_regenerated,
                "llm_calls": result.llm_calls,
                "llm_input_tokens": result.llm_input_tokens,
                "llm_output_tokens": result.llm_output_tokens,
                "static_prefix_chars": result.static_prefix_chars,
            }
        )

    def _run_compile_gate(
        self,
        result: ScaffoldResult,
        cases: List[TestCase],
        ticket_id: str,
        service: str,
        implement: bool,
        llm_override: Optional[str],
        max_repair_attempts: int,
        run_id: Optional[str] = None,
    ) -> None:
        """4-level escalating compile repair (Phase 5).

        Level 1-2: LLM targeted-method repair (existing strategy).
        Level 3:   Import injection — deterministic, no LLM; resolves missing-import
                   errors by injecting fully-qualified imports from ES java_api_chunks.
        Level 4:   Stub fallback — deterministic; replaces failing method bodies with
                   UnsupportedOperationException stubs so the class always compiles.

        LLM cycling (same fingerprint repeated) skips directly to Level 3 rather than
        halting — giving deterministic strategies a chance to recover.

        Hard cap is 4 regardless of max_repair_attempts.  Pipeline halts with
        compile_ok=False only when all 4 levels are exhausted.
        """
        _LLM_REPAIR_CAP = 2   # LLM passes before escalating to deterministic strategies
        cap = min(max(0, max_repair_attempts), 4)

        exclude = [gf.path for gf in result.java_files if getattr(gf, "path", None)]
        dirty_msg = compile_gate.check_dirty_main_before_compile(exclude_paths=exclude)
        if dirty_msg:
            result.dirty_main_java_warning = dirty_msg
            if compile_gate.should_block_dirty_main():
                result.compile_skipped_reason = dirty_msg
                result.compile_ok = False
                return

        try:
            initial = compile_gate.run_compile()
        except FileNotFoundError as e:
            result.compile_skipped_reason = str(e)
            return

        result.compile_attempts = 1
        if initial.ok:
            result.compile_ok = True
            return
        if initial.error:
            result.compile_skipped_reason = initial.error
            return

        result.compile_ok = False
        result.compile_error_tail = initial.tail()

        # Only repair symbol-resolution errors — type/syntax errors rarely improve with LLM retry.
        if not _repair_eligible(result.compile_error_tail):
            return

        repairable = implement and cap > 0 and any(gf.methods_added > 0 for gf in result.java_files)
        if not repairable:
            return

        # Phase 0: record initial compile failures for baseline KPI
        from ..core.compile_repair import record_compile_failures_to_db as _record_failures
        _record_failures(
            run_id=getattr(result, "_run_id", "") or "",
            service=service,
            compile_log=result.compile_error_tail or "",
            repair_attempt=0,
            resolved=False,
        )

        from .test_impl_agent import TestImplAgent
        from ..core.compile_repair import filter_cases_for_repair
        from ..core.context_loader import load_diff_hints_for_ticket
        from ..core.impl_prompt_prefix import build_impl_prompt_prefix

        agent = TestImplAgent(llm_override=llm_override)
        svc = service or _infer_service(ticket_id)
        diff_text, changed_files = load_diff_hints_for_ticket(ticket_id)

        # P-OPT-2: build the repair-tier prefix ONCE before the repair loop so all
        # repair iterations share the same static context instead of rebuilding it.
        repair_prefix = build_impl_prompt_prefix(
            svc,
            diff_text=diff_text,
            changed_files=changed_files or None,
            api_tier="repair",
            compile_error=result.compile_error_tail or "",
        )

        # Phase 1: retrieve known repair patterns to enrich repair prompts
        _repair_patches: list = []
        try:
            from ..retrieval.config import RetrievalConfig as _RC
            from ..retrieval import retriever as _retriever
            if _RC.is_enabled_for("compile_repair"):
                from ..core.compile_repair import classify_compile_errors as _classify
                errors = _classify(result.compile_error_tail or "")
                for err in errors[:3]:
                    patches = _retriever.get_repair_patterns(
                        error_type=err["error_type"],
                        error_message=err["error_message"],
                        service=service,
                        limit=2,
                        timeout_ms=400,
                    )
                    _repair_patches.extend(patches)
        except Exception:
            pass  # retrieval failure never blocks repair

        repair_iter = 0
        seen_fingerprints: set = {_error_fingerprint(result.compile_error_tail)}

        from ..core.run_control import assert_run_not_cancelled

        while not result.compile_ok and repair_iter < cap:
            assert_run_not_cancelled(run_id)
            repair_iter += 1

            if repair_iter <= _LLM_REPAIR_CAP:
                # ── Level 1-2: LLM targeted-method repair ─────────────────────
                repair_cases = filter_cases_for_repair(cases, result.compile_error_tail or "")
                result.repair_methods_regenerated = len(repair_cases)

                effective_prefix = repair_prefix
                if _repair_patches:
                    try:
                        patch_lines = ["\n## RETRIEVED REPAIR PATTERNS (previously resolved fixes)\n"]
                        for p in _repair_patches[:2]:
                            patch_lines.append(
                                f"Error: {p.get('error_type','?')}\n"
                                f"Was: {p.get('broken_code_snippet','')[:200]}\n"
                                f"Fix: {p.get('fixed_code_snippet','')[:200]}\n"
                            )
                        effective_prefix = repair_prefix + "\n".join(patch_lines)
                    except Exception:
                        effective_prefix = repair_prefix

                try:
                    impl_map = agent.generate_implementations(
                        repair_cases,
                        ticket_id,
                        svc,
                        compile_error=result.compile_error_tail,
                        include_file_excerpt=True,
                        diff_text=diff_text,
                        changed_files=changed_files or None,
                        prefix=effective_prefix,
                        run_id=run_id,
                    )
                except Exception as e:
                    result.compile_error_tail = (result.compile_error_tail or "") + (
                        f"\n[repair L{repair_iter} aborted: {e}]"
                    )
                    continue

                if not any(v for v in impl_map.values() if v):
                    result.compile_error_tail = (result.compile_error_tail or "") + (
                        f"\n[repair L{repair_iter}: LLM returned empty impl_map]"
                    )
                    continue

                # P-OPT-3: strip only FAILING methods so passing methods are kept.
                failing_names_llm = {tc.method_name for tc in repair_cases}
                for gf in result.java_files:
                    if gf.methods_added > 0 and gf.path.exists():
                        strip_methods_for_repair(gf.path, failing_names_llm)

                new_java = generate_java(repair_cases, ticket_id, impl_map=impl_map)
                files_with_methods = [gf for gf in new_java if gf.methods_added > 0]
                if not files_with_methods:
                    continue
                for gf in files_with_methods:
                    gf.write()
                result.java_files = new_java
                result.compile_attempts += 1
                result.llm_calls += int(agent.last_stats.get("llm_calls", 0))
                result.llm_input_tokens += int(agent.last_stats.get("llm_input_tokens", 0))
                result.llm_output_tokens += int(agent.last_stats.get("llm_output_tokens", 0))

            elif repair_iter == 3:
                # ── Level 3: Import injection (deterministic, no LLM) ──────────
                logger.info(
                    "[compile_gate] L3 import injection: service=%s errors=%s",
                    svc, (result.compile_error_tail or "")[:120],
                )
                _attempt_import_injection(result, svc)
                result.compile_attempts += 1

            else:
                # ── Level 4: Stub fallback (always compiles) ───────────────────
                repair_cases_l4 = filter_cases_for_repair(cases, result.compile_error_tail or "")
                logger.info(
                    "[compile_gate] L4 stub fallback: %d methods → stubs", len(repair_cases_l4),
                )
                _attempt_stub_fallback(result, repair_cases_l4, ticket_id)
                result.compile_attempts += 1

            retry = compile_gate.run_compile()
            if retry.ok:
                result.compile_ok = True
                result.compile_error_tail = None
                # Phase 0: record resolved failures
                try:
                    from ..core.compile_repair import record_compile_failures_to_db as _record_fixed
                    _record_fixed(
                        run_id=getattr(result, "_run_id", "") or "",
                        service=service,
                        compile_log="",
                        repair_attempt=repair_iter,
                        resolved=True,
                    )
                except Exception:
                    pass

                # Phase 1: async-index successful repair patterns
                try:
                    from ..retrieval.config import RetrievalConfig as _RC2
                    if _RC2.is_enabled_for("compile_repair"):
                        from ..retrieval.indexer import index_repair_pattern_async
                        from ..core.compile_repair import classify_compile_errors as _ce
                        prior_errors = _ce(seen_fingerprints and list(seen_fingerprints)[0] or "")
                        for err in prior_errors[:2]:
                            index_repair_pattern_async(
                                service=service,
                                error_type=err["error_type"],
                                error_fingerprint=err["fingerprint"],
                                broken_code=err["error_message"][:300],
                                fixed_code=f"Repair L{repair_iter} succeeded",
                                repair_attempt=repair_iter,
                            )
                except Exception:
                    pass
                return
            result.compile_error_tail = retry.tail()

            # Loop detection — LLM passes only.
            # On cycling, escalate to L3 rather than halting entirely.
            if repair_iter <= _LLM_REPAIR_CAP:
                fp = _error_fingerprint(result.compile_error_tail)
                if fp in seen_fingerprints:
                    result.compile_error_tail += (
                        "\n[LLM repair not converging — escalating to import injection (L3)]"
                    )
                    # Advance repair_iter to _LLM_REPAIR_CAP so next loop body enters L3.
                    repair_iter = _LLM_REPAIR_CAP
                    continue
                seen_fingerprints.add(fp)

        # All levels exhausted — pipeline halts with compile_ok=False.
        # Caller blocks PR/commit. No SkipException fallback.


_REPAIR_ELIGIBLE_PATTERNS = [
    "cannot find symbol",
    "package does not exist",
    "cannot access",
]

_FINGERPRINT_PATTERNS = [
    re.compile(r"error:\s+.+"),
    re.compile(r"symbol:\s+.+"),
    re.compile(r"required:\s+.+"),
    re.compile(r"found:\s+.+"),
]


def _repair_eligible(error_text: str) -> bool:
    """Return True only for symbol-resolution errors that LLM repair can plausibly fix."""
    if not error_text:
        return False
    return any(p in error_text for p in _REPAIR_ELIGIBLE_PATTERNS)


def _error_fingerprint(error_text: str) -> str:
    """
    Stable hash of the unique error messages in a compile output (stripped of file paths
    and line numbers). Identical fingerprint across two repair attempts means the LLM
    is not converging — break the loop.
    """
    if not error_text:
        return ""
    extracted = []
    for line in error_text.splitlines():
        for p in _FINGERPRINT_PATTERNS:
            m = p.search(line)
            if m:
                extracted.append(m.group(0).strip())
                break
    normalized = "\n".join(sorted(set(extracted)))
    return hashlib.md5(normalized.encode()).hexdigest()[:12]


def _infer_service(ticket_id: str) -> str:
    """Best-effort service name from ticket — caller can override with --service."""
    return ticket_id.lower().replace("-", "_")


# ── Phase 5: deterministic repair helpers (Levels 3 & 4) ──────────────────────

def _attempt_import_injection(result: "ScaffoldResult", service: str) -> None:
    """Level 3 repair: resolve unknown class symbols → inject missing Java imports.

    Extracts PascalCase class names from compile errors, looks up their
    fully-qualified names via ES java_api_chunks, and prepends the missing
    import statements to each affected Java file.  No LLM call required.
    """
    import re as _re

    error_text = result.compile_error_tail or ""
    # Collect candidate short class names from the error output.
    missing: set = set()
    for line in error_text.splitlines():
        m = _re.search(r"symbol\s*:\s*(?:class|variable|method)\s+(\w+)", line)
        if m:
            missing.add(m.group(1))
        for word in _re.findall(r"\b[A-Z][A-Za-z0-9_]{2,}\b", line):
            missing.add(word)

    if not missing:
        return

    new_imports: list = []
    try:
        from ..retrieval.config import RetrievalConfig as _RC
        from ..retrieval import retriever as _ret
        if not _RC.is_enabled():
            return
        chunks = _ret.get_java_api_chunks(
            symbols=list(missing)[:15],
            service=service,
            limit=30,
            timeout_ms=600,
        )
        seen_imports: set = set()
        for chunk in chunks:
            for fq_import in (chunk.get("imports_required") or []):
                if not fq_import or fq_import in seen_imports:
                    continue
                short = fq_import.rsplit(".", 1)[-1] if "." in fq_import else ""
                if short in missing:
                    new_imports.append(fq_import)
                    seen_imports.add(fq_import)
    except Exception:
        return

    if not new_imports:
        return

    for gf in result.java_files:
        if gf.methods_added > 0 and gf.path.exists():
            _inject_java_imports(gf.path, new_imports)

    logger.info("[repair L3] injected %d import(s): %s", len(new_imports), new_imports[:4])


def _inject_java_imports(path: "Path", fq_imports: list) -> None:
    """Insert import statements into a Java file after the last existing import/package line."""
    import re as _re
    try:
        src = path.read_text(encoding="utf-8", errors="ignore")
        lines = src.splitlines(keepends=True)

        # Find the insertion point: line after the last import or package statement.
        insert_pos = 0
        for i, line in enumerate(lines):
            stripped = line.strip()
            if stripped.startswith("import ") or stripped.startswith("package "):
                insert_pos = i + 1

        existing_raw = {l.strip() for l in lines}
        new_lines = [
            f"import {fq};\n" for fq in fq_imports
            if f"import {fq};" not in existing_raw
        ]
        if not new_lines:
            return

        lines[insert_pos:insert_pos] = new_lines
        path.write_text("".join(lines), encoding="utf-8")
    except Exception:
        pass


def _attempt_stub_fallback(
    result: "ScaffoldResult",
    repair_cases: list,
    ticket_id: str,
) -> None:
    """Level 4 repair: replace failing method bodies with compile-safe stubs.

    Strips failing method implementations (using the existing targeted-strip
    logic) and regenerates them as TODO stubs (generate_java without impl_map).
    Stubs always compile because they contain only a valid throw statement.
    This is the last-resort level — the test won't run, but CI won't red-bar.
    """
    if not repair_cases:
        return

    failing_names = {tc.method_name for tc in repair_cases}
    for gf in result.java_files:
        if gf.methods_added > 0 and gf.path.exists():
            strip_methods_for_repair(gf.path, failing_names)

    # generate_java without impl_map writes TODO stubs (UnsupportedOperationException).
    stub_files = generate_java(repair_cases, ticket_id, impl_map=None)
    for gf in stub_files:
        if gf.methods_added > 0:
            gf.write()
    result.java_files = stub_files
    result.repair_fallback = "stub_fallback_L4"


_UOE_RE = re.compile(r"\bthrow\s+new\s+UnsupportedOperationException\b")


def _count_uoe_stubs(java_files: List[GeneratedFile]) -> int:
    """A4: Count UnsupportedOperationException stubs in files that had methods written."""
    count = 0
    for gf in java_files:
        if gf.methods_added > 0:
            try:
                src = gf.path.read_text(encoding="utf-8", errors="ignore")
                count += len(_UOE_RE.findall(src))
            except Exception:
                pass
    return count


def _commit_push_pr(
    ticket_id: str,
    java_files: List[GeneratedFile],
    xml_path: Path,
    cases: Optional[List[TestCase]] = None,
    batch_id: Optional[str] = None,
) -> tuple[Optional[str], Optional[str]]:
    """
    Commit generated files, push branch, and raise a Bitbucket PR.
    Returns (pr_url, None) on success or (None, error_message) on any failure.
    """
    import logging
    from ..core import bitbucket_client as bb

    log = logging.getLogger(__name__)
    branch = pgp_git.branch_name_for(ticket_id, batch_id=batch_id)

    commit_paths = pgp_git.collect_scaffold_commit_paths(java_files, xml_path)
    written_java = [p for p in commit_paths if p.suffix == ".java"]

    # Paths the dirty-sweep added that were NOT in the original java_files list.
    # These are typically src/main/java/ stubs written during compile repair.
    _known_resolved = {gf.path.resolve() for gf in (java_files or [])}
    extra_main_java = [
        p for p in written_java
        if p.resolve() not in _known_resolved
    ]
    if extra_main_java:
        log.info(
            "[%s] Dirty-sweep found %d extra file(s) outside java_files — will include in commit: %s",
            ticket_id,
            len(extra_main_java),
            [p.name for p in extra_main_java],
        )

    existing_pr: Optional[str] = None
    try:
        remote_url_early = pgp_git.get_remote_url()
        existing_pr = bb.find_open_pr_for_branch(remote_url_early, branch)
    except Exception as _pre_check_err:
        log.debug("[%s] pre-PR-check failed (non-fatal): %s", ticket_id, _pre_check_err)

    if not commit_paths:
        if existing_pr:
            log.info(
                "[%s] No uncommitted scaffold files — branch matches existing PR: %s",
                ticket_id,
                existing_pr,
            )
            return existing_pr, None
        return None, "no new methods written — nothing to commit"
    if not written_java:
        return None, "no Java scaffold files to commit"

    if existing_pr:
        log.info(
            "[%s] Open PR exists for %s — will commit/push any pending scaffold files: %s",
            ticket_id,
            branch,
            existing_pr,
        )

    # Commit all uncommitted scaffold outputs (even when reusing an existing PR).
    try:
        commit_hash = pgp_git.commit_scaffold_files(
            ticket_id=ticket_id,
            paths=commit_paths,
        )
        log.info("[%s] committed scaffold files — %s", ticket_id, commit_hash)
    except Exception as e:
        return None, f"git commit failed: {e}"

    try:
        pgp_git.push_branch(branch)
        log.info("[%s] pushed %s to origin", ticket_id, branch)
    except Exception as e:
        return None, f"git push failed: {e}"

    if existing_pr:
        log.info("[%s] scaffold pushed — existing PR updated: %s", ticket_id, existing_pr)
        return existing_pr, None

    if not bb.is_pr_enabled():
        return None, "BITBUCKET_USERNAME / BITBUCKET_APP_PASSWORD not set in .env — skipped"

    try:
        remote_url = pgp_git.get_remote_url()
        pr_url = bb.create_pr(
            ticket_id=ticket_id,
            branch=branch,
            base_branch=pgp_git.BASE_BRANCH,
            remote_url=remote_url,
            java_paths=[str(p) for p in written_java],
            xml_path=str(xml_path),
            test_cases=cases or [],
            extra_main_paths=[str(p) for p in extra_main_java],
        )
        return pr_url, None
    except Exception as e:
        return None, f"PR creation failed: {e}"
