"""CLI command: coverage <service> [--llm]"""
from __future__ import annotations

from typing import Optional

import typer

from ..agents.coverage_agent import CoverageAgent

app = typer.Typer(help="Coverage gap analysis for a service")


@app.command()
def coverage(
    service: str = typer.Argument(..., help="Service name, e.g. merchant-status"),
    llm: Optional[str] = typer.Option(None, "--llm", help="LLM provider: claude|openai|gemini|ollama"),
):
    """Analyze coverage gaps for a service and suggest new test cases."""
    typer.echo(f"Analyzing coverage for '{service}'...")
    agent = CoverageAgent(llm_override=llm)
    try:
        out_path = agent.analyze(service)
        typer.echo(f"\nCoverage report written to: {out_path}")
    except Exception as e:
        typer.echo(f"Error: {e}", err=True)
        raise typer.Exit(1)
