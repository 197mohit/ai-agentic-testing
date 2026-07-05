"""CLI commands: memory update <service> | memory show <service>"""
from __future__ import annotations

from typing import Optional

import typer

from ..agents.memory_agent import MemoryAgent

app = typer.Typer(help="Service memory management")


@app.command("update")
def update(
    service: str = typer.Argument(..., help="Service name, e.g. merchant-status"),
    llm: Optional[str] = typer.Option(None, "--llm", help="LLM provider: claude|openai|gemini|ollama"),
):
    """Generate or update the service memory markdown file."""
    typer.echo(f"Updating memory for '{service}'...")
    agent = MemoryAgent(llm_override=llm)
    try:
        out_path = agent.update(service)
        typer.echo(f"\nMemory updated: {out_path}")
    except Exception as e:
        typer.echo(f"Error: {e}", err=True)
        raise typer.Exit(1)


@app.command("show")
def show(
    service: str = typer.Argument(..., help="Service name"),
):
    """Display the current memory file for a service."""
    agent = MemoryAgent()
    content = agent.read(service)
    typer.echo(content)
