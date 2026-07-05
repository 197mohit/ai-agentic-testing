"""CLI command: batch <ticket1> <ticket2> ... — multi-Jira pipeline via POST /batch."""
from __future__ import annotations

import os
import time
from typing import List, Optional

import typer

_DEFAULT_ORCHESTRATOR = "http://127.0.0.1:8000"
_POLL_INTERVAL = 5  # seconds between batch status polls


def batch(
    tickets: List[str] = typer.Argument(..., help="Jira ticket keys, e.g. PG-2157 PG-2201 PG-2215"),
    environment: Optional[str] = typer.Option(None, "--environment", "--env", "-e", help="QA environment: ite, qa1-qa12, preprod, uat"),
    llm: Optional[str] = typer.Option(None, "--llm", help="LLM provider: claude|openai|gemini|ollama"),
    on_context_failure: str = typer.Option(
        "require_all",
        "--on-context-failure",
        help="require_all: all Jiras must pass context prep. best_effort: scaffold whoever passed.",
    ),
    max_repair_attempts: int = typer.Option(
        1,
        "--max-repair-attempts",
        min=0,
        max=4,
        help="Compile repair levels (0–4).",
    ),
    no_compile_gate: bool = typer.Option(False, "--no-compile-gate", help="Skip mvn test-compile gate."),
    skip_memory: bool = typer.Option(False, "--skip-memory", help="Skip memory update step."),
    name: Optional[str] = typer.Option(None, "--name", help="Human label for this batch, e.g. 'Sprint-42'."),
    no_wait: bool = typer.Option(False, "--no-wait", help="Return immediately after submitting — don't poll for completion."),
):
    """Trigger a multi-Jira batch pipeline.

    Requires the orchestrator to be running (python main.py serve).
    All Jiras run context prep in parallel; scaffold fires once all contexts
    are ready (or immediately for those that pass when using --on-context-failure=best_effort).

    Examples:

        python main.py batch PG-2157 PG-2201 PG-2215

        python main.py batch PG-2157 PG-2201 --env qa8 --llm claude

        python main.py batch PG-2157 PG-2201 PG-2215 \\
            --on-context-failure best_effort \\
            --max-repair-attempts 2 \\
            --name "Sprint-42"
    """
    if len(tickets) < 2:
        typer.echo("Error: batch requires at least 2 Jira ticket keys.", err=True)
        raise typer.Exit(1)

    if on_context_failure not in ("require_all", "best_effort"):
        typer.echo("Error: --on-context-failure must be 'require_all' or 'best_effort'.", err=True)
        raise typer.Exit(1)

    url = os.environ.get("QACOPILOT_ORCHESTRATOR_URL", _DEFAULT_ORCHESTRATOR)

    try:
        import httpx
    except ImportError:
        typer.echo("httpx is required for the batch command. Install it: pip install httpx", err=True)
        raise typer.Exit(1)

    # Verify orchestrator is up
    try:
        health = httpx.get(f"{url}/health", timeout=3.0)
        if health.status_code != 200:
            typer.echo(f"Orchestrator at {url} returned HTTP {health.status_code}. Start it with: python main.py serve", err=True)
            raise typer.Exit(1)
    except httpx.ConnectError:
        typer.echo(f"Cannot reach orchestrator at {url}. Start it with: python main.py serve", err=True)
        raise typer.Exit(1)

    payload = {
        "jira_ids": [t.strip().upper() for t in tickets],
        "full": True,
        "llm": llm,
        "skip_memory": skip_memory,
        "max_repair_attempts": max_repair_attempts,
        "compile_gate_enabled": not no_compile_gate,
        "on_context_failure": on_context_failure,
    }
    if environment:
        payload["environment"] = environment
    if name:
        payload["name"] = name

    typer.echo(f"\nSubmitting batch to {url}")
    typer.echo(f"  Tickets  : {' '.join(payload['jira_ids'])}")
    typer.echo(f"  Env      : {environment or 'default (ite)'}")
    typer.echo(f"  LLM      : {llm or 'default'}")
    typer.echo(f"  Policy   : {on_context_failure}")
    if name:
        typer.echo(f"  Name     : {name}")
    typer.echo()

    resp = httpx.post(f"{url}/batch", json=payload, timeout=15.0)
    if resp.status_code == 503:
        typer.echo("Batch runs require Kafka. Ensure Kafka is running and enabled in configs/kafka.yaml.", err=True)
        raise typer.Exit(1)
    if resp.status_code == 422:
        detail = resp.json().get("detail", resp.text)
        typer.echo(f"Validation error: {detail}", err=True)
        raise typer.Exit(1)
    resp.raise_for_status()

    data = resp.json()
    batch_id = data["batch_id"]
    run_ids = data.get("run_ids", [])

    typer.echo(f"Batch ID : {batch_id}")
    for jira_id, run_id in zip(payload["jira_ids"], run_ids):
        typer.echo(f"  {jira_id} → run {run_id[:8]}...")
    typer.echo()

    if no_wait:
        typer.echo("Submitted. Poll status with:")
        typer.echo(f"  curl http://localhost:8000/batch/{batch_id} | jq .")
        return

    _poll_batch(batch_id, run_ids, url)


