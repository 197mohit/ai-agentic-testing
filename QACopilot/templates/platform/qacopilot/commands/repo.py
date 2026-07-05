"""CLI commands: repo checkout | clone | pull | sync"""
from __future__ import annotations

from typing import Optional

import typer

from ..agents.repo_agent import RepoAgent

app = typer.Typer(
    help="Repository management (clones under git.checkout_root from configs/integrations.yaml)",
)
agent = RepoAgent()


@app.command("checkout")
def checkout(
    service: str = typer.Argument(..., help="Service name, e.g. merchant-status"),
    branch: str = typer.Argument(..., help="Branch to checkout, e.g. feature/PG-2157-fix"),
):
    """Fetch and checkout a branch for a service repo."""
    typer.echo(f"Checking out {branch} for {service}...")
    try:
        msg = agent.checkout(service, branch)
        typer.echo(f"Done: {msg}")
    except Exception as e:
        typer.echo(f"Error: {e}", err=True)
        raise typer.Exit(1)


@app.command("clone")
def clone_cmd(
    arg1: str = typer.Argument(..., help="Service key (from services.yaml) OR clone URL"),
    arg2: Optional[str] = typer.Argument(
        None,
        help="If arg1 is a URL: directory name under checkout_root. Omit to clone from YAML by service key.",
    ),
):
    """Clone a repo: one argument = service from configs/services.yaml; two = URL + target dir name."""
    try:
        if arg2 is None:
            typer.echo(f"Cloning from configs for '{arg1}'...")
            msg = agent.clone_service(arg1)
        else:
            typer.echo(f"Cloning {arg1} as '{arg2}'...")
            msg = agent.clone(arg1, arg2)
        typer.echo(f"Done: {msg}")
    except Exception as e:
        typer.echo(f"Error: {e}", err=True)
        raise typer.Exit(1)


@app.command("pull")
def pull(
    service: str = typer.Argument(..., help="Service name"),
):
    """Pull latest changes for a service repo."""
    typer.echo(f"Pulling latest for {service}...")
    try:
        msg = agent.pull(service)
        typer.echo(f"Done: {msg}")
    except Exception as e:
        typer.echo(f"Error: {e}", err=True)
        raise typer.Exit(1)


@app.command("sync")
def sync(
    service: str = typer.Argument(..., help="Service name"),
):
    """Fetch all remotes and fast-forward pull (current branch)."""
    typer.echo(f"Syncing {service}...")
    try:
        msg = agent.sync(service)
        typer.echo(f"Done: {msg}")
    except Exception as e:
        typer.echo(f"Error: {e}", err=True)
        raise typer.Exit(1)
