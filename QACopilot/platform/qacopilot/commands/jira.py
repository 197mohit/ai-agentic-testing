"""CLI commands: jira scan | jira ready-for-qa | jira analyze | jira assign | jira transition"""
from __future__ import annotations

from typing import Optional

import typer

from ..agents.jira_agent import JiraAgent
from ..core.jira_client import JiraClient

app = typer.Typer(help="Jira ticket operations")
agent = JiraAgent()


@app.command("scan")
def scan(
    project: str = typer.Option("PG", "--project", "-p", help="Jira project key"),
    max_results: int = typer.Option(20, "--max", "-n", help="Max tickets to fetch"),
):
    """List all open tickets in project."""
    typer.echo(f"Fetching tickets from project {project}...")
    try:
        issues = agent.ready_for_qa(project=project, max_results=max_results)
        if not issues:
            typer.echo("No tickets found.")
            return
        for issue in issues:
            typer.echo(f"  [{issue.status}] {issue.key}: {issue.summary}")
    except Exception as e:
        typer.echo(f"Error: {e}", err=True)
        raise typer.Exit(1)


@app.command("ready-for-qa")
def ready_for_qa(
    project: str = typer.Option("PG", "--project", "-p"),
    max_results: int = typer.Option(20, "--max", "-n"),
):
    """List tickets with status 'Ready For QA'."""
    typer.echo(f"Fetching 'Ready For QA' tickets from {project}...")
    try:
        issues = agent.ready_for_qa(project=project, max_results=max_results)
        if not issues:
            typer.echo("No 'Ready For QA' tickets found.")
            return
        typer.echo(f"\nFound {len(issues)} ticket(s):\n")
        for issue in issues:
            typer.echo(f"  {issue.key}: {issue.summary}")
            typer.echo(f"    Components: {', '.join(issue.components) or 'None'}")
            typer.echo(f"    Branch:     {issue.branch or 'not found'}")
            typer.echo(f"    Assignee:   {issue.assignee or 'unassigned'}")
            typer.echo("")
    except Exception as e:
        typer.echo(f"Error: {e}", err=True)
        raise typer.Exit(1)


@app.command("analyze")
def analyze(
    ticket: str = typer.Argument(..., help="Jira ticket key, e.g. PG-2157"),
    llm: Optional[str] = typer.Option(None, "--llm", help="LLM provider override"),
):
    """Fetch and display full ticket details."""
    typer.echo(f"Fetching {ticket}...")
    try:
        issue = agent.fetch(ticket)
        typer.echo(f"\n{agent.summarize(issue)}")
    except Exception as e:
        typer.echo(f"Error: {e}", err=True)
        raise typer.Exit(1)


@app.command("assign")
def assign(
    ticket: str = typer.Argument(..., help="Jira ticket key, e.g. PG-2157"),
    email: str = typer.Argument(..., help="Assignee email address"),
):
    """Reassign a Jira ticket to a user by email."""
    typer.echo(f"Assigning {ticket} to {email}...")
    try:
        client = JiraClient()
        client.assign_issue(ticket, email)
        typer.echo(f"  ✓  {ticket} assigned to {email}")
    except Exception as e:
        typer.echo(f"Error: {e}", err=True)
        raise typer.Exit(1)


@app.command("transition")
def transition(
    ticket: str = typer.Argument(..., help="Jira ticket key, e.g. PG-2157"),
    status: str = typer.Argument(..., help="Target status name, e.g. 'IN UAT'"),
):
    """Transition a Jira ticket to a new status."""
    typer.echo(f"Transitioning {ticket} → '{status}'...")
    try:
        client = JiraClient()
        client.transition_issue(ticket, status)
        typer.echo(f"  ✓  {ticket} moved to '{status}'")
    except Exception as e:
        typer.echo(f"Error: {e}", err=True)
        raise typer.Exit(1)
