"""CLI command: qa plan <ticket> [--llm] [--service]"""
from __future__ import annotations

from typing import Optional

import typer

from ..agents.context_test_agent import ContextTestAgent
from ..agents.jira_agent import JiraAgent
from ..agents.pr_agent import PRAgent
from ..agents.qa_agent import QAAgent
from ..core.config import get_service_config

app = typer.Typer(help="QA planning and test case generation")


@app.command("plan")
def plan(
    ticket: str = typer.Argument(..., help="Jira ticket key, e.g. PG-2157"),
    service: Optional[str] = typer.Option(None, "--service", "-s", help="Service name override"),
    base: Optional[str] = typer.Option(None, "--base", "-b", help="Base branch override"),
    llm: Optional[str] = typer.Option(None, "--llm", help="LLM provider: claude|openai|gemini|ollama"),
    full: bool = typer.Option(False, "--full", help="Run context-test-agent (requires repo checked out)"),
):
    """Generate QA plan for a Jira ticket.

    With --full: activates context-test-agent for deep analysis (repo must be checked out first).
    """
    jira_agent = JiraAgent()

    typer.echo(f"Fetching {ticket}...")
    try:
        issue = jira_agent.fetch(ticket)
    except Exception as e:
        typer.echo(f"Jira fetch failed: {e}", err=True)
        raise typer.Exit(1)

    svc = service or (issue.components[0].lower().replace(" ", "-") if issue.components else None)
    if not svc:
        typer.echo("Could not determine service. Use --service flag.", err=True)
        raise typer.Exit(1)

    typer.echo(f"Service: {svc} | Branch: {issue.branch or 'unknown'}")

    if full:
        typer.echo("Running context-test-agent (full analysis)...")
        pr_agent = PRAgent(llm_override=llm)
        ctx_agent = ContextTestAgent(llm_override=llm)
        try:
            diff_data = pr_agent.generate_diff(svc, base)
            out_path, skill_meta = ctx_agent.analyze(
                issue=issue,
                service=svc,
                diff_stat=diff_data["stat"],
                full_diff=diff_data["full_diff"],
                changed_files=diff_data["changed_files"],
                commit_log=diff_data["commit_log"],
                base_branch=diff_data["base_branch"],
            )
            typer.echo(f"\nContext-test report written to: {out_path}")
            ctx = skill_meta.get("skill_context") or {}
            prov = ctx.get("providers_matched") or []
            if prov:
                typer.echo(f"Runtime provider packs matched: {', '.join(prov)}")
        except Exception as e:
            typer.echo(f"Context-test-agent failed: {e}", err=True)
            raise typer.Exit(1)
    else:
        typer.echo("Generating QA plan...")
        qa_agent = QAAgent(llm_override=llm)
        try:
            out_path = qa_agent.plan(issue)
            typer.echo(f"\nQA plan written to: {out_path}")
        except Exception as e:
            typer.echo(f"QA plan generation failed: {e}", err=True)
            raise typer.Exit(1)
