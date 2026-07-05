#!/usr/bin/env python3
"""
automate.py — Per-ticket pipeline trigger for the poller.

Invoked by poller.py (or directly from the CLI) for every ticket that
qualifies for automated QA:

    python automate.py PG-2157
    python automate.py PG-2157 --service merchant-status
    python automate.py PG-2157 --qa-only

Flow
────
  1. Pre-trigger JIRA action:
       • Transition ticket → "IN QA"  (signals team that automation has picked it up)

  2. Trigger QACopilot full pipeline:

         python main.py run PG-2157 --full --max-repair-attempts 2

     LLM provider and deployment environment are read by QACopilot from
     its own config files (llm.yaml, jenkins.yaml default_environment).
     No overrides are passed from here.

     QACopilot's Kafka workers handle EVERYTHING end-to-end:
       JiraWorker            → fetch ticket, detect service + branch
       RepoWorker            → checkout / sync service repo
       DiffWorker            → generate diff summary
       RetrievalEnrichmentWorker → ES kNN (cookbook + java_api + examples)
       QAWorker              → QA plan + test specs (context-test-agent)
       ScaffoldWorker        → generate Java tests, compile-repair, raise PR
       JenkinsWorker         → Jenkins deploy (Preprod-BnR / <service>-e2e)
       DeploymentVerificationWorker → ArgoCD 4-check (20 × 30 s = 10 min)
       RegressionTriggerWorker  → PGP_OnDemand_Regression Jenkins job
       JiraCompletionWorker  → post "QA Testing Done" comment on Jira
       MemoryWorker          → update QACopilot service memory

  3. On success only — post-completion JIRA actions (not covered by QACopilot):
       • Reassign ticket to himanshu16.sharma@paytmpayments.com
       • Transition status → "QA Signed off"
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT          = Path(__file__).parent          # QACopilot/orchestrator/
PG_ROOT       = ROOT.parent.parent             # pg_automation/
QACOPILOT_DIR = ROOT.parent                    # QACopilot/

# QACopilot venv — prefer .venv then venv
def _resolve_qacopilot_python() -> Path:
    for rel in (
        ".venv/bin/python",
        ".venv/bin/python3",
        "venv/bin/python",
        "venv/bin/python3",
    ):
        p = QACOPILOT_DIR / rel
        if p.exists():
            return p
    return QACOPILOT_DIR / ".venv" / "bin" / "python"


QACOPILOT_PYTHON   = _resolve_qacopilot_python()
QACOPILOT_RUNS_DIR = QACOPILOT_DIR / "outputs" / "runs"

_SEP              = "─" * 60
_UAT_ASSIGNEE     = "himanshu16.sharma@paytmpayments.com"
_UAT_TRANSITION   = "QA Signed off"   # Jira workflow transition name after IN QA


# ── helpers ────────────────────────────────────────────────────────────────────

def _banner(title: str) -> None:
    print(f"\n{_SEP}")
    print(f"  {title}")
    print(_SEP)


def _check_venv(python: Path, name: str) -> None:
    if not python.exists():
        venv_root = python.parent.parent if python.parent.name == "bin" else python.parent
        print(
            f"\n  ERROR: {name} venv not found at {python}\n"
            f"  Create it with:  python -m venv {venv_root}  "
            f"then  pip install -r requirements.txt",
            file=sys.stderr,
        )
        sys.exit(1)


def _latest_run_id_for_ticket(ticket: str) -> str | None:
    """Return the run_id of the most-recently-created QACopilot run for ticket."""
    if not QACOPILOT_RUNS_DIR.exists():
        return None
    candidates: list[tuple[float, str]] = []
    for d in QACOPILOT_RUNS_DIR.iterdir():
        meta_path = d / "run_meta.json"
        if not meta_path.exists():
            continue
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            if meta.get("ticket_id") == ticket:
                candidates.append((meta_path.stat().st_mtime, d.name))
        except Exception:
            continue
    if not candidates:
        return None
    candidates.sort(reverse=True)
    return candidates[0][1]


def _read_artifact(run_id: str, stage: str) -> dict | None:
    path = QACOPILOT_RUNS_DIR / run_id / f"{stage}.json"
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


# ── QACopilot ─────────────────────────────────────────────────────────────────

def run_qacopilot(
    ticket: str,
    service: str | None = None,
    base: str | None = None,
    env: str | None = None,
) -> tuple[str, dict | None, dict | None]:
    """
    Trigger QACopilot's full end-to-end pipeline for ``ticket``.

    Routes through the orchestrator when running (port 8000), otherwise
    falls back to direct in-process mode (scaffold only — no Jenkins/ArgoCD).

    env: deployment environment passed to JenkinsWorker (e.g. qa8, qa12, ite).
         Falls back to jenkins.yaml default_environment when omitted.

    Returns (run_id, jira_artifact, scaffold_artifact).
    """
    _check_venv(QACOPILOT_PYTHON, "QACopilot")

    cmd = [
        str(QACOPILOT_PYTHON),
        str(QACOPILOT_DIR / "main.py"),
        "run", ticket,
        "--full",
        "--max-repair-attempts", "2",
    ]
    if service:
        cmd += ["--service", service]
    if base:
        cmd += ["--base", base]
    if env:
        cmd += ["--env", env]

    print(f"\n  $ python main.py {' '.join(cmd[2:])}")
    print()

    # Inherit terminal so QACopilot output streams in real time
    proc = subprocess.run(cmd, cwd=str(QACOPILOT_DIR))

    if proc.returncode != 0:
        raise RuntimeError(f"QACopilot exited with code {proc.returncode}")

    run_id = _latest_run_id_for_ticket(ticket)
    if not run_id:
        raise RuntimeError(
            f"Could not locate a QACopilot run for ticket '{ticket}' "
            f"under {QACOPILOT_RUNS_DIR}"
        )

    return run_id, _read_artifact(run_id, "jira"), _read_artifact(run_id, "scaffold")


# ── Pre-trigger JIRA actions ──────────────────────────────────────────────────

def _jira_pre_trigger(ticket: str) -> bool:
    """
    Before triggering QACopilot, move the ticket to 'IN QA' so the team
    knows automation has picked it up.

    Returns True if transition succeeded, False otherwise (non-fatal —
    pipeline still runs even if this step fails).
    """
    _check_venv(QACOPILOT_PYTHON, "QACopilot")
    cmd = [str(QACOPILOT_PYTHON), str(QACOPILOT_DIR / "main.py"), "jira", "transition", ticket, "IN QA"]
    proc = subprocess.run(cmd, cwd=str(QACOPILOT_DIR), text=True)
    if proc.returncode == 0:
        print(f"  ✓  {ticket} transitioned to 'IN QA'")
        return True
    print(f"  WARNING: JIRA transition to 'IN QA' failed — continuing anyway.", file=sys.stderr)
    return False


# ── Post-completion JIRA actions ───────────────────────────────────────────────

def _jira_post_completion(ticket: str) -> bool:
    """
    After QACopilot's full pipeline succeeds, perform the two JIRA actions that
    QACopilot does NOT handle internally:
      1. Reassign ticket to the UAT reviewer
      2. Transition status → "QA Signed off"

    Note: the "QA Testing Done" Jira comment is already posted by
    QACopilot's JiraCompletionWorker at the end of the regression step.

    Returns True only if both actions succeeded.
    """
    _check_venv(QACOPILOT_PYTHON, "QACopilot")

    def _jira_cmd(*args: str) -> bool:
        cmd = [str(QACOPILOT_PYTHON), str(QACOPILOT_DIR / "main.py"), "jira", *args]
        proc = subprocess.run(cmd, cwd=str(QACOPILOT_DIR), text=True)
        return proc.returncode == 0

    assign_ok = _jira_cmd("assign", ticket, _UAT_ASSIGNEE)
    if not assign_ok:
        print(f"  WARNING: JIRA assign to {_UAT_ASSIGNEE} failed — update manually.", file=sys.stderr)

    transition_ok = _jira_cmd("transition", ticket, _UAT_TRANSITION)
    if not transition_ok:
        print(f"  WARNING: JIRA transition to '{_UAT_TRANSITION}' failed — update manually.", file=sys.stderr)

    return assign_ok and transition_ok


# ── CLI ────────────────────────────────────────────────────────────────────────

def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "Trigger QACopilot's full end-to-end QA pipeline for a JIRA ticket.\n\n"
            "QACopilot handles everything internally via Kafka workers:\n"
            "  scaffold → PR → Jenkins deploy → ArgoCD verify → regression\n"
            "  → Jira comment → memory update\n\n"
            "LLM provider and deployment environment are read from QACopilot's\n"
            "own config (llm.yaml, jenkins.yaml). No overrides are passed here.\n\n"
            "After success, this script performs the JIRA post-completion steps\n"
            "that QACopilot does not manage:\n"
            "  • Reassign → himanshu16.sharma@paytmpayments.com\n"
            "  • Transition → IN UAT"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
examples:
  python automate.py PG-2157
  python automate.py PG-2157 --service merchant-status
  python automate.py PG-2157 --qa-only
        """,
    )
    parser.add_argument("ticket", help="JIRA ticket key, e.g. PG-2157")
    parser.add_argument(
        "--service",
        help="Service name override (auto-detected from JIRA components when omitted)",
    )
    parser.add_argument(
        "--base",
        help="Base branch for diff in QACopilot (default: master)",
    )
    parser.add_argument(
        "--env",
        help="Deployment environment for Jenkins (e.g. qa8, qa12, ite). "
             "Falls back to jenkins.yaml default_environment when omitted.",
    )
    parser.add_argument(
        "--qa-only",
        action="store_true",
        help="Run QACopilot pipeline only — skip JIRA post-completion (no IN UAT, no reassign)",
    )
    args = parser.parse_args()

    # ── Pre-trigger: move ticket to IN QA ────────────────────────────────────
    _banner(f"JIRA  —  transition to IN QA  ({args.ticket})")
    _jira_pre_trigger(args.ticket)

    # ── QACopilot full pipeline ───────────────────────────────────────────────
    _banner(f"QACopilot  —  {args.ticket}")
    print(
        "  Pipeline handled by QACopilot Kafka workers:\n"
        "    JiraWorker → DiffWorker → RetrievalEnrichmentWorker\n"
        "    → QAWorker → ScaffoldWorker → JenkinsWorker\n"
        "    → DeploymentVerificationWorker → RegressionTriggerWorker\n"
        "    → JiraCompletionWorker → MemoryWorker"
    )

    try:
        run_id, jira, scaffold = run_qacopilot(
            args.ticket,
            service=args.service,
            base=args.base,
            env=args.env,
        )
    except RuntimeError as exc:
        print(f"\n  ERROR: {exc}", file=sys.stderr)
        sys.exit(1)

    # ── Print run summary ─────────────────────────────────────────────────────
    _banner("SUMMARY")
    print(f"  Ticket:      {args.ticket}")
    print(f"  Run ID:      {run_id}")

    if jira:
        svc = (jira.get("components") or [None])[0]
        print(f"  Service:     {svc or '(auto)'}")
        print(f"  Dev branch:  {jira.get('branch', '(not detected)')}")

    if scaffold and not scaffold.get("skipped"):
        print(f"  Test branch: {scaffold.get('branch', '(auto)')}")
        java_count = len(scaffold.get("java_files", []))
        compile_ok = scaffold.get("compile_ok")
        print(f"  Java files:  {java_count}  (compile={compile_ok})")
        if scaffold.get("pr_url"):
            print(f"  PR:          {scaffold['pr_url']}")
    elif scaffold and scaffold.get("skipped"):
        print(f"  Scaffold:    skipped — {scaffold.get('reason', '')}")

    print()

    if args.qa_only:
        print("  Done. JIRA post-completion skipped (--qa-only).")
        sys.exit(0)

    # ── JIRA post-completion (IN UAT + reassign) ──────────────────────────────
    _banner(f"JIRA  —  reassign + {_UAT_TRANSITION}  ({args.ticket})")
    ok = _jira_post_completion(args.ticket)

    if ok:
        print(f"\n  ✓  {args.ticket} reassigned to {_UAT_ASSIGNEE} and moved to '{_UAT_TRANSITION}'")
    else:
        print(f"\n  ⚠  {args.ticket} — one or more JIRA post-completion steps failed (see warnings above)")

    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
