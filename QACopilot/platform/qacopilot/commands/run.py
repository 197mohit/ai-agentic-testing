"""CLI command: run <ticket> — full pipeline with run_id correlation.

Routes through the orchestrator when it is running (http://127.0.0.1:8000),
falls back to direct in-process execution otherwise (Phase 1 behaviour).
Override the orchestrator URL with env var QACOPILOT_ORCHESTRATOR_URL.
"""
from __future__ import annotations

import os
import time
from typing import Optional

import typer

from ..agents.context_test_agent import ContextTestAgent
from ..agents.jira_agent import JiraAgent
from ..agents.memory_agent import MemoryAgent
from ..agents.pr_agent import PRAgent
from ..agents.qa_agent import QAAgent
from ..core.run_control import RunCancelled
from ..core.run_state import (
    complete_run,
    create_run,
    fail_run,
    load_artifact,
    run_dir,
    save_artifact,
)

_DEFAULT_ORCHESTRATOR = "http://127.0.0.1:8000"
_POLL_INTERVAL = 3  # seconds between status polls


def run(
    ticket: str = typer.Argument(..., help="Jira ticket key, e.g. PG-2157"),
    service: Optional[str] = typer.Option(None, "--service", "-s", help="Service name override"),
    base: Optional[str] = typer.Option(None, "--base", "-b", help="Base branch for diff"),
    llm: Optional[str] = typer.Option(None, "--llm", help="LLM provider: claude|openai|gemini|ollama"),
    env: Optional[str] = typer.Option(None, "--env", "-e", help="Deployment environment / Jenkins profile (e.g. qa12, ite)"),
    full: bool = typer.Option(False, "--full", help="Include context-test-agent deep analysis"),
    skip_memory: bool = typer.Option(False, "--skip-memory", help="Skip memory update step"),
    direct: bool = typer.Option(False, "--direct", help="Skip orchestrator, run agents in-process"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Print assembled prompt context without calling LLM"),
    max_repair_attempts: int = typer.Option(
        1,
        "--max-repair-attempts",
        min=0,
        max=2,
        help="Scaffold compile repair after `mvn test-compile` failure (0–2). Used when `--full` runs scaffold (Kafka, orchestrator thread, or CLI direct).",
    ),
    no_compile_gate: bool = typer.Option(
        False,
        "--no-compile-gate",
        help="Skip post-scaffold `mvn test-compile` when scaffold runs (with `--full`).",
    ),
):
    """Run the full QA pipeline for a ticket.

    When the orchestrator server is running, delegates to it and polls for status.
    Falls back to direct in-process execution when the server is not available.

    With ``--full``, scaffold runs after context-test — locally when orchestrator is
    down (same as Kafka ``ScaffoldWorker``). ``--max-repair-attempts`` /
    ``--no-compile-gate`` apply to that scaffold step when ``--full`` is set.

    ``--env`` sets the Jenkins deployment environment (passed to JenkinsWorker).
    Falls back to jenkins.yaml ``default_environment`` when omitted.
    """
    compile_gate_enabled = not no_compile_gate
    if dry_run:
        _run_dry(ticket, service, base, llm, full)
        return
    if not direct:
        url = os.environ.get("QACOPILOT_ORCHESTRATOR_URL", _DEFAULT_ORCHESTRATOR)
        if _try_orchestrator(
            ticket,
            service,
            base,
            llm,
            full,
            skip_memory,
            url,
            environment=env,
            max_repair_attempts=max_repair_attempts,
            compile_gate_enabled=compile_gate_enabled,
        ):
            return

    if not full and (max_repair_attempts != 1 or no_compile_gate):
        typer.echo(
            "Note: --max-repair-attempts / --no-compile-gate apply only with --full "
            "(scaffold after context-test).",
            err=True,
        )

    _run_direct(
        ticket,
        service,
        base,
        llm,
        full,
        skip_memory,
        max_repair_attempts=max_repair_attempts,
        compile_gate_enabled=compile_gate_enabled,
    )


# ── Dry-run path ──────────────────────────────────────────────────────────────

def _run_dry(
    ticket: str,
    service: Optional[str],
    base: Optional[str],
    llm: Optional[str],
    full: bool,
) -> None:
    """Print assembled prompt sections without calling LLM — for context verification."""
    from ..agents.jira_agent import JiraAgent
    from ..agents.pr_agent import PRAgent
    from ..core.prompt_builder import PromptBuilder
    from ..core.jira_client import JiraIssue

    typer.echo(f"[dry-run] Fetching Jira ticket {ticket}...")
    try:
        jira_agent = JiraAgent()
        issue = jira_agent.fetch(ticket)
    except Exception as e:
        typer.echo(f"  Jira unavailable ({e}) — using stub issue", err=True)
        issue = JiraIssue(
            key=ticket,
            summary="(dry-run stub)",
            status="In Progress",
            assignee=None,
            components=[service or "unknown"],
            labels=[],
            description="",
            comments=[],
            branch=None,
            pr_url=None,
        )

    svc = service or (issue.components[0].lower().replace(" ", "-") if issue.components else "unknown")
    typer.echo(f"[dry-run] Service: {svc}")

    diff_context: dict = {
        "diff_stat": "(dry-run — no diff)",
        "full_diff": "",
        "changed_files": [],
        "commit_log": "",
        "base_branch": base or "master",
    }
    try:
        pr_agent = PRAgent(llm_override=llm)
        diff_data = pr_agent.generate_diff(svc, base)
        diff_context = {
            "diff_stat": diff_data["stat"],
            "full_diff": diff_data["full_diff"],
            "changed_files": diff_data["changed_files"],
            "commit_log": diff_data["commit_log"],
            "base_branch": diff_data["base_branch"],
        }
        typer.echo(f"[dry-run] Diff: {len(diff_data['changed_files'])} changed files")
    except Exception as e:
        typer.echo(f"[dry-run] Diff unavailable ({e}) — skipping", err=True)

    builder = PromptBuilder(service=svc)
    prompt = builder.build(issue=issue, diff_context=diff_context)

    # Show section boundaries and sizes
    typer.echo(f"\n[dry-run] Assembled prompt: {len(prompt)} chars total\n")
    for section in prompt.split("\n\n---\n\n"):
        first_line = section.splitlines()[0] if section.strip() else "(empty)"
        typer.echo(f"  [{len(section):>7} chars]  {first_line[:80]}")

    typer.echo(f"\n[dry-run] Full prompt written to: /tmp/qacopilot_dry_run_{ticket}.txt")
    with open(f"/tmp/qacopilot_dry_run_{ticket}.txt", "w", encoding="utf-8") as fh:
        fh.write(prompt)


# ── Orchestrator path ──────────────────────────────────────────────────────────

def _try_orchestrator(
    ticket: str,
    service: Optional[str],
    base: Optional[str],
    llm: Optional[str],
    full: bool,
    skip_memory: bool,
    url: str,
    *,
    environment: Optional[str] = None,
    max_repair_attempts: int = 1,
    compile_gate_enabled: bool = True,
) -> bool:
    """Try to route through the orchestrator. Returns True if succeeded, False if unreachable."""
    try:
        import httpx
    except ImportError:
        return False

    try:
        health = httpx.get(f"{url}/health", timeout=10.0)
        if health.status_code != 200:
            return False
    except Exception:
        return False

    typer.echo(f"Orchestrator detected at {url} — routing via server\n")

    payload = {
        "jira_id": ticket,
        "service": service,
        "base": base,
        "llm": llm,
        "full": full,
        "skip_memory": skip_memory,
        "environment": environment,
        "max_repair_attempts": max_repair_attempts,
        "compile_gate_enabled": compile_gate_enabled,
    }
    try:
        resp = httpx.post(f"{url}/workflow", json=payload, timeout=30.0)
    except Exception as exc:
        # Orchestrator became unreachable after health check (timeout / crash) — fall back to direct
        typer.echo(
            f"Orchestrator /workflow request failed ({type(exc).__name__}: {exc}) — falling back to direct mode.",
            err=True,
        )
        return False
    if resp.status_code == 422:
        typer.echo(
            "Orchestrator rejected payload (422). Restart `python main.py serve` with this "
            "QACopilot version so `/workflow` accepts max_repair_attempts / compile_gate_enabled.",
            err=True,
        )
        return False
    if resp.status_code == 409:
        detail = resp.json().get("detail") if resp.headers.get("content-type", "").startswith("application/json") else {}
        if isinstance(detail, dict):
            existing_id = detail.get("run_id", "?")
            typer.echo(
                f"Active workflow already running for {ticket}: {existing_id} "
                f"(status={detail.get('status')}, stage={detail.get('current_stage')}). "
                "Cancel it in the UI or wait for completion.",
                err=True,
            )
        else:
            typer.echo(f"Active workflow already exists for {ticket}: {detail}", err=True)
        raise typer.Exit(1)  # do NOT fall back to direct mode on conflict
    resp.raise_for_status()
    data = resp.json()
    run_id = data["run_id"]

    typer.echo(f"Run ID:    {run_id}")
    typer.echo(f"Artifacts: {run_dir(run_id)}\n")

    _poll_until_done(run_id, url)
    return True


# Human-readable display labels for pipeline stages (CLI output)
_STAGE_DISPLAY: dict[str, str] = {
    "jira":           "Jira_Validation",
    "repo":           "PR/Config_Validation",
    "diff":           "TA_Plan/Creation",
    "qa_plan":        "Knowledge_Building",
    "scaffold":       "TC_Creation",
    "pr_merge_wait":  "PR_Review",
    "deployment":     "Deployment",
    "verification":   "ArgoCD",
    "regression":     "Test_Execution",
    "memory":         "Context_Saving",
}


def _stage_label(stage: str) -> str:
    """Return human-readable label for a stage key."""
    return _STAGE_DISPLAY.get(stage, stage)


def _fetch_pr_url(run_id: str, url: str) -> Optional[str]:
    """Fetch PR URL from the scaffold artifact for CLI display. Returns None on any failure."""
    try:
        import httpx
        resp = httpx.get(f"{url}/workflow/{run_id}/artifacts", timeout=5.0)
        if resp.status_code == 200:
            return resp.json().get("scaffold", {}).get("pr_url")
    except Exception:
        pass
    return None


def _poll_until_done(run_id: str, url: str) -> None:
    import httpx

    seen_stages: set = set()
    last_stage = None

    # PR-wait display state
    pr_wait_start: Optional[float] = None
    pr_wait_tick: int = 0
    pr_url_display: Optional[str] = None   # cached PR URL shown in CLI
    was_in_pr_wait: bool = False            # true once we've entered pr_merge_wait

    while True:
        resp = httpx.get(f"{url}/workflow/{run_id}", timeout=5.0)
        run = resp.json()
        status = run.get("status", "unknown")
        stage = run.get("current_stage")

        # ── Stage transition display ───────────────────────────────────────────
        if stage and stage != last_stage:
            # Leaving PR_Review → print the "merged!" banner before the next stage line
            if last_stage == "pr_merge_wait" and stage != "pr_merge_wait":
                typer.echo("  ✓ PR merged! going for deployment")
                pr_wait_start = None

            if stage == "pr_merge_wait":
                # Entering PR_Review — fetch PR URL once for display
                pr_wait_start = time.time()
                pr_wait_tick = 0
                was_in_pr_wait = True
                pr_url_display = _fetch_pr_url(run_id, url)
                typer.echo("  ⏳ Waiting for PR to be merged...")
                if pr_url_display:
                    typer.echo(f"     PR: {pr_url_display}")
            else:
                typer.echo(f"  [{_stage_label(stage)}] running...")

            last_stage = stage

        elif stage == "pr_merge_wait" and pr_wait_start is not None:
            # Still in PR_Review — print an elapsed ticker every ~5 min (100 polls × 3 s)
            pr_wait_tick += 1
            if pr_wait_tick % 100 == 0:
                elapsed_min = (time.time() - pr_wait_start) / 60
                typer.echo(f"     ... still waiting for PR merge ({elapsed_min:.0f} min elapsed)")

        # ── Completed event log ────────────────────────────────────────────────
        events_resp = httpx.get(f"{url}/workflow/{run_id}/events", timeout=5.0)
        for evt in events_resp.json():
            key = evt["event_id"]
            if key not in seen_stages and evt["status"] in ("completed", "failed", "skipped"):
                if evt["status"] == "completed":
                    icon = "✓"
                elif evt["status"] == "failed":
                    icon = "✗"
                else:
                    icon = "⊘"
                typer.echo(f"       {icon}  {_stage_label(evt['stage'])} — {evt['status']}")
                seen_stages.add(key)

        if status in ("completed", "failed"):
            typer.echo()
            if status == "completed":
                typer.echo(f"Done. Run artifacts: {run_dir(run_id)}")
            else:
                # Special display when PR was declined
                failed_at_pr = (stage == "pr_merge_wait") or (
                    was_in_pr_wait and stage is None
                )
                if failed_at_pr:
                    typer.echo("  ❌ PR Declined — Deployment Aborted", err=True)
                    if pr_url_display:
                        typer.echo(f"     PR: {pr_url_display}", err=True)
                    typer.echo(
                        "     Re-raise the PR and restart the run to proceed.",
                        err=True,
                    )
                else:
                    typer.echo(
                        f"Pipeline failed at stage '{_stage_label(stage or '')}': {run.get('error', '')}",
                        err=True,
                    )
                raise typer.Exit(1)
            return

        time.sleep(_POLL_INTERVAL)


# ── Direct (in-process) path ──────────────────────────────────────────────────

def _db_sync(run_id: str, **kwargs) -> None:
    """Mirror run state to SQLite so direct-mode runs appear in the UI. Never raises."""
    try:
        from ..orchestrator import state as _odb
        _odb.update_run(run_id, **kwargs)
    except Exception:
        pass


def _run_direct(
    ticket: str,
    service: Optional[str],
    base: Optional[str],
    llm: Optional[str],
    full: bool,
    skip_memory: bool,
    max_repair_attempts: int = 1,
    compile_gate_enabled: bool = True,
) -> None:
    mr = max(0, int(max_repair_attempts))
    run_id = create_run(
        ticket_id=ticket,
        llm=llm,
        options={
            "full": full,
            "skip_memory": skip_memory,
            "max_repair_attempts": mr,
            "compile_gate_enabled": bool(compile_gate_enabled),
        },
    )
    out_dir = run_dir(run_id)
    n_steps = 5 if full else 4

    # Register in SQLite so the UI can see this run immediately.
    try:
        from ..orchestrator import state as _odb
        _odb.create_run(
            run_id,
            jira_id=ticket,
            service=service,
            config={
                "full": full,
                "skip_memory": skip_memory,
                "max_repair_attempts": mr,
                "compile_gate_enabled": bool(compile_gate_enabled),
                "llm": llm,
                "direct": True,
            },
        )
        _odb.update_run(run_id, status="running", current_stage="jira")
    except Exception:
        pass  # DB unavailable — direct mode still works without it

    typer.echo(f"\nRun ID:    {run_id}  (direct mode)")
    typer.echo(f"Artifacts: {out_dir}\n")

    # ── Step 1: Jira ──────────────────────────────────────────────────────────
    typer.echo(f"[1/{n_steps}] Jira fetch...")
    try:
        jira_agent = JiraAgent()
        issue = jira_agent.fetch(ticket)
        save_artifact(run_id, "jira", {
            "key": issue.key,
            "summary": issue.summary,
            "status": issue.status,
            "assignee": issue.assignee,
            "components": issue.components,
            "labels": issue.labels,
            "branch": issue.branch,
            "pr_url": issue.pr_url,
            "description": issue.description[:3000],
        })
        typer.echo(f"       ✓  {issue.key}: {issue.summary[:60]}")
    except Exception as e:
        fail_run(run_id, "jira", str(e))
        _db_sync(run_id, status="failed", error=str(e), current_stage="jira")
        typer.echo(f"       ✗  Jira fetch failed: {e}", err=True)
        raise typer.Exit(1)

    from ..workers.ta_doc_helpers import trigger_ta_doc_generation

    ta_doc = trigger_ta_doc_generation(ticket, run_id=run_id, log_run_id=run_id[:8])
    if ta_doc.get("success"):
        typer.echo("       ✓  TA doc generation requested")
    elif ta_doc.get("skipped"):
        typer.echo(f"       …  TA doc skipped: {ta_doc.get('reason', '')}")
    else:
        typer.echo(
            f"       ⚠  TA doc generation failed (non-fatal): {ta_doc.get('error', 'unknown')} "
            "— retry later via the TA generate API",
            err=True,
        )
    jira_art = load_artifact(run_id, "jira") or {}
    jira_art["ta_doc"] = {
        "success": ta_doc.get("success"),
        "skipped": ta_doc.get("skipped"),
        "error": ta_doc.get("error"),
        "reason": ta_doc.get("reason"),
    }
    save_artifact(run_id, "jira", jira_art)

    svc = service or (issue.components[0].lower().replace(" ", "-") if issue.components else None)
    if not svc:
        fail_run(run_id, "jira", "Cannot determine service — use --service")
        _db_sync(run_id, status="failed", error="Cannot determine service", current_stage="jira")
        typer.echo("Could not determine service. Use --service flag.", err=True)
        raise typer.Exit(1)

    _db_sync(run_id, service=svc, current_stage="diff")
    typer.echo(f"       Service: {svc} | Branch: {issue.branch or 'unknown'}")

    # ── Step 2: Diff ──────────────────────────────────────────────────────────
    typer.echo(f"[2/{n_steps}] Diff summary...")
    diff_summary = ""
    try:
        pr_agent = PRAgent(llm_override=llm)
        diff_data = pr_agent.generate_diff(svc, base)

        from ..core.diff_summary_prompt import build_diff_summary_prompt
        from ..llm.phases import DIFF_SUMMARY
        from ..llm.router import get_provider_for_phase

        llm_provider = get_provider_for_phase(DIFF_SUMMARY, llm_override=llm)
        prompt = build_diff_summary_prompt(
            ticket,
            changed_files=diff_data["changed_files"],
            diff_stat=diff_data["stat"],
            full_diff=diff_data["full_diff"],
            commit_log=diff_data.get("commit_log", ""),
        )
        resp = llm_provider.complete(prompt)
        diff_summary = resp.text
        save_artifact(run_id, "diff", {
            "service": svc,
            "base_branch": diff_data["base_branch"],
            "stat": diff_data["stat"],
            "changed_files": diff_data["changed_files"],
            "commit_log": diff_data["commit_log"][:2000],
            "full_diff": diff_data["full_diff"][:8000],
            "summary": diff_summary,
        })
        typer.echo(f"       ✓  {len(diff_data['changed_files'])} files changed")
    except Exception as e:
        typer.echo(f"       ✗  Diff failed: {e}", err=True)
        typer.echo("       Continuing without diff...", err=True)

    # ── Step 3: QA Plan ───────────────────────────────────────────────────────
    if full:
        _db_sync(run_id, current_stage="qa_plan")
        typer.echo(f"[3/{n_steps}] Context-test analysis (--full)...")
        try:
            ctx_agent = ContextTestAgent(llm_override=llm)
            diff_art = load_artifact(run_id, "diff") or {}
            out_path, skill_meta = ctx_agent.analyze(
                issue=issue,
                service=svc,
                diff_stat=diff_art.get("stat", ""),
                full_diff=diff_art.get("full_diff", ""),
                changed_files=diff_art.get("changed_files", []),
                commit_log=diff_art.get("commit_log", ""),
                base_branch=diff_art.get("base_branch", "master"),
            )
            save_artifact(run_id, "qa_plan", {"type": "context_test", "output_path": str(out_path), **skill_meta})
            typer.echo(f"       ✓  {out_path}")
        except Exception as e:
            fail_run(run_id, "qa_plan", str(e))
            _db_sync(run_id, status="failed", error=str(e), current_stage="qa_plan")
            typer.echo(f"       ✗  Context-test failed: {e}", err=True)
            raise typer.Exit(1)
    else:
        _db_sync(run_id, current_stage="qa_plan")
        typer.echo(f"[3/{n_steps}] QA plan...")
        try:
            qa_agent = QAAgent(llm_override=llm)
            out_path = qa_agent.plan(issue, diff_summary=diff_summary, service=svc)
            save_artifact(run_id, "qa_plan", {"type": "qa_plan", "output_path": str(out_path)})
            typer.echo(f"       ✓  {out_path}")
        except Exception as e:
            fail_run(run_id, "qa_plan", str(e))
            _db_sync(run_id, status="failed", error=str(e), current_stage="qa_plan")
            typer.echo(f"       ✗  QA plan failed: {e}", err=True)
            raise typer.Exit(1)

    # ── Step 4: Scaffold (only with --full — same as ScaffoldWorker) ─────────
    if full:
        _db_sync(run_id, current_stage="scaffold")
        typer.echo(f"[4/{n_steps}] Scaffold (pgp_automation)...")
        from ..workers.base_worker import TransientError
        from ..workers.scaffold_helpers import run_scaffold_stage_from_qa_payload

        qa_art = load_artifact(run_id, "qa_plan") or {}
        try:
            sc = run_scaffold_stage_from_qa_payload(
                jira_id=ticket,
                service=svc,
                qa_plan_artifact=qa_art,
                llm_override=llm,
                max_repair_attempts=mr,
                compile_gate_enabled=bool(compile_gate_enabled),
                log_run_id=run_id[:8],
                run_id=run_id,
            )
            save_artifact(run_id, "scaffold", sc)
            if sc.get("skipped"):
                reason = sc.get("reason", "")
                typer.echo(f"       …  scaffold skipped: {reason}", err=True)
            else:
                n_java = len(sc.get("java_files", []))
                typer.echo(f"       ✓  {n_java} Java file(s) written")
                if sc.get("pr_url"):
                    _db_sync(run_id, pr_url=sc["pr_url"])
                    typer.echo(f"       ✓  PR: {sc['pr_url']}")
                elif sc.get("pr_error"):
                    typer.echo(f"       ✗  PR not raised: {sc['pr_error']}", err=True)
                    typer.echo(
                        f"          Branch '{sc.get('branch', '')}' is pushed. "
                        "Fix the errors above and rerun `scaffold --write`, or push manually.",
                        err=True,
                    )
        except RunCancelled as e:
            fail_run(run_id, "scaffold", e.reason)
            _db_sync(run_id, status="failed", error=e.reason, current_stage="scaffold")
            typer.echo(f"       ✗  Scaffold cancelled: {e.reason}", err=True)
            raise typer.Exit(1)
        except TransientError as e:
            fail_run(run_id, "scaffold", str(e))
            _db_sync(run_id, status="failed", error=str(e), current_stage="scaffold")
            typer.echo(f"       ✗  Scaffold failed: {e}", err=True)
            raise typer.Exit(1)

    # ── Final step: Memory ────────────────────────────────────────────────────
    _db_sync(run_id, current_stage="memory")
    mem_label = f"[{n_steps}/{n_steps}]"
    if not skip_memory:
        typer.echo(f"{mem_label} Memory update...")
        try:
            mem_agent = MemoryAgent(llm_override=llm)
            mem_path = mem_agent.update(service=svc)
            save_artifact(run_id, "memory", {"service": svc, "memory_path": str(mem_path)})
            typer.echo(f"       ✓  {mem_path}")
        except Exception as e:
            typer.echo(f"       ✗  Memory update failed (non-fatal): {e}", err=True)
    else:
        typer.echo(f"{mem_label} Memory update... skipped")

    complete_run(run_id)
    _db_sync(run_id, status="completed", current_stage=None)

    try:
        from ..hooks.post_execution import run_post_execution_hooks

        run_post_execution_hooks(run_id=run_id, jira_id=ticket, status="completed")
    except Exception as hook_err:
        typer.echo(f"       ⚠  post_execution hook failed (non-fatal): {hook_err}", err=True)

    typer.echo(f"\nDone. Run artifacts: {out_dir}")