def _poll_batch(batch_id: str, run_ids: List[str], url: str) -> None:
    import httpx

    typer.echo("Polling batch status (Ctrl-C to stop polling — batch continues in background)\n")

    seen_stages: dict = {rid: set() for rid in run_ids}
    last_batch_status = None
    jira_map: dict = {}  # run_id → jira_id

    while True:
        try:
            resp = httpx.get(f"{url}/batch/{batch_id}", timeout=5.0)
            batch = resp.json()
        except Exception as e:
            typer.echo(f"  [poll error] {e}", err=True)
            time.sleep(_POLL_INTERVAL)
            continue

        batch_status = batch.get("status", "unknown")
        members = batch.get("members") or []

        # Build jira_map once
        for m in members:
            jira_map[m["run_id"]] = m.get("jira_id", m["run_id"][:8])

        if batch_status != last_batch_status:
            typer.echo(f"[batch {batch_id[:8]}] status: {batch_status}")
            last_batch_status = batch_status

        # Print per-member stage events
        for m in members:
            rid = m["run_id"]
            jira_id = jira_map.get(rid, rid[:8])
            run_status = m.get("status", "")

            try:
                evts_resp = httpx.get(f"{url}/workflow/{rid}/events", timeout=5.0)
                for evt in evts_resp.json():
                    key = evt["event_id"]
                    if key not in seen_stages[rid] and evt["status"] in ("completed", "failed", "skipped"):
                        icon = {"completed": "✓", "failed": "✗", "skipped": "⊘"}.get(evt["status"], "·")
                        typer.echo(f"  {jira_id}  {icon}  {evt['stage']} — {evt['status']}")
                        seen_stages[rid].add(key)
            except Exception:
                pass

        if batch_status in ("completed", "failed"):
            typer.echo()
            _print_batch_summary(batch, jira_map, url)
            if batch_status == "failed":
                raise typer.Exit(1)
            return

        time.sleep(_POLL_INTERVAL)


def _print_batch_summary(batch: dict, jira_map: dict, url: str) -> None:
    import httpx

    members = batch.get("members") or []
    ok = sum(1 for m in members if m.get("status") == "completed")
    failed = sum(1 for m in members if m.get("status") == "failed")

    typer.echo(f"Batch complete: {ok} succeeded, {failed} failed\n")

    for m in members:
        rid = m["run_id"]
        jira_id = jira_map.get(rid, rid[:8])
        status = m.get("status", "unknown")
        icon = "✓" if status == "completed" else "✗"
        line = f"  {icon}  {jira_id}  [{status}]"

        # Pull allure URL from deployment artifact if available
        try:
            art_resp = httpx.get(f"{url}/workflow/{rid}/artifacts", timeout=5.0)
            arts = art_resp.json()
            allure = (arts.get("deployment") or {}).get("allure_url", "")
            pr = (arts.get("scaffold") or {}).get("pr_url", "")
            if allure:
                line += f"  allure: {allure}"
            elif pr:
                line += f"  pr: {pr}"
        except Exception:
            pass

        typer.echo(line)
