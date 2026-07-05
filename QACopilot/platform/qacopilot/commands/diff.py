"""CLI command: diff <ticket> [--service] [--base] [--llm]"""
from __future__ import annotations

from typing import Optional

import typer

from ..agents.jira_agent import JiraAgent
from ..agents.pr_agent import PRAgent

app = typer.Typer(help="Generate and summarize PR diffs")


@app.command()
def diff(
    ticket: str = typer.Argument(..., help="Jira ticket key, e.g. PG-2157"),
    service: Optional[str] = typer.Option(None, "--service", "-s", help="Service name override"),
    base: Optional[str] = typer.Option(None, "--base", "-b", help="Base branch override"),
    llm: Optional[str] = typer.Option(None, "--llm", help="LLM provider: claude|openai|gemini|ollama"),
):
    """Generate diff summary for a ticket's service branch."""
    jira_agent = JiraAgent()
    pr_agent = PRAgent(llm_override=llm)

    typer.echo(f"Fetching {ticket} from Jira...")
    try:
        issue = jira_agent.fetch(ticket)
    except Exception as e:
        typer.echo(f"Jira fetch failed: {e}", err=True)
        raise typer.Exit(1)

    svc = service or (issue.components[0].lower().replace(" ", "-") if issue.components else None)
    if not svc:
        typer.echo("Could not determine service. Use --service flag.", err=True)
        raise typer.Exit(1)

    typer.echo(f"Generating diff for service '{svc}'...")
    try:
        out_path = pr_agent.summarize(ticket, svc, base_branch=base)
        typer.echo(f"\nDiff summary written to: {out_path}")
    except Exception as e:
        typer.echo(f"Error: {e}", err=True)
        raise typer.Exit(1)
