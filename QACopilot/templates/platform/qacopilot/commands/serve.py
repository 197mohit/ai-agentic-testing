"""CLI command: serve — start the QACopilot orchestrator (FastAPI + SQLite)."""
from __future__ import annotations

import os

import typer

_DEFAULT_HOST = os.environ.get("QACOPILOT_HOST", "0.0.0.0")


def serve(
    host: str = typer.Option(_DEFAULT_HOST, "--host", help="Bind host (env: QACOPILOT_HOST, default 0.0.0.0)"),
    port: int = typer.Option(8000, "--port", help="Bind port"),
    reload: bool = typer.Option(False, "--reload", help="Auto-reload on code changes (dev mode)"),
):
    """Start the QACopilot orchestrator server.

    Once running, `python main.py run PG-2157` will route through the orchestrator
    automatically. API docs available at http://<host>:<port>/docs.
    """
    try:
        import uvicorn
    except ImportError:
        typer.echo("uvicorn not installed. Run: pip install 'uvicorn[standard]'", err=True)
        raise typer.Exit(1)

    from ..bootstrap_path import ensure_platform_path

    ensure_platform_path()

    typer.echo(f"QACopilot Orchestrator starting on http://{host}:{port}")
    typer.echo(f"API docs:  http://{host}:{port}/docs")
    typer.echo(f"DB:        outputs/qacopilot.db")
    typer.echo("")
    uvicorn.run(
        "qacopilot.orchestrator.app:app",
        host=host,
        port=port,
        reload=reload,
        log_level="info",
    )
